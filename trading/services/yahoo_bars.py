"""Yahoo Finance daily-bar downloader shared by the V8 panel refresh.

``fetch`` returns raw OHLC plus the adjusted close and the bar's session
provenance.  The V8 panel refresh (``trading.services.v8_panel``) rescales the
raw fields onto the stored adjusted scale; the legacy ETF history seeder used
the same downloader before it was retired with V10.1.
"""

from __future__ import annotations

import json
import urllib.request
from datetime import date, datetime, timedelta, timezone as dt_timezone

from trading.models import PriceData
from trading.services.market_calendar import (
    get_market_close_minute,
    is_market_holiday,
    to_eastern_time,
)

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
        # Never substitute the raw close: a NULL adjusted close is what the
        # panel refresh uses to force a re-fetch.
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


__all__ = ["epoch", "fetch", "normalize_bars", "yahoo_bar_provenance"]
