import threading
import logging
from django.utils.deprecation import MiddlewareMixin
from django.core.cache import cache
from django.conf import settings

logger = logging.getLogger(__name__)

_autotrade_lock = threading.Lock()
_supervisor_started = False
_supervisor_lock = threading.Lock()


def _start_autotrader_supervisor() -> bool:
    """
    Run the rapid-fire autotrader loop inside the web process when no external daemon owns it.

    render_start.sh normally launches `run_autotrader` with nohup, but a custom Render
    start command (plain gunicorn) skips it. Without this supervisor, cycles only run
    while a browser is hitting the site and the watchdog reads DEAD between requests.

    The loop is started directly instead of via `call_command`, because the command's
    startup work (log pruning, portfolio restore, keep-alive pinger) can take minutes on
    a cold container, during which nothing pulses and the daemon looks dead. Holding the
    OS-level SingleInstanceLock for the whole loop keeps the web supervisor from
    duplicating an external daemon, and lets it take over if that daemon dies.
    """
    global _supervisor_started
    with _supervisor_lock:
        if _supervisor_started:
            return True
        _supervisor_started = True

    def _supervise():
        import time
        from trading.management.commands.run_autotrader import SingleInstanceLock
        from trading.services.autotrader import AutoTraderService
        from trading.models import SystemSettings
        from trading.services.watchdog import pulse_heartbeat

        while True:
            lock = SingleInstanceLock()
            if not lock.acquire():
                # An external `run_autotrader` daemon owns the lock and is pulsing.
                time.sleep(15)
                continue
            try:
                settings_obj = SystemSettings.get_settings()
                try:
                    from trading.services.market_regime import ensure_benchmark_history
                    ensure_benchmark_history()
                except Exception as bench_err:
                    logger.warning(f"[AutoTradeSupervisor] SPY benchmark seed note: {bench_err}")
                pulse_heartbeat(
                    source="run_autotrader",
                    mode="rapid_fire",
                    stage="supervisor_start",
                    status="HEALTHY",
                )
                AutoTraderService().run_rapid_fire(
                    poll_interval=float(getattr(settings_obj, "rapid_fire_interval_seconds", 5) or 5),
                    stream_mode=getattr(settings_obj, "rapid_fire_mode", "hybrid") or "hybrid",
                )
            except Exception as supervisor_err:
                logger.error(f"[AutoTradeSupervisor] Supervisor loop stopped: {supervisor_err}")
            finally:
                lock.release()
            time.sleep(15)

    try:
        threading.Thread(target=_supervise, daemon=True, name="AutoTraderSupervisor").start()
        return True
    except Exception as supervisor_err:
        logger.error(f"[AutoTradeSupervisor] Failed to start supervisor: {supervisor_err}")
        with _supervisor_lock:
            _supervisor_started = False
        return False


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
            if _start_autotrader_supervisor():
                cache.set("autotrade_mw_cooldown", True, 5)
                return None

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
            logger.warning("[AutoTradeMiddleware] Trigger check failed: %s", ex)

        return None

