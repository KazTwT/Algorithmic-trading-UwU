from datetime import datetime, timezone, timedelta
from django.conf import settings
from portfolio.models import Portfolio
from trading.services.market_calendar import get_market_session_info, is_market_open
import logging

logger = logging.getLogger(__name__)


def market_status(request):
    """Context processor providing real-time market hours status, API integration status, and portfolios."""
    session_info = get_market_session_info()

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
        "is_market_open": session_info["is_open"],
        "market_status_text": session_info["status_text"],
        "market_status_detail": session_info["status_detail"],
        "market_time_et": session_info["time_et"],
        "has_massive_key": massive_configured,
        "has_snaptrade_keys": snaptrade_configured,
        "sidebar_portfolios": portfolios,
        "system_settings": system_settings,
    }
