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
        try:
            import trading.checks  # noqa: F401
        except Exception:
            pass

        # Autonomous trading daemon is completely decoupled from Django process lifecycle.
        # Run exclusively via standalone command: python manage.py run_autotrader

