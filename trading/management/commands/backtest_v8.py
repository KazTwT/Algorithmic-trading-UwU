"""Replay Strategy V8 over the stored CSV panel and report its metrics.

This is the *same* code path the live engine uses (``trading.services.strategy_v8``),
so the number printed here is the number the book would have earned had it been
trading the panel.  It is not a separate research script.

The panel is ``data/stage_a/*.csv`` (split/dividend-adjusted daily bars) plus
``data/tsmom/{SPY,QQQ,HYG,IWM}.csv`` for the regime vote and the four beta caps,
and ``data/refs/membership.csv`` for the survivorship mask.  ``data/`` is
gitignored, so this command only runs where the panel exists; it exits with a
clear message rather than silently scoring a partial universe.

Usage::

    py manage.py backtest_v8
    py manage.py backtest_v8 --start 2017-01-03 --end 2025-12-30 --json results/v8_backtest.json
"""

from __future__ import annotations

import glob
import json
import os
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd
from django.conf import settings as django_settings
from django.core.management.base import BaseCommand, CommandError

from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    PRICE_ALIASES,
    V8Config,
    V8Panel,
    replay,
    stats,
)

#: The published headline this command is measured against (Addendum 33).
CLAIM = {
    "cagr": 53.80,
    "sharpe": 1.486,
    "maxdd": -25.85,
    "vol": 32.52,
    "final_100k": 4_750_961,
}

PRICE_ALIASES = PRICE_ALIASES  # re-exported from strategy_v8


def _root() -> str:
    return str(django_settings.BASE_DIR)


def _panel_dir(root: str, panel_root: Optional[str] = None) -> str:
    """The directory holding ``stage_a/``, ``tsmom/`` and ``refs/``.

    ``backtest_v8`` reads ``<root>/data``; the live app keeps the same tree
    under ``DATA_DIR`` (``/var/data/data`` on Render), so a caller that has
    that directory passes it as ``panel_root``.
    """

    return panel_root or os.path.join(root, "data")


def load_panel(
    root: str = "", end: Optional[str] = None, panel_root: Optional[str] = None
) -> V8Panel:
    """Read every CSV in ``data/stage_a`` into one rectangular panel."""

    data_dir = os.path.join(_panel_dir(root, panel_root), "stage_a")
    files = sorted(glob.glob(os.path.join(data_dir, "*.csv")))
    if not files:
        raise CommandError(
            f"no price panel at {data_dir}; data/ is gitignored, so this command "
            "only runs where the CSV panel has been staged"
        )
    closes, highs, lows, vols = {}, {}, {}, {}
    for path in files:
        ticker = os.path.basename(path)[:-4]
        frame = pd.read_csv(path, usecols=["date", "close", "high", "low", "volume"])
        stamps = (
            pd.to_datetime(frame.pop("date"), utc=True)
            .dt.tz_localize(None)
            .dt.normalize()
        )
        if stamps.isna().any() or frame.empty:
            raise CommandError(f"{path}: empty file or missing date")
        frame = frame.set_index(stamps).sort_index()
        if end:
            frame = frame.loc[:end]
        if frame.empty:
            continue
        frame = frame.astype(float)
        tol = 4 * np.spacing(frame.close)
        bad = (
            frame.index.duplicated()
            | ~np.isfinite(frame).all(axis=1)
            | (frame.low <= 0)
            | (frame.low > frame.close + tol)
            | (frame.high < frame.close - tol)
            | (frame.high < frame.low)
            | (frame.volume < 0)
        )
        if bad.any():
            raise CommandError(f"{ticker}: invalid bar on {frame.index[bad][0].date()}")
        closes[ticker] = frame["close"]
        highs[ticker] = frame["high"]
        lows[ticker] = frame["low"]
        vols[ticker] = frame["volume"]

    close = pd.DataFrame(closes).sort_index()
    return V8Panel(
        close=close,
        high=pd.DataFrame(highs).reindex(close.index),
        low=pd.DataFrame(lows).reindex(close.index),
        volume=pd.DataFrame(vols).reindex(close.index),
    )


def load_reference(
    root: str, ticker: str, index: pd.Index, panel_root: Optional[str] = None
) -> pd.Series:
    path = os.path.join(_panel_dir(root, panel_root), "tsmom", f"{ticker}.csv")
    if not os.path.exists(path):
        raise CommandError(f"missing reference series {path}")
    frame = pd.read_csv(path)
    raw = frame["date"] if "date" in frame.columns else frame.iloc[:, 0]
    stamps = pd.to_datetime(raw, utc=True, errors="coerce").dt.tz_localize(None).dt.normalize()
    series = (
        frame.assign(date=stamps)
        .dropna(subset=["date"])
        .drop_duplicates("date")
        .set_index("date")["close"]
        .astype(float)
    )
    aligned = series.reindex(index)
    if not np.isfinite(aligned).all() or (aligned <= 0).any():
        raise CommandError(f"{path}: does not cover the panel's sessions")
    return aligned


