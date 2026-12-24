"""
Market Calendar & Trading Session Service
Provides authoritative US equity market session status (NYSE/NASDAQ 9:30 AM - 4:00 PM ET).
Prevents off-hours order accumulation and opening bell queue floods.
"""

from datetime import datetime, time, date, timedelta, timezone as dt_timezone, tzinfo
from typing import Tuple, Dict, Any, Optional
import logging

logger = logging.getLogger(__name__)

from functools import lru_cache
from zoneinfo import ZoneInfo

# The IANA database carries the actual EST/EDT transition instants.  The old
# helper picked a fixed -4/-5 offset from the *date*, which was wrong for the
# hours around a DST change and depended on the server's local calendar date.
EASTERN_TZ = ZoneInfo("America/New_York")

# NYSE holiday and early-close rules, computed for any year.  The old static
# tables ended in 2027 and silently treated every later holiday as a trading
# day, so the live gate would submit orders on an exchange holiday.


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th ``weekday`` (Mon=0) of a month."""
    first = date(year, month, 1)
    return first + timedelta(days=((weekday - first.weekday()) % 7) + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed_fixed(year: int, month: int, day: int) -> date:
    d = date(year, month, day)
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _observed_new_year(year: int) -> date:
    """New Year's Day observance, including the NYSE Rule 7.2 exception.

    Unlike other fixed holidays, a Saturday New Year's Day is NOT observed on
    the preceding Friday: Dec 31 stays a real trading session (e.g. 2021-12-31
    and 2027-12-31).  A Sunday New Year's Day is observed on Monday.
    """

    d = date(year, 1, 1)
    if d.weekday() == 5:
        return d
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous computus)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=64)
def _market_holidays(year: int) -> frozenset:
    days = set()
    # New Year's observed can fall on Dec 31 of the previous calendar year, but
    # a Saturday New Year is not observed on Friday (NYSE Rule 7.2).
    for check_year in (year, year + 1):
        observed = _observed_new_year(check_year)
        if observed.year == year:
            days.add(observed)
    days.update(
        {
            _nth_weekday(year, 1, 0, 3),          # MLK
            _nth_weekday(year, 2, 0, 3),          # Washington's Birthday
            _easter_sunday(year) - timedelta(days=2),  # Good Friday
            _last_weekday(year, 5, 0),            # Memorial Day
            _observed_fixed(year, 7, 4),          # Independence Day
            _nth_weekday(year, 9, 0, 1),          # Labor Day
            _nth_weekday(year, 11, 3, 4),         # Thanksgiving
            _observed_fixed(year, 12, 25),        # Christmas
        }
    )
    # Juneteenth became an NYSE holiday in 2022.  2020-06-19 and 2021-06-18
    # were real trading sessions and must not be dropped from V10 history.
    if year >= 2022:
        days.add(_observed_fixed(year, 6, 19))
    return frozenset(days)


@lru_cache(maxsize=64)
def _market_early_closes(year: int) -> frozenset:
    days = set()
    holidays = _market_holidays(year)
    for candidate in (date(year, 7, 3), date(year, 12, 24)):
        if candidate.weekday() < 5 and candidate not in holidays:
            days.add(candidate)
    days.add(_nth_weekday(year, 11, 3, 4) + timedelta(days=1))  # Black Friday
    return frozenset(days)


def is_market_holiday(day: date) -> bool:
    return day in _market_holidays(day.year)


def is_market_early_close(day: date) -> bool:
    return day in _market_early_closes(day.year)


def is_trading_day(day: date) -> bool:
    """A weekday NYSE session (not a weekend or exchange holiday)."""
    return day.weekday() < 5 and not is_market_holiday(day)


def get_eastern_tz_for_date(d: Optional[date] = None) -> tzinfo:
    """Return the Eastern Time zone (IANA EST/EDT rules).

    ``d`` is accepted for API compatibility; the zone object resolves the
    correct offset for every instant, including the DST transition hours.
    """
    return EASTERN_TZ


def get_eastern_time() -> datetime:
    """Returns the current datetime in US Eastern Time (DST-aware)."""
    return datetime.now(EASTERN_TZ)


def to_eastern_time(dt: datetime) -> datetime:
    """Converts any datetime to US Eastern Time (Resolves CAL-02, Flaw 18).

    A naive datetime is treated as UTC, matching the previous contract.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.astimezone(EASTERN_TZ)


def et_zone_label(dt: datetime) -> str:
    """``EST`` or ``EDT`` for the instant, after converting to Eastern."""
    return to_eastern_time(dt).tzname() or "ET"


def format_et(dt: datetime, fmt: str = "%d %b %H:%M") -> str:
    """Format a stored (UTC) datetime in US Eastern with an explicit EST/EDT suffix.

    Display only — stored values stay UTC.  Naive datetimes are treated as UTC,
    matching ``to_eastern_time``.  The suffix is the real zone abbreviation for
    the instant, so a July timestamp reads EDT and a December one reads EST.
    """
    local = to_eastern_time(dt)
    return f"{local.strftime(fmt)} {local.tzname() or 'ET'}"


