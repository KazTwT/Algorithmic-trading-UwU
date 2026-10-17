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

    from django.core.cache import cache

    portfolios = cache.get("sidebar_active_portfolios")
    if portfolios is None:
        portfolios = list(Portfolio.objects.filter(is_active=True))
        cache.set("sidebar_active_portfolios", portfolios, 15)

    try:
        from trading.models import SystemSettings
        system_settings = SystemSettings.get_settings()
    except Exception:
        system_settings = None

    connected_ports = [p for p in portfolios if p.snaptrade_account_id and p.snaptrade_user_id]
    main_portfolio = connected_ports[0] if connected_ports else (portfolios[0] if portfolios else None)
    is_broker_connected = bool(main_portfolio and main_portfolio.snaptrade_account_id and getattr(main_portfolio, 'snaptrade_user_secret', ''))

    return {
        "is_market_open": session_info["is_open"],
        "market_status_text": session_info["status_text"],
        "market_status_detail": session_info["status_detail"],
        "market_time_et": session_info["time_et"],
        "has_massive_key": massive_configured,
        "has_snaptrade_keys": snaptrade_configured,
        "sidebar_portfolios": portfolios,
        "main_portfolio": main_portfolio,
        "is_broker_connected": is_broker_connected,
        "system_settings": system_settings,
    }