def load_membership(
    root: str,
    index: pd.Index,
    columns: pd.Index,
    panel_root: Optional[str] = None,
) -> Optional[pd.DataFrame]:
    path = os.path.join(_panel_dir(root, panel_root), "refs", "membership.csv")
    if not os.path.exists(path):
        return None
    frame = pd.read_csv(
        path, keep_default_na=False, usecols=["ticker", "start_date", "end_date"]
    )
    frame["start_date"] = pd.to_datetime(frame["start_date"], format="%Y-%m-%d")
    open_ended = frame.end_date.eq("")
    frame["end_date"] = pd.to_datetime(
        frame["end_date"].where(~open_ended), format="%Y-%m-%d"
    )
    out = pd.DataFrame(False, index=index, columns=columns)
    for row in frame.itertuples():
        a = index.searchsorted(row.start_date)
        b = len(index) if pd.isna(row.end_date) else index.searchsorted(row.end_date)
        if a >= b:
            continue
        symbol = row.ticker
        if symbol not in columns:
            symbol = PRICE_ALIASES.get(symbol, symbol.replace(".", "-"))
        if symbol in out.columns:
            col = out.columns.get_loc(symbol)
            out.iloc[a:b, col] = True
    return out


class Command(BaseCommand):
    help = "Replay Strategy V8 over the CSV panel and compare to the published headline."

    def add_arguments(self, parser):
        parser.add_argument("--start", default="2017-01-03", help="First decision session.")
        parser.add_argument("--end", default="2025-12-30", help="Last panel session.")
        parser.add_argument("--json", default=None, help="Write the full result to this path.")
        parser.add_argument(
            "--no-caps",
            action="store_true",
            help="Run the book without the four beta caps (the 62%% / -59%% variant).",
        )
        parser.add_argument(
            "--no-membership",
            action="store_true",
            help="Ignore the survivorship mask (every column is a member every day).",
        )

    def handle(self, *args, **options):
        root = _root()
        config: V8Config = DEFAULT_V8_CONFIG
        panel = load_panel(root, end=options["end"])
        if not options["no_membership"]:
            panel.member = load_membership(root, panel.dates, panel.close.columns)
        references = {
            ticker: load_reference(root, ticker, panel.dates)
            for ticker in ("SPY", "QQQ", "HYG", "IWM")
        }

        self.stdout.write(
            f"panel {panel.close.shape[0]}x{panel.close.shape[1]}  "
            f"{panel.dates[0].date()}..{panel.dates[-1].date()}"
        )

        result = replay(
            panel,
            references,
            config,
            start=options["start"],
            strict=True,
            apply_caps=not options["no_caps"],
        )
        sample = result.sample_returns(options["start"])
        metrics = stats(sample)

        self.stdout.write("")
        self.stdout.write(
            f"  CAGR {metrics['cagr'] * 100:7.2f}%   Sharpe {metrics['sharpe']:6.3f}   "
            f"maxDD {metrics['maxdd'] * 100:7.2f}%   vol {metrics['vol'] * 100:6.2f}%"
        )
        self.stdout.write(
            f"  {metrics['n']} sessions  {metrics['start']}..{metrics['end']}  "
            f"$100k -> ${metrics['final_100k']:,.0f}"
        )
        self.stdout.write(
            f"  {result.info['rebalances']} rebalances  "
            f"avg gross {result.info['avg_gross']:.3f}x  "
            f"turnover {result.info['turnover_per_rebal']:.3f}/rebal  "
            f"peak lev {result.info['peak_lev']:.3f}x"
        )

        delta: Dict[str, Any] = {}
        if not options["no_caps"]:
            delta = {
                "cagr_pp": round(metrics["cagr"] * 100 - CLAIM["cagr"], 4),
                "sharpe": round(metrics["sharpe"] - CLAIM["sharpe"], 4),
                "maxdd_pp": round(metrics["maxdd"] * 100 - CLAIM["maxdd"], 4),
                "vol_pp": round(metrics["vol"] * 100 - CLAIM["vol"], 4),
            }
            self.stdout.write("")
            self.stdout.write(
                f"  vs published headline: CAGR {delta['cagr_pp']:+.2f}pp  "
                f"Sharpe {delta['sharpe']:+.3f}  maxDD {delta['maxdd_pp']:+.2f}pp  "
                f"vol {delta['vol_pp']:+.2f}pp"
            )
            if abs(delta["cagr_pp"]) > 0.05 or abs(delta["sharpe"]) > 0.005:
                self.stdout.write(
                    self.style.WARNING(
                        "  WARNING: this replay does not reproduce the published "
                        "headline; do not quote either number until the gap is explained."
                    )
                )

        if options["json"]:
            payload = {
                "claim": CLAIM,
                "metrics": metrics,
                "delta_vs_claim": delta,
                "info": result.info,
                "config": config.as_dict(),
                "start": options["start"],
                "end": options["end"],
                "caps": not options["no_caps"],
                "membership": not options["no_membership"],
            }
            path = options["json"]
            if not os.path.isabs(path):
                path = os.path.join(root, path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
            self.stdout.write(f"  wrote {path}")
