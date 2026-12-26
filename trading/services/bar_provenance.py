"""Daily-bar provenance: which stored close is provably a regular-session close.

Nasdaq and NYSE Arca added a 23-hour weekday session on 2026-12-06.  From that
date a daily bar labelled only by *calendar date* is ambiguous: it can be an
RTH bar (close 16:00 / 13:00 early close), a bar aggregated through the 20:00
post-market close, an unfinished bar for the current calendar day, or a
night-session bar whose trade date is the *next* business day.

The V8 engine replays its cross-section on regular-session closes, so a stored
bar must prove it is one.  This module is deliberately pure (no models, no
broker calls) so the rule can be tested against synthetic fixtures:

* :func:`rth_close_problem` decides whether a stored daily bar is provably an
  RTH close.  Anything else is refused; the engine never falls back to "the
  latest bar".
* :func:`completed_sessions_only` drops a same-day partial bar until that
  session has actually closed.
* :func:`provider_daily_bar_fields` stamps the provenance for a daily bar a
  price provider returned.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, List, Optional

from trading.services.market_calendar import (
    get_eastern_time,
    get_market_close_minute,
    is_market_holiday,
    is_trading_day,
)

# The date the 23/5 sessions become the live market structure.  Bars before
# this date come from the legacy daily feeds and are RTH by construction; bars
# on/after it must carry explicit provenance.
OVERNIGHT_ERA_START = date(2026, 12, 6)


def rth_close_problem(
    bar_date: date,
    session_kind: Optional[str],
    close_minute_et: Optional[int],
) -> Optional[str]:
    """Return why ``bar_date`` is *not* a provable RTH close, or ``None``.

    The legacy daily feed used by this repo before the launch (Yahoo chart
    ``interval=1d``) was an RTH aggregate by convention, so rows written before
    2026-12-06 remain usable even though they predate the provenance columns.
    A vendor that exposes pre/post/overnight trades (for example Massive or
    Alpaca's separate feeds) must not be assumed to be RTH just because the
    interval is one day.  From 2026-12-06 onward a row must say it is an RTH bar
    *and* record the matching close minute; anything else is refused, and the
    engine treats the session as missing rather than using the newest bar.
    """

    kind = (session_kind or "").strip().lower()

    if bar_date.weekday() >= 5 or is_market_holiday(bar_date):
        return (
            f"{bar_date} is not an NYSE/Nasdaq trading day; a daily close "
            "cannot be struck on a closed session"
        )

    if kind and kind not in ("rth", "unknown"):
        return (
            f"{bar_date} is a {kind} bar, not a regular-session close; "
            "refusing to use a 23/5/pre/post/partial bar as a daily close"
        )

    expected_close = int(get_market_close_minute(bar_date, "regular"))
    if close_minute_et is not None and int(close_minute_et) != expected_close:
        return (
            f"{bar_date} bar closed at minute {close_minute_et} ET, but the "
            f"regular session closes at {expected_close}; refusing an "
            "off-session close"
        )

    if bar_date >= OVERNIGHT_ERA_START:
        if kind != "rth" or close_minute_et is None:
            return (
                f"{bar_date} is on/after the 23/5 launch but has no explicit "
                "RTH provenance (session_kind='rth' and the 16:00/13:00 close "
                "minute); refusing to trade on an unverified daily close"
            )

    return None


def rth_close_is_proven(
    bar_date: date,
    session_kind: Optional[str],
    close_minute_et: Optional[int],
) -> bool:
    return rth_close_problem(bar_date, session_kind, close_minute_et) is None


def completed_sessions_only(
    bars: List[Any], now: Optional[datetime] = None
) -> List[Any]:
    """Drop a same-day bar until that session has actually closed.

    Yahoo (and most daily feeds) return a live partial bar while the market is
    open.  Storing it as a closing price makes the engine read an unfinished
    session and size an order against it.  After the regular/early close the
    bar is final and is kept.
    """

    now_et = now or get_eastern_time()
    today = now_et.date()
    minute = now_et.hour * 60 + now_et.minute
    today_complete = minute >= get_market_close_minute(today)

    def _bar_day(bar):
        # Support both the tuple bars used by the fetchers and the dict bars
        # returned by the legacy provider client.
        return bar.get("date") if isinstance(bar, dict) else bar[0]

    return [
        bar
        for bar in bars
        if is_trading_day(_bar_day(bar))
        and (
            _bar_day(bar) < today
            or (_bar_day(bar) == today and today_complete)
        )
    ]


def provider_daily_bar_fields(day: date) -> dict:
    """Provenance for a daily bar returned by the price providers.

    ``massive_client.fetch_stock_data`` asks Yahoo/Polygon for ``timespan=day``
    aggregates, which are regular-session bars.  Post-launch rows must say so
    explicitly; the default ``unknown`` is refused by the engine as an
    unverified close.
    """

    return {
        "session_kind": "rth",
        "close_minute_et": get_market_close_minute(day),
    }


__all__ = [
    "OVERNIGHT_ERA_START",
    "completed_sessions_only",
    "provider_daily_bar_fields",
    "rth_close_is_proven",
    "rth_close_problem",
]
