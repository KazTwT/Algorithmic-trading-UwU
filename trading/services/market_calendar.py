"""
Market Calendar & Trading Session Service
Provides authoritative US equity market session status (NYSE/NASDAQ 9:30 AM - 4:00 PM ET).
Prevents off-hours order accumulation and opening bell queue floods.
"""

from datetime import datetime, time, date, timedelta, timezone as dt_timezone
from typing import Tuple, Dict, Any
import logging

logger = logging.getLogger(__name__)

# Standard US Equity Market Holidays (observed dates for recent & upcoming years)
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
}


def get_eastern_time() -> datetime:
    """Returns the current datetime in US Eastern Time (handling daylight savings)."""
    try:
        import zoneinfo
        eastern = zoneinfo.ZoneInfo("America/New_York")
        return datetime.now(eastern)
    except Exception:
        # Fallback to UTC-4 (approximate Eastern Daylight Time)
        return datetime.now(dt_timezone(timedelta(hours=-4)))


def is_market_open(dt: datetime = None) -> bool:
    """
    Checks if the US stock market is currently open for regular trading.
    Regular trading hours: Monday through Friday, 9:30 AM to 4:00 PM Eastern Time,
    excluding official NYSE/NASDAQ holidays.
    """
    if dt is None:
        dt = get_eastern_time()
    elif dt.tzinfo is None:
        try:
            import zoneinfo
            eastern = zoneinfo.ZoneInfo("America/New_York")
            dt = dt.replace(tzinfo=eastern)
        except Exception:
            dt = dt.replace(tzinfo=dt_timezone(timedelta(hours=-4)))
    else:
        try:
            import zoneinfo
            eastern = zoneinfo.ZoneInfo("America/New_York")
            dt = dt.astimezone(eastern)
        except Exception:
            dt = dt.astimezone(dt_timezone(timedelta(hours=-4)))

    # Check weekend (0=Monday, 6=Sunday)
    if dt.weekday() >= 5:
        return False

    # Check holidays
    if dt.date() in US_MARKET_HOLIDAYS:
        return False

    # Regular session minutes: 09:30 to 16:00
    minute_of_day = dt.hour * 60 + dt.minute
    market_open_minute = 9 * 60 + 30   # 9:30 AM ET
    market_close_minute = 16 * 60      # 4:00 PM ET

    return market_open_minute <= minute_of_day < market_close_minute


def get_market_session_info() -> Dict[str, Any]:
    """Returns comprehensive market session status, next open/close, and formatted strings."""
    now_et = get_eastern_time()
    is_open = is_market_open(now_et)
    
    minute_of_day = now_et.hour * 60 + now_et.minute
    market_open_minute = 9 * 60 + 30
    market_close_minute = 16 * 60

    if is_open:
        remaining_minutes = market_close_minute - minute_of_day
        rem_h = remaining_minutes // 60
        rem_m = remaining_minutes % 60
        status_detail = f"Closes in {rem_h}h {rem_m}m (4:00 PM ET)"
    else:
        if now_et.weekday() >= 5:
            status_detail = "Closed (Opens Monday 9:30 AM ET)"
        elif minute_of_day < market_open_minute:
            until_open = market_open_minute - minute_of_day
            rem_h = until_open // 60
            rem_m = until_open % 60
            status_detail = f"Opens in {rem_h}h {rem_m}m (9:30 AM ET)"
        else:
            status_detail = "Closed (Opens next trading day 9:30 AM ET)"

    return {
        "is_open": is_open,
        "status_text": "Market Open" if is_open else "Market Closed",
        "status_detail": status_detail,
        "time_et": now_et.strftime("%I:%M %p ET"),
        "date_et": now_et.strftime("%Y-%m-%d"),
        "is_weekday": now_et.weekday() < 5,
    }
