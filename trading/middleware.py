import threading
import logging
from django.utils.deprecation import MiddlewareMixin
from django.core.cache import cache
from django.conf import settings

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

        # Fast cache-based cooldown check to keep request path sub-millisecond
        if cache.get("autotrade_mw_cooldown"):
            return None

        import sys
        if "test" in sys.argv or getattr(settings, "TESTING", False):
            return None

        # If a dedicated background worker daemon is active in cache, do nothing
        if cache.get("autotrader_daemon_active"):
            cache.set("autotrade_mw_cooldown", True, 5)
            return None

        # Check cross-process watchdog status to see if dedicated background daemon is running
        try:
            from trading.services.watchdog import get_watchdog_status
            if get_watchdog_status(stale_threshold_seconds=60).get("active"):
                cache.set("autotrade_mw_cooldown", True, 5)
                return None
        except Exception:
            pass

        try:
            from trading.models import SystemSettings
            s = SystemSettings.get_settings()
            if not s.auto_trading_enabled:
                return None

            # Dynamic debounce: rapid-fire mode runs every rapid_fire_interval_seconds (e.g. 5s), standard mode checks at execution interval (capped at 60s)
            debounce_timeout = max(2, s.rapid_fire_interval_seconds or 5) if s.rapid_fire_enabled else min(60, max(5, s.execution_interval_minutes * 60))
            if not cache.add("autotrade_mw_debounce_key", True, timeout=debounce_timeout):
                return None

            from trading.services.autotrader import AutoTraderService
            service = AutoTraderService()
            if service.should_run():
                if _autotrade_lock.acquire(blocking=False):
                    def worker():
                        try:
                            from django.db import connection
                            from trading.services.watchdog import pulse_heartbeat
                            pulse_heartbeat(source="middleware", mode="fallback_cycle", stage="executing")
                            connection.close_if_unusable_or_obsolete()
                            logger.info("[AutoTradeMiddleware] Triggering background auto-trade cycle...")
                            service.run_cycle()
                            pulse_heartbeat(source="middleware", mode="fallback_cycle", stage="completed")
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

