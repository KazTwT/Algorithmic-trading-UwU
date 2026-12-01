"""
Market Calendar & Trading Session Service
Provides authoritative US equity market session status (NYSE/NASDAQ 9:30 AM - 4:00 PM ET).
Prevents off-hours order accumulation and opening bell queue floods.
"""

from datetime import datetime, time, date, timedelta, timezone as dt_timezone
from typing import Tuple, Dict, Any, Optional
import logging

logger = logging.getLogger(__name__)

# Standard US Equity Market Holidays (observed dates for 2025 - 2027, Resolves CAL-04)
US_MARKET_HOLIDAYS = {
    # 2025
    date(2025, 1, 1),   # New Year's Day
    date(2025, 1, 20),  # Martin Luther King Jr. Day
    date(2025, 2, 17),  # Washington's Birthday (Presidents Day)
    date(2025, 4, 18),  # Good Friday
    date(2025, 5, 26),  # Memorial Day
    date(2025, 6, 19),  # Juneteenth
    date(2025, 7, 4),   # Independence Day
    date(2025, 9, 1),   # Labor Day
    date(2025, 11, 27), # Thanksgiving Day
    date(2025, 12, 25), # Christmas Day
    # 2026
    date(2026, 1, 1),   # New Year's Day
    date(2026, 1, 19),  # Martin Luther King Jr. Day
    date(2026, 2, 16),  # Washington's Birthday
    date(2026, 4, 3),   # Good Friday
    date(2026, 5, 25),  # Memorial Day
    date(2026, 6, 19),  # Juneteenth
    date(2026, 7, 3),   # Independence Day (observed)
    date(2026, 9, 7),   # Labor Day
    date(2026, 11, 26), # Thanksgiving Day
    date(2026, 12, 25), # Christmas Day
    # 2027
    date(2027, 1, 1),   # New Year's Day
    date(2027, 1, 18),  # Martin Luther King Jr. Day
    date(2027, 2, 15),  # Washington's Birthday
    date(2027, 3, 26),  # Good Friday
    date(2027, 5, 31),  # Memorial Day
    date(2027, 6, 18),  # Juneteenth (observed)
    date(2027, 7, 5),   # Independence Day (observed)
    date(2027, 9, 6),   # Labor Day
    date(2027, 11, 25), # Thanksgiving Day
    date(2027, 12, 24), # Christmas Day (observed)
}

# Official NYSE Early 1:00 PM ET Closes (Resolves CAL-03)
US_MARKET_EARLY_CLOSES = {
    date(2025, 7, 3),   # Day before Independence Day
    date(2025, 11, 28), # Black Friday
    date(2025, 12, 24), # Christmas Eve
    date(2026, 11, 27), # Black Friday
    date(2026, 12, 24), # Christmas Eve
    date(2027, 11, 26), # Black Friday
}


def _is_eastern_dst(d: date) -> bool:
    """Returns True if date is within US Daylight Saving Time (second Sunday of March to first Sunday of November)."""
    march_1 = date(d.year, 3, 1)
    second_sunday_march = march_1 + timedelta(days=((6 - march_1.weekday()) % 7) + 7)
    nov_1 = date(d.year, 11, 1)
    first_sunday_nov = nov_1 + timedelta(days=(6 - nov_1.weekday()) % 7)
    return second_sunday_march <= d < first_sunday_nov


def get_eastern_tz_for_date(d: Optional[date] = None) -> dt_timezone:
    """Returns exact dt_timezone for Eastern Time (UTC-4 in EDT summer, UTC-5 in EST winter) (Resolves CAL-01)."""
    check_date = d or date.today()
    offset_hours = -4 if _is_eastern_dst(check_date) else -5
    return dt_timezone(timedelta(hours=offset_hours))


def get_eastern_time() -> datetime:
    """Returns the current datetime in US Eastern Time (handling daylight savings accurately)."""
    tz = get_eastern_tz_for_date()
    return datetime.now(tz)


def to_eastern_time(dt: datetime) -> datetime:
    """Converts any datetime to US Eastern Time (Resolves CAL-02, Flaw 18)."""
    check_d = dt.date()
    tz = get_eastern_tz_for_date(check_d)
    if dt.tzinfo is None:
        from datetime import timezone as dt_tz
        dt = dt.replace(tzinfo=dt_tz.utc)
    return dt.astimezone(tz)


def previous_trading_session(day: date) -> date:
    """Return the last completed NYSE session strictly before ``day``.

    Weekends and the holiday table are skipped.  Used by the V10.1 host to
    pin the decision to the session whose close it is allowed to act on, so a
    stale feed (or an incomplete same-day bar) is reported as *not ready*
    instead of being traded as if it were yesterday's close.
    """

    cursor = day - timedelta(days=1)
    while cursor.weekday() >= 5 or cursor in US_MARKET_HOLIDAYS:
        cursor -= timedelta(days=1)
    return cursor


def expected_decision_session(now: Optional[datetime] = None) -> date:
    """The completed close a live cycle may act on.

    Before the close the only complete session is the prior one.  Once the
    current session has closed (including the 13:00 early-close calendar), its
    final bar is the signal for the next open.  Always returning "yesterday"
    made a just-closed session look stale and blocked every post-close cycle.
    """

    now_et = to_eastern_time(now) if now is not None else get_eastern_time()
    today = now_et.date()
    if today.weekday() < 5 and today not in US_MARKET_HOLIDAYS:
        minute_of_day = now_et.hour * 60 + now_et.minute
        if minute_of_day >= get_market_close_minute(today, "regular"):
            return today
    return previous_trading_session(today)


