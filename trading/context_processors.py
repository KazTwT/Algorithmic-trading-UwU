from datetime import datetime, timezone, timedelta
from django.conf import settings
from portfolio.models import Portfolio
from trading.services.market_calendar import get_market_session_info, is_market_open
import logging

logger = logging.getLogger(__name__)


def market_status(request):
    """Context processor providing real-time market hours status, API integration status, and portfolios.

    The V10.1 display regime is view-specific (``get_display_regime``); it is
    deliberately not computed here.  Only the dashboard, settings and signals
    views render it, and each already supplies its own payload, so computing
    the retired SPY macro regime on every page was pure overhead.
    """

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

    active_counts = cache.get("context_active_counts")
    if active_counts is None:
        try:
            from trading.models import TradingSignal
            from portfolio.models import Position
            active_counts = {
                "portfolios": len(portfolios),
                "signals": TradingSignal.objects.filter(is_executed=False).count(),
                "positions": Position.objects.filter(quantity__gt=0).count(),
            }
        except Exception:
            active_counts = {"portfolios": len(portfolios), "signals": 0, "positions": 0}
        cache.set("context_active_counts", active_counts, 15)

    try:
        from trading.models import SystemSettings
        system_settings = SystemSettings.get_settings()
    except Exception:
        system_settings = None

    connected_ports = []
    try:
        from trading.services.order_router import _is_broker_connected
        connected_ports = [p for p in portfolios if _is_broker_connected(p)]
    except Exception:
        connected_ports = [p for p in portfolios if p.snaptrade_account_id and p.snaptrade_user_id]
    main_portfolio = connected_ports[0] if connected_ports else (portfolios[0] if portfolios else None)
    is_broker_connected = bool(connected_ports)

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
        "active_counts": active_counts,
    }
