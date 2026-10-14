import threading
import logging
from django.utils.deprecation import MiddlewareMixin

logger = logging.getLogger(__name__)

_autotrade_lock = threading.Lock()


class AutoTradeBackgroundMiddleware(MiddlewareMixin):
    """
    Background automation middleware.
    When Auto-Trading is enabled in Settings, automatically evaluates intervals
    and runs trading cycles in a background worker thread with zero user latency.
    """

    def process_request(self, request):
        # Skip static and media files
        path = request.path_info
        if path.startswith("/static/") or path.startswith("/media/") or path.startswith("/favicon"):
            return None

        # Try to run background cycle if due
        try:
            from trading.models import SystemSettings
            s = SystemSettings.get_settings()
            if not s.auto_trading_enabled:
                return None

            from trading.services.autotrader import AutoTraderService
            service = AutoTraderService()
            if service.should_run():
                # Attempt to acquire lock without blocking web request
                if _autotrade_lock.acquire(blocking=False):
                    def worker():
                        try:
                            logger.info("[AutoTradeMiddleware] Triggering background auto-trade cycle...")
                            service.run_cycle()
                        except Exception as e:
                            logger.error(f"[AutoTradeMiddleware] Background auto-trade error: {e}")
                        finally:
                            _autotrade_lock.release()

                    t = threading.Thread(target=worker, daemon=True, name="AutoTraderDaemonThread")
                    t.start()
        except Exception as ex:
            # Never fail user request due to background check
            logger.debug(f"[AutoTradeMiddleware] Check error: {ex}")

        return None
