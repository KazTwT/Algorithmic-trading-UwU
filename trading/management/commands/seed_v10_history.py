"""Seed the V10.1 ETF universe with daily bars from Yahoo Finance.

Fetches ``QQQ``, ``TQQQ``, ``QLD`` and ``BIL`` (raw close + adjusted close)
and upserts them into ``trading_pricedata``. Idempotent: rows are updated in
place keyed on ``(stock, date)``.
"""

import json
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Min, Max

from trading.models import PriceData, Stock
from trading.services.market_calendar import (
    get_market_close_minute,
    is_market_holiday,
    to_eastern_time,
)
from trading.services.overnight_policy import OVERNIGHT_ERA_START

TICKERS = ("QQQ", "TQQQ", "QLD", "BIL")
DEFAULT_START = date(2010, 1, 1)
DEFAULT_END = date(2030, 1, 1)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def epoch(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=dt_timezone.utc).timestamp())


def fetch(ticker, start, end):
    if isinstance(end, datetime):
        end = end.date()
    # Yahoo treats ``period2`` as an exclusive boundary and stamps daily bars
    # at 09:30 ET.  Asking for midnight UTC of ``end`` therefore drops the
    # ``end`` session itself, so the auto-repair could never fetch today's
    # completed close.  Request the next UTC midnight so ``end`` is inclusive.
    period2 = epoch(end + timedelta(days=1))
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        f"?period1={epoch(start)}&period2={period2}&interval=1d&events=div%2Csplit"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    result = payload["chart"]["result"][0]
    stamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    adjusted = (result.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose") or []

    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    bars = []
    for i, stamp in enumerate(stamps):
        if i >= len(closes) or closes[i] is None:
            continue
        close = float(closes[i])
        if close <= 0:
            continue
        open_ = opens[i] if i < len(opens) and opens[i] is not None else close
        high = highs[i] if i < len(highs) and highs[i] is not None else max(open_, close)
        low = lows[i] if i < len(lows) and lows[i] is not None else min(open_, close)
        volume = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
        # Never substitute the raw close: a NULL adjusted close is what
        # history_is_stale/ensure_v10_history use to force a re-fetch.
        adj = (
            adjusted[i]
            if i < len(adjusted) and adjusted[i] is not None
            else None
        )
        day, session_kind, close_minute = yahoo_bar_provenance(stamp)
        bars.append(
            (
                day,
                open_,
                high,
                low,
                close,
                int(volume),
                float(adj) if adj is not None else None,
                session_kind,
                close_minute,
            )
        )
    return bars


def yahoo_bar_provenance(stamp) -> tuple:
    """Classify a Yahoo daily bar from its timestamp.

    Yahoo timestamps a US daily bar at the *start* of its aggregation window.
    A 09:30 ET stamp therefore proves the window is the regular session, which
    ends at the official 16:00 (or 13:00 early) close.  Any other stamp -- an
    overnight or 24-hour aggregate, or an unexpected vendor change -- is stored
    as unknown and the engine refuses it rather than guessing.
    """

    et = to_eastern_time(datetime.fromtimestamp(stamp, tz=dt_timezone.utc))
    day = et.date()
    minute = et.hour * 60 + et.minute
    if day.weekday() < 5 and not is_market_holiday(day) and minute == 9 * 60 + 30:
        return day, PriceData.SESSION_RTH, get_market_close_minute(day)
    return day, PriceData.SESSION_UNKNOWN, None


def quantize(value):
    return Decimal(str(round(float(value), 4)))


def normalize_bars(bars):
    """Collapse repeated session dates and return them in ascending order.

    Providers occasionally repeat a timestamp (a corrected bar, a DST-stamped
    duplicate, a paging overlap).  A repeated date would hit the
    ``(stock, date)`` unique constraint and abort the whole batch, so the last
    copy of a session wins and the list is de-duplicated before the upsert.
    """

    by_day = {}
    for bar in bars:
        by_day[bar[0]] = bar
    return [by_day[day] for day in sorted(by_day)]


class Command(BaseCommand):
    help = "Seed V10.1 ETF history (QQQ, TQQQ, QLD, BIL) into trading_pricedata."

    def add_arguments(self, parser):
        parser.add_argument(
            "--tickers",
            nargs="+",
            default=list(TICKERS),
            help="Tickers to seed (default: QQQ TQQQ QLD BIL).",
        )
        parser.add_argument(
            "--start",
            default=DEFAULT_START.isoformat(),
            help="Start date YYYY-MM-DD (default 2010-01-01).",
        )
        parser.add_argument(
            "--end",
            default=DEFAULT_END.isoformat(),
            help="End date YYYY-MM-DD (default 2030-01-01).",
        )
        parser.add_argument(
            "--gap-check",
            action="store_true",
            help="Print per-ticker session-gap vs QQQ calendar.",
        )
        parser.add_argument(
            "--backfill-adj",
            action="store_true",
            help=(
                "Set adjusted_close = close on rows where it is NULL, then "
                "exit. Assumes no split or distribution inside the stored "
                "window; only correct for a synthetic or already-adjusted "
                "series. The engine refuses a NULL adjusted close, so a "
                "provider that omits adjclose leaves the whole series "
                "unusable until this is run."
            ),
        )

    def handle(self, *args, **options):
        try:
            start = date.fromisoformat(options["start"])
            end = date.fromisoformat(options["end"])
        except ValueError as exc:
            raise CommandError(str(exc))

        tickers = [t.upper() for t in options["tickers"]]
        created_total = 0
        updated_total = 0

        if options["backfill_adj"]:
            # Repair path: a provider that omits adjclose leaves every row
            # unusable to the engine, which refuses a NULL adjusted close
            # rather than build a mixed series.  Copying close into it is only
            # right when the stored window contains no split or distribution.
            from django.db.models import F

            total = 0
            for ticker in tickers:
                qs = PriceData.objects.filter(
                    stock__ticker=ticker,
                    adjusted_close__isnull=True,
                    close__isnull=False,
                )
                n = qs.update(adjusted_close=F("close"))
                total += n
                self.stdout.write(f"{ticker}: backfilled adjusted_close on {n} rows")
            self.stdout.write(
                self.style.WARNING(
                    f"backfilled {total} rows assuming no corporate actions in "
                    "the stored window"
                )
            )
            return

        for ticker in tickers:
            self.stdout.write(f"Fetching {ticker} ...")
            try:
                bars = fetch(ticker, start, end)
            except Exception as exc:
                raise CommandError(f"{ticker}: fetch failed: {exc}")
            if not bars:
                self.stdout.write(self.style.WARNING(f"{ticker}: NO BARS RETURNED"))
                continue
            bars = normalize_bars(bars)
            # Never persist a live same-day partial bar as a close.  The
            # strategy would read an unfinished session and size an order from
            # it; the daily refresher stores it once the session is complete.
            from trading.services.v10_history import completed_sessions_only

            bars = completed_sessions_only(bars)
            if not bars:
                self.stdout.write(
                    self.style.WARNING(f"{ticker}: only an incomplete same-day bar returned")
                )
                continue

            stock, _ = Stock.objects.get_or_create(
                ticker=ticker, defaults={"name": f"{ticker} ETF", "sector": "ETF"}
            )
            stock.name = stock.name or f"{ticker} ETF"
            stock.sector = stock.sector or "ETF"
            stock.is_active = True
            stock.save(update_fields=["name", "sector", "is_active"])

            existing = {
                row[0]: (row[1], row[2])
                for row in PriceData.objects.filter(stock=stock).values_list(
                    "date", "id", "adjusted_close"
                )
            }
            to_create = []
            to_update = []
            for bar in bars:
                day, open_, high, low, close, volume, adj = bar[:7]
                if len(bar) >= 9:
                    session_kind, close_minute = bar[7], bar[8]
                else:
                    # A test or legacy fetcher returned the old 7-tuple.  The
                    # pre-launch daily feed was RTH by construction; an
                    # unstamped post-launch bar cannot be proven, so fail
                    # closed.
                    session_kind = (
                        PriceData.SESSION_RTH
                        if day < OVERNIGHT_ERA_START
                        else PriceData.SESSION_UNKNOWN
                    )
                    close_minute = (
                        get_market_close_minute(day)
                        if session_kind == PriceData.SESSION_RTH
                        else None
                    )
                if day in existing:
                    existing_id, existing_adj = existing[day]
                    # Never erase a valid adjusted close because this provider
                    # response omitted adjclose for an existing session.
                    if adj is None and existing_adj is not None:
                        adj = existing_adj
                else:
                    existing_id = None
                values = dict(
                    open_price=quantize(open_),
                    high=quantize(high),
                    low=quantize(low),
                    close=quantize(close),
                    volume=volume,
                    adjusted_close=(
                        quantize(adj) if adj is not None else None
                    ),
                    session_kind=session_kind,
                    close_minute_et=close_minute,
                )
                if existing_id is not None:
                    to_update.append(
                        PriceData(
                            id=existing_id, stock=stock, date=day, **values
                        )
                    )
                else:
                    to_create.append(PriceData(stock=stock, date=day, **values))

            if to_create:
                PriceData.objects.bulk_create(to_create, batch_size=500)
            if to_update:
                PriceData.objects.bulk_update(
                    to_update,
                    [
                        "open_price",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "adjusted_close",
                        "session_kind",
                        "close_minute_et",
                    ],
                    batch_size=500,
                )
            if to_create or to_update:
                from trading.services.price_cache import invalidate_latest_close_cache

                invalidate_latest_close_cache(stock_ids=[stock.id])
            created_total += len(to_create)
            updated_total += len(to_update)
            self.stdout.write(
                self.style.SUCCESS(
                    f"{ticker}: {len(bars)} bars {bars[0][0]} -> {bars[-1][0]} "
                    f"(+{len(to_create)} new, {len(to_update)} updated)"
                )
            )
            time.sleep(1.0)

        self.stdout.write(
            self.style.SUCCESS(f"TOTAL: +{created_total} new, {updated_total} updated")
        )

        if options["gap_check"]:
            calendar = set(
                PriceData.objects.filter(stock__ticker="QQQ").values_list("date", flat=True)
            )
            for ticker in tickers:
                qs = PriceData.objects.filter(stock__ticker=ticker)
                agg = qs.aggregate(c=Count("id"), first=Min("date"), last=Max("date"))
                if not agg["c"] or agg["first"] is None:
                    self.stdout.write(
                        self.style.WARNING(f"{ticker}: no rows; gap check skipped")
                    )
                    continue
                days = set(qs.values_list("date", flat=True))
                missing_adj = qs.filter(adjusted_close__isnull=True).count()
                missing_raw = qs.filter(close__isnull=True).count()
                expected = {d for d in calendar if d >= agg["first"]}
                gaps = len(expected - days)
                self.stdout.write(
                    f"{ticker}: rows={agg['c']} {agg['first']} -> {agg['last']} "
                    f"missing_adj={missing_adj} missing_close={missing_raw} "
                    f"session_gaps_vs_QQQ={gaps}"
                )
