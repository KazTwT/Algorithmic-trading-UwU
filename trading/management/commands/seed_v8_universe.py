"""Load the V8 universe into ``trading_pricedata`` from the staged CSV panel.

Strategy V8 reads its cross-section and its four cap/regime references out of
``PriceData`` (see ``trading.services.engine_v8``).  The research panel lives
in ``data/stage_a/*.csv`` (split/dividend-adjusted daily bars) and
``data/tsmom/{SPY,QQQ,HYG,IWM}.csv`` (adjusted closes only).  ``data/`` is
gitignored, so this command only runs where the panel has been staged.

Only the four reference tickers are taken from ``data/tsmom``: the directory
holds 17 ETFs, and every ticker that lands in ``PriceData`` outside
``CAP_TICKERS`` joins the cross-section and changes the book.

Idempotent: rows are upserted on ``(stock, date)``.  ``adjusted_close`` is set
equal to ``close`` because the stage_a panel is already adjusted, and every row
is written as an explicit RTH close so ``rth_close_problem`` accepts it.

A later fetch of the same ticker is on a newer Yahoo adjusted scale (every
dividend paid since the staged panel was cut re-bases the whole series), so
``--tail-dir`` splices a tail onto the staged scale: the tail is rescaled so
the last date both series share matches the staged close exactly, and only the
bars after it are kept.  ``--start`` then drops the history before a date; the
SPY series is never clipped because the rebalance grid is anchored on the SPY
calendar (``V8Engine._rebalance_start``).

Usage::

    py manage.py seed_v8_universe
    py manage.py seed_v8_universe --dry-run
    py manage.py seed_v8_universe --tickers AAPL,MSFT
    py manage.py seed_v8_universe --tail-dir tmp/v8_live_ext --start 2024-01-02
"""

from __future__ import annotations

import glob
import os
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd
from django.conf import settings as django_settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from trading.models import IndexMembership, PriceData, Stock
from trading.services.market_calendar import get_market_close_minute
from trading.services.strategy_v8 import REFERENCE_TICKERS

BATCH = 5000

#: ``PriceData`` stores prices as ``DecimalField(max_digits=12, decimal_places=4)``.
#: One stage_a file (PARA) carries a broken split adjustment with prices around
#: 1e8, which cannot be stored.  Those rows are skipped and counted; PARA's
#: volume is 0 so its dollar volume is 0 and it is never eligible for the book.
MAX_PRICE = 99999999.9999


def _dec(value: float) -> Decimal:
    return Decimal(str(round(float(value), 4)))


def _read_stage_a(path: str) -> List[Tuple[date, float, float, float, float, float]]:
    """(date, open, high, low, close, volume) rows from one stage_a CSV."""

    frame = pd.read_csv(
        path, usecols=["date", "open", "high", "low", "close", "volume"]
    )
    if frame.empty:
        return []
    stamps = (
        pd.to_datetime(frame.pop("date"), utc=True, errors="coerce")
        .dt.tz_localize(None)
        .dt.normalize()
    )
    if stamps.isna().any():
        raise CommandError(f"{path}: unparseable date")
    frame = frame.astype(float)
    frame.index = stamps
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    rows = []
    for day, row in frame.iterrows():
        if not all(pd.notna(v) for v in row.values):
            continue
        if row["close"] <= 0 or row["low"] <= 0 or row["high"] <= 0:
            continue
        rows.append(
            (
                day.date(),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
            )
        )
    return rows


def _read_reference(path: str) -> List[Tuple[date, float, float, float, float, float]]:
    """Close-only reference series, written as flat OHLC bars with no volume."""

    frame = pd.read_csv(path)
    raw = frame["date"] if "date" in frame.columns else frame.iloc[:, 0]
    stamps = (
        pd.to_datetime(raw, utc=True, errors="coerce").dt.tz_localize(None).dt.normalize()
    )
    series = (
        frame.assign(date=stamps)
        .dropna(subset=["date"])
        .drop_duplicates("date", keep="last")
        .set_index("date")["close"]
        .astype(float)
    )
    rows = []
    for day, close in series.items():
        if not pd.notna(close) or close <= 0:
            continue
        rows.append((day.date(), float(close), float(close), float(close), float(close), 0.0))
    return rows


