import importlib
import logging

from django.apps import AppConfig
from django.db.backends.signals import connection_created

logger = logging.getLogger(__name__)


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

        # Application logs are an operator surface too: broker/driver exception
        # text must never reveal a credential.  Install before any other app
        # startup work logs anything.
        try:
            from trading.services.redaction import install_log_redaction

            install_log_redaction()
        except Exception:
            logger.exception("[Startup] Could not install log redaction.")

        # Enforce global default socket timeout to prevent indefinite blocking in third-party SDKs and network calls
        try:
            socket.setdefaulttimeout(25.0)
        except Exception:
            pass

        connection_created.connect(enable_sqlite_optimizations)
        # Importing these modules registers the audit/execution-quality signal
        # receivers and the ``check --deploy`` checks.  A failure here silently
        # disables those hooks, so never swallow it: log the full traceback and
        # keep starting the rest of the app.
        for module_name in ("trading.signals", "trading.checks"):
            try:
                importlib.import_module(module_name)
            except Exception:
                logger.exception(
                    "[Startup] Failed to import %s; its hooks/checks are "
                    "disabled for this process.",
                    module_name,
                )

        # Autonomous trading daemon is completely decoupled from Django process lifecycle.
        # Run exclusively via standalone command: python manage.py run_autotrader

