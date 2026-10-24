from django.apps import AppConfig
from django.db.backends.signals import connection_created


def enable_sqlite_optimizations(sender, connection, **kwargs):
    if connection.vendor == 'sqlite':
        try:
            from trading.services.db_concurrency import apply_sqlite_wal_pragmas
            apply_sqlite_wal_pragmas(connection)
        except Exception:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("PRAGMA journal_mode=WAL;")
                    cursor.execute("PRAGMA synchronous=NORMAL;")
                    cursor.execute("PRAGMA busy_timeout=15000;")
                    cursor.execute("PRAGMA cache_size=-64000;")
                    cursor.execute("PRAGMA mmap_size=268435456;")
            except Exception:
                pass


class TradingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'trading'

    def ready(self):
        import socket
        # Enforce global default socket timeout to prevent indefinite blocking in third-party SDKs and network calls
        try:
            socket.setdefaulttimeout(25.0)
        except Exception:
            pass

        connection_created.connect(enable_sqlite_optimizations)
        try:
            import trading.signals  # noqa: F401
        except Exception:
            pass

        self._start_autonomous_trader_daemon()

    def _start_autonomous_trader_daemon(self):
        import sys
        import os
        import time
        import threading
        import logging

        daemon_logger = logging.getLogger("trading.autonomous_daemon")

        # Exclude tests and administrative commands from running background trading
        blacklist = {
            "test",
            "migrate",
            "makemigrations",
            "collectstatic",
            "check",
            "shell",
            "flush",
            "showmigrations",
            "sqlmigrate",
            "squashmigrations",
            "run_autotrader",
        }
        if any(cmd in sys.argv for cmd in blacklist):
            return

        # When running under 'runserver', only start daemon in the inner reloader worker
        if "runserver" in sys.argv and os.environ.get("RUN_MAIN") != "true":
            return

        def _worker():
            time.sleep(4.0)
            daemon_logger.info("[AutoTrader Daemon] In-process autonomous trading daemon active.")
            while True:
                try:
                    from django.core.cache import cache

                    # If an external standalone worker is active, yield to prevent contention
                    if cache.get("autotrader_daemon_active"):
                        time.sleep(5.0)
                        continue

                    from trading.models import SystemSettings
                    s = SystemSettings.get_settings()
                    if s.auto_trading_enabled:
                        from trading.services.autotrader import AutoTraderService
                        service = AutoTraderService()
                        if service.should_run():
                            from django.db import connection
                            connection.close_if_unusable_or_obsolete()
                            daemon_logger.info("[AutoTrader Daemon] Autonomous cycle triggered (background daemon)...")
                            service.run_cycle()

                    sleep_secs = max(
                        2,
                        s.rapid_fire_interval_seconds
                        if getattr(s, "rapid_fire_enabled", False)
                        else (s.execution_interval_minutes * 60 if s.execution_interval_minutes else 30),
                    )
                    time.sleep(min(sleep_secs, 10))
                except Exception as ex:
                    daemon_logger.debug(f"[AutoTrader Daemon] Iteration exception: {ex}")
                    time.sleep(5.0)

        t = threading.Thread(target=_worker, daemon=True, name="InProcessAutoTraderDaemon")
        t.start()