def get_market_close_minute(d: date, session: str = "regular") -> int:
    """Returns the closing minute of the day in ET for the selected session."""
    if session == "twenty_three_hour":
        return 23 * 60
    if session == "extended":
        return 20 * 60
    if d in US_MARKET_EARLY_CLOSES:
        return 13 * 60  # 1:00 PM ET early close
    return 16 * 60      # 4:00 PM ET regular close


def get_session_window(session: str = "regular", d: Optional[date] = None) -> Tuple[int, int]:
    """Return ``(open_minute, close_minute)`` in ET for a session mode.

    ``regular`` is the audited V10.1 execution window.  ``extended`` covers
    pre-market through after-hours (04:00-20:00 ET).  ``twenty_three_hour`` is
    an explicit near-continuous test mode (00:00-23:00 ET, one maintenance
    hour); it never changes the default.
    """

    session = (session or "regular").lower()
    if session == "twenty_three_hour":
        return 0, 23 * 60
    if session == "extended":
        return 4 * 60, 20 * 60
    return 9 * 60 + 30, get_market_close_minute(d or date.today(), "regular")


def is_market_open(dt: datetime = None, session: str = "regular") -> bool:
    """
    Checks if the selected US equity session is currently open.
    ``regular`` is 9:30 AM-4:00 PM ET, ``extended`` is 4:00 AM-8:00 PM ET,
    and ``twenty_three_hour`` is 00:00-23:00 ET.  Weekends and NYSE holidays
    remain closed in every mode; this is a trading-session window, not a claim
    that the exchange itself trades 23 hours.
    """
    if dt is None:
        dt = get_eastern_time()
    else:
        dt = to_eastern_time(dt)

    # Check weekend (0=Monday, 6=Sunday)
    if dt.weekday() >= 5:
        return False

    # Check holidays
    if dt.date() in US_MARKET_HOLIDAYS:
        return False

    minute_of_day = dt.hour * 60 + dt.minute
    market_open_minute, market_close_minute = get_session_window(session, dt.date())

    return market_open_minute <= minute_of_day < market_close_minute


def get_market_session_info(dt: datetime = None, session: str = "regular") -> Dict[str, Any]:
    """Returns comprehensive market session status for the selected session mode."""
    if dt is not None:
        now_et = to_eastern_time(dt)
    else:
        now_et = get_eastern_time()

    session = (session or "regular").lower()
    is_open = is_market_open(now_et, session=session)
    d = now_et.date()
    minute_of_day = now_et.hour * 60 + now_et.minute
    market_open_minute, market_close_minute = get_session_window(session, d)
    elapsed_minutes = max(0, minute_of_day - market_open_minute) if is_open else 0
    is_early_close = session == "regular" and d in US_MARKET_EARLY_CLOSES

    close_label = (
        "11:00 PM ET (23-Hour Test)"
        if session == "twenty_three_hour"
        else "8:00 PM ET"
        if session == "extended"
        else "1:00 PM ET (Early Close)"
        if is_early_close
        else "4:00 PM ET"
    )

    if is_open:
        remaining_minutes = market_close_minute - minute_of_day
        rem_h = remaining_minutes // 60
        rem_m = remaining_minutes % 60
        status_detail = f"Closes in {rem_h}h {rem_m}m ({close_label})"
    else:
        if now_et.weekday() >= 5:
            status_detail = "Closed (Opens Monday 9:30 AM ET)"
        elif d in US_MARKET_HOLIDAYS:
            status_detail = "Closed (US Market Holiday)"
        elif minute_of_day < market_open_minute:
            until_open = market_open_minute - minute_of_day
            h = until_open // 60
            m = until_open % 60
            status_detail = f"Pre-Market (Opens in {h}h {m}m at {market_open_minute // 60:02d}:{market_open_minute % 60:02d} ET)"
        else:
            status_detail = "After Hours (Closed at " + close_label + ")"

    # Determine next open session
    next_open = None
    if not is_open:
        cursor = now_et
        if minute_of_day >= market_close_minute or now_et.weekday() >= 5 or d in US_MARKET_HOLIDAYS:
            cursor = cursor + timedelta(days=1)
        while cursor.weekday() >= 5 or cursor.date() in US_MARKET_HOLIDAYS:
            cursor = cursor + timedelta(days=1)
        next_open = cursor.replace(
            hour=market_open_minute // 60,
            minute=market_open_minute % 60,
            second=0,
            microsecond=0,
        )

    status_text = status_detail if not is_open else ("Market Open (Early Close 1:00 PM)" if is_early_close else "Market Open")
    return {
        "is_open": is_open,
        "session": session,
        "status_text": status_text,
        "status_detail": status_detail,
        "time_et": now_et.strftime("%I:%M %p ET"),
        "date_et": now_et.strftime("%Y-%m-%d"),
        "is_weekday": now_et.weekday() < 5,
        "current_time_et": now_et.strftime("%Y-%m-%d %I:%M:%S %p ET"),
        "elapsed_minutes": elapsed_minutes,
        "total_session_minutes": market_close_minute - market_open_minute,
        "is_early_close": is_early_close,
        "session_close_minute": market_close_minute,
        "session_progress_pct": round(min(100.0, max(0.0, (elapsed_minutes / max(1, market_close_minute - market_open_minute)) * 100.0)), 1) if is_open else 0.0,
        "next_market_open": next_open.strftime("%a %b %d at %I:%M %p ET") if next_open else None,
    }
