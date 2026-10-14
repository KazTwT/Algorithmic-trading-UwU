from datetime import datetime, timezone, timedelta
from django.conf import settings
from portfolio.models import Portfolio
import logging

logger = logging.getLogger(__name__)


def market_status(request):
    """Context processor providing real-time market hours status, API integration status, and portfolios."""
    try:
        import zoneinfo
        eastern = zoneinfo.ZoneInfo("America/New_York")
        now_et = datetime.now(eastern)
    except Exception:
        # Fallback to standard US Eastern Daylight offset (UTC-4)
        now_et = datetime.now(timezone(timedelta(hours=-4)))

    is_weekday = 0 <= now_et.weekday() <= 4
    # US Market regular trading hours: 9:30 AM to 4:00 PM ET
    minute_of_day = now_et.hour * 60 + now_et.minute
    market_open_minute = 9 * 60 + 30   # 09:30
    market_close_minute = 16 * 60      # 16:00

    is_open = is_weekday and (market_open_minute <= minute_of_day < market_close_minute)

    # Check API keys
    massive_configured = bool(getattr(settings, "MASSIVE_API_KEY", "").strip())
    snaptrade_configured = bool(
        getattr(settings, "SNAPTRADE_CLIENT_ID", "").strip()
        and getattr(settings, "SNAPTRADE_CLIENT_SECRET", "").strip()
    )

    portfolios = Portfolio.objects.filter(is_active=True)

    try:
        from trading.models import SystemSettings
        system_settings = SystemSettings.get_settings()
    except Exception:
        system_settings = None

    return {
        "is_market_open": is_open,
        "market_status_text": "Market Open" if is_open else "Market Closed",
        "market_time_et": now_et.strftime("%I:%M %p ET"),
        "has_massive_key": massive_configured,
        "has_snaptrade_keys": snaptrade_configured,
        "sidebar_portfolios": portfolios,
        "system_settings": system_settings,
    }