def _splice_rows(
    stage: List[Tuple[date, float, float, float, float, float]],
    tail: List[Tuple[date, float, float, float, float, float]],
) -> Tuple[List[Tuple[date, float, float, float, float, float]], Optional[float]]:
    """Append ``tail`` bars after the last date both series share.

    The tail was fetched later, so Yahoo has re-based its adjusted prices for
    every dividend paid since.  Rescale the tail so the last common close
    matches the staged one exactly, then keep only the bars after it.  Volume
    is left alone: Yahoo's volume is split-adjusted but not dividend-adjusted,
    so it is already on the staged panel's scale.
    """

    if not tail:
        return stage, None
    by_day = {row[0]: row for row in stage}
    common = [row[0] for row in tail if row[0] in by_day]
    if not common:
        return stage, None
    last = max(common)
    stage_close = by_day[last][4]
    tail_close = next(row[4] for row in tail if row[0] == last)
    if stage_close <= 0 or tail_close <= 0:
        return stage, None
    ratio = tail_close / stage_close
    merged = list(stage)
    for day, o, h, l, c, v in tail:
        if day <= last:
            continue
        merged.append((day, o / ratio, h / ratio, l / ratio, c / ratio, v))
    return merged, ratio


class Command(BaseCommand):
    help = "Load the V8 universe (stage_a panel + 4 reference series) into PriceData."

    def add_arguments(self, parser):
        parser.add_argument(
            "--data-dir",
            default=os.path.join(str(django_settings.BASE_DIR), "data"),
            help="Directory holding stage_a/ and tsmom/ (default: <BASE_DIR>/data)",
        )
        parser.add_argument(
            "--tickers",
            default="",
            help="Comma-separated subset of stage_a tickers to load (default: all)",
        )
        parser.add_argument(
            "--tail-dir",
            default="",
            help=(
                "Directory of later bars (same CSV shape as stage_a) to splice "
                "onto the staged scale (default: none)"
            ),
        )
        parser.add_argument(
            "--start",
            default="",
            help=(
                "Drop bars before this date (YYYY-MM-DD).  SPY is never clipped: "
                "the rebalance grid is anchored on the SPY calendar"
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and report, write nothing",
        )

    def handle(self, *args, **options):
        root = options["data_dir"]
        stage_dir = os.path.join(root, "stage_a")
        tsmom_dir = os.path.join(root, "tsmom")
        files = sorted(glob.glob(os.path.join(stage_dir, "*.csv")))
        if not files:
            raise CommandError(
                f"no price panel at {stage_dir}; data/ is gitignored, so this "
                "command only runs where the CSV panel has been staged"
            )

        wanted = {t.strip().upper() for t in options["tickers"].split(",") if t.strip()}
        if wanted:
            files = [p for p in files if os.path.basename(p)[:-4].upper() in wanted]
            if not files:
                raise CommandError(f"no stage_a CSV matches {sorted(wanted)}")

        sources: Dict[str, List[Tuple[date, float, float, float, float, float]]] = {}
        tail_dir = options["tail_dir"]
        spliced = 0
        for path in files:
            ticker = os.path.basename(path)[:-4].upper()
            rows = _read_stage_a(path)
            if tail_dir:
                tail_path = os.path.join(tail_dir, f"{ticker}.csv")
                if os.path.exists(tail_path):
                    rows, ratio = _splice_rows(rows, _read_stage_a(tail_path))
                    if ratio is not None:
                        spliced += 1
            sources[ticker] = rows

        for ticker in REFERENCE_TICKERS:
            path = os.path.join(tsmom_dir, f"{ticker}.csv")
            if not os.path.exists(path):
                raise CommandError(f"missing reference series {path}")
            rows = _read_reference(path)
            if tail_dir:
                tail_path = os.path.join(tail_dir, f"{ticker}.csv")
                if os.path.exists(tail_path):
                    rows, _ = _splice_rows(rows, _read_reference(tail_path))
            sources[ticker] = rows

        if tail_dir:
            self.stdout.write(f"spliced {spliced} tickers onto the staged scale")

        start = options["start"]
        if start:
            start_day = date.fromisoformat(start)
            dropped = 0
            for ticker in list(sources):
                if ticker == "SPY":
                    # The rebalance grid is anchored on the SPY calendar, so the
                    # SPY series has to reach back to REBAL_ANCHOR.
                    continue
                rows = sources[ticker]
                kept = [r for r in rows if r[0] >= start_day]
                dropped += len(rows) - len(kept)
                sources[ticker] = kept
            self.stdout.write(f"clipped {dropped} bars before {start_day}")

        total_rows = sum(len(v) for v in sources.values())
        self.stdout.write(
            f"{len(sources)} tickers, {total_rows} bars "
            f"({len(files)} stage_a + {len(REFERENCE_TICKERS)} references)"
        )

        # The engine refuses a panel whose last session the reference series do
        # not cover, and the audited backtest panel ends on the reference date
        # (``backtest_v8 --end`` defaults to 2025-12-30).  Clip the stage_a tail
        # to the references so the loaded panel is the one the headline was
        # measured on, and say how much was dropped.
        ref_end = min(max(r[0] for r in sources[t]) for t in REFERENCE_TICKERS)
        clipped = 0
        for ticker in list(sources):
            if ticker in REFERENCE_TICKERS:
                continue
            rows = sources[ticker]
            kept = [r for r in rows if r[0] <= ref_end]
            clipped += len(rows) - len(kept)
            sources[ticker] = kept
        if clipped:
            self.stdout.write(
                f"clipped {clipped} stage_a bars after {ref_end} "
                "(the reference series stop there)"
            )
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("dry run: nothing written"))
            return

        written = 0
        skipped = 0
        with transaction.atomic():
            stocks = {
                s.ticker: s
                for s in Stock.objects.filter(ticker__in=list(sources))
            }
            missing = [t for t in sources if t not in stocks]
            if missing:
                Stock.objects.bulk_create(
                    [Stock(ticker=t, name=t, is_active=True) for t in missing],
                    ignore_conflicts=True,
                )
                stocks = {
                    s.ticker: s
                    for s in Stock.objects.filter(ticker__in=list(sources))
                }

            for ticker, rows in sources.items():
                stock = stocks[ticker]
                objs = []
                for day, o, h, l, c, v in rows:
                    if max(o, h, l, c) > MAX_PRICE:
                        skipped += 1
                        continue
                    objs.append(
                        PriceData(
                            stock=stock,
                            date=day,
                            open_price=_dec(o),
                            high=_dec(h),
                            low=_dec(l),
                            close=_dec(c),
                            volume=int(v),
                            adjusted_close=_dec(c),
                            session_kind=PriceData.SESSION_RTH,
                            close_minute_et=int(get_market_close_minute(day, "regular")),
                        )
                    )
                for start in range(0, len(objs), BATCH):
                    PriceData.objects.bulk_create(
                        objs[start : start + BATCH],
                        update_conflicts=True,
                        unique_fields=["stock", "date"],
                        update_fields=[
                            "open_price",
                            "high",
                            "low",
                            "close",
                            "volume",
                            "adjusted_close",
                            "session_kind",
                            "close_minute_et",
                        ],
                    )
                written += len(objs)

        self.stdout.write(
            self.style.SUCCESS(
                f"upserted {written} bars across {len(sources)} tickers"
            )
        )
        if skipped:
            self.stdout.write(
                self.style.WARNING(
                    f"skipped {skipped} bars above the PriceData price ceiling "
                    f"({MAX_PRICE})"
                )
            )

        self._load_membership(os.path.join(root, "refs", "membership.csv"))

    def _load_membership(self, path: str) -> None:
        """Upsert the survivorship mask (``data/refs/membership.csv``)."""

        if not os.path.exists(path):
            self.stdout.write(
                self.style.WARNING(
                    f"no membership mask at {path}; the V8 replay will run "
                    "unmasked and will not reproduce the published headline"
                )
            )
            return
        frame = pd.read_csv(
            path, keep_default_na=False, usecols=["ticker", "start_date", "end_date"]
        )
        objs = []
        for row in frame.itertuples(index=False):
            ticker = str(row.ticker).strip().upper()
            start = str(row.start_date).strip()
            end = str(row.end_date).strip()
            if not ticker or not start:
                continue
            objs.append(
                IndexMembership(
                    ticker=ticker,
                    start_date=date.fromisoformat(start),
                    end_date=date.fromisoformat(end) if end else None,
                )
            )
        for start in range(0, len(objs), BATCH):
            IndexMembership.objects.bulk_create(
                objs[start : start + BATCH],
                update_conflicts=True,
                unique_fields=["ticker", "start_date"],
                update_fields=["end_date"],
            )
        self.stdout.write(
            self.style.SUCCESS(f"upserted {len(objs)} membership windows")
        )