def previous_trading_session(day: date) -> date:
    """Return the last completed NYSE session strictly before ``day``.

    Weekends and the holiday table are skipped.  Used by the V10.1 host to
    pin the decision to the session whose close it is allowed to act on, so a
    stale feed (or an incomplete same-day bar) is reported as *not ready*
    instead of being traded as if it were yesterday's close.
    """

    cursor = day - timedelta(days=1)
    while cursor.weekday() >= 5 or is_market_holiday(cursor):
        cursor -= timedelta(days=1)
    return cursor


def next_trading_session(day: date) -> date:
    """Return the first NYSE session strictly after ``day``."""

    cursor = day + timedelta(days=1)
    while cursor.weekday() >= 5 or is_market_holiday(cursor):
        cursor += timedelta(days=1)
    return cursor


def day_order_session(created_at: datetime) -> date:
    """The session a DAY order belongs to.

    An order placed after the close, on a weekend, or on a holiday belongs to
    the *next* trading session.  Comparing raw UTC calendar dates expired such
    an order at the next open, before it ever had a session to trade in.
    """

    created_et = to_eastern_time(created_at)
    day = created_et.date()
    minute = created_et.hour * 60 + created_et.minute
    if is_trading_day(day) and minute < get_market_close_minute(day):
        return day
    return next_trading_session(day)


def expected_decision_session(now: Optional[datetime] = None) -> date:
    """The completed close a live cycle may act on.

    Before the close the only complete session is the prior one.  Once the
    current session has closed (including the 13:00 early-close calendar), its
    final bar is the signal for the next open.  Always returning "yesterday"
    made a just-closed session look stale and blocked every post-close cycle.
    """

    now_et = to_eastern_time(now) if now is not None else get_eastern_time()
    today = now_et.date()
    if today.weekday() < 5 and not is_market_holiday(today):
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
    if is_market_early_close(d):
        return 13 * 60  # 1:00 PM ET early close
    return 16 * 60      # 4:00 PM ET regular close


def session_close_passed(
    session: date,
    now: Optional[datetime] = None,
) -> bool:
    """True once ``session``'s regular close (16:00/13:00 ET) has passed.

    A DAY order expires with its session, not at ET midnight: after the close
    the evening evaluator must expire it instead of filling it at a night
    print, and before the session starts it is still queued for that session.
    """

    now_et = to_eastern_time(now) if now is not None else get_eastern_time()
    if now_et.date() > session:
        return True
    if now_et.date() < session:
        return False
    minute = now_et.hour * 60 + now_et.minute
    return minute >= get_market_close_minute(session, "regular")


def session_open_passed(
    session: date,
    now: Optional[datetime] = None,
) -> bool:
    """True once ``session``'s regular 09:30 ET open has arrived."""

    now_et = to_eastern_time(now) if now is not None else get_eastern_time()
    if now_et.date() > session:
        return True
    if now_et.date() < session:
        return False
    return (now_et.hour * 60 + now_et.minute) >= 9 * 60 + 30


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
    return 9 * 60 + 30, get_market_close_minute(
        d or get_eastern_time().date(), "regular"
    )


def is_market_open(dt: Optional[datetime] = None, session: str = "regular") -> bool:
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
    if is_market_holiday(dt.date()):
        return False

    minute_of_day = dt.hour * 60 + dt.minute
    market_open_minute, market_close_minute = get_session_window(session, dt.date())

    return market_open_minute <= minute_of_day < market_close_minute


def get_market_session_info(dt: Optional[datetime] = None, session: str = "regular") -> Dict[str, Any]:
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
    is_early_close = session == "regular" and is_market_early_close(d)

    close_label = (
        "11:00 PM ET (23-Hour Test)"
        if session == "twenty_three_hour"
        else "8:00 PM ET"
        if session == "extended"
        else "1:00 PM ET (Early Close)"
        if is_early_close
        else "4:00 PM ET"
    )

    # Determine the next real trading session first; holiday weekends can make
    # "Monday" wrong (e.g. MLK Monday -> Tuesday).
    next_open = None
    if not is_open:
        cursor = now_et
        if minute_of_day >= market_close_minute or now_et.weekday() >= 5 or is_market_holiday(d):
            cursor = cursor + timedelta(days=1)
        while cursor.weekday() >= 5 or is_market_holiday(cursor.date()):
            cursor = cursor + timedelta(days=1)
        next_open = cursor.replace(
            hour=market_open_minute // 60,
            minute=market_open_minute % 60,
            second=0,
            microsecond=0,
        )

    open_time_label = (
        f"{market_open_minute // 60}:{market_open_minute % 60:02d} AM ET"
    )

    if is_open:
        remaining_minutes = market_close_minute - minute_of_day
        rem_h = remaining_minutes // 60
        rem_m = remaining_minutes % 60
        status_detail = f"Closes in {rem_h}h {rem_m}m ({close_label})"
    else:
        if now_et.weekday() >= 5 or is_market_holiday(d):
            next_label = (
                next_open.strftime("%A") if next_open else "the next session"
            )
            status_detail = f"Closed (Opens {next_label} {open_time_label})"
        elif minute_of_day < market_open_minute:
            until_open = market_open_minute - minute_of_day
            h = until_open // 60
            m = until_open % 60
            status_detail = f"Pre-Market (Opens in {h}h {m}m at {open_time_label})"
        else:
            status_detail = "After Hours (Closed at " + close_label + ")"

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
