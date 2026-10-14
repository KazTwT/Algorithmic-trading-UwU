import threading
import logging
from django.utils.deprecation import MiddlewareMixin
from django.core.cache import cache

logger = logging.getLogger(__name__)

_autotrade_lock = threading.Lock()


class AutoTradeBackgroundMiddleware(MiddlewareMixin):
    """
    Background automation middleware.
    When Auto-Trading is enabled and no dedicated background worker process is running,
    periodically evaluates execution intervals with a 60-second cooldown to keep web pages fast.
    """

    def process_request(self, request):
        path = request.path_info
        # Skip static files, media files, and real-time polling API requests
        if (
            path.startswith("/static/")
            or path.startswith("/media/")
            or path.startswith("/api/")
            or path.startswith("/favicon")
        ):
            return None

        # If a dedicated background worker daemon is active, do nothing
        if cache.get("autotrader_daemon_active"):
            return None

        import sys
        if "test" in sys.argv:
            return None

        # Debounce: check at most once every 60 seconds to guarantee zero lag on page navigation
        if not cache.add("autotrade_mw_debounce_key", True, timeout=60):
            return None

        try:
            from trading.models import SystemSettings
            s = SystemSettings.get_settings()
            if not s.auto_trading_enabled:
                return None

            from trading.services.autotrader import AutoTraderService
            service = AutoTraderService()
            if service.should_run():
                if _autotrade_lock.acquire(blocking=False):
                    def worker():
                        try:
                            from django.db import connection
                            connection.close_if_unusable_or_obsolete()
                            logger.info("[AutoTradeMiddleware] Triggering background auto-trade cycle...")
                            service.run_cycle()
                        except Exception as e:
                            logger.error(f"[AutoTradeMiddleware] Background auto-trade error: {e}")
                        finally:
                            try:
                                from django.db import connection
                                connection.close()
                            except Exception:
                                pass
                            _autotrade_lock.release()

                    t = threading.Thread(target=worker, daemon=True, name="AutoTraderDaemonThread")
                    t.start()
        except Exception as ex:
            logger.debug(f"[AutoTradeMiddleware] Check error: {ex}")

        return None

