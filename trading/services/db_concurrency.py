import time
import random
import logging
import sqlite3
from contextlib import contextmanager
from typing import Optional, Callable, Any
from django.db import connection, transaction, connections
from django.db.utils import OperationalError as DjangoOperationalError

logger = logging.getLogger(__name__)

# Core SQLite PRAGMAs for high-concurrency WAL mode
SQLITE_WAL_PRAGMAS = [
    "PRAGMA journal_mode=WAL;",
    "PRAGMA synchronous=NORMAL;",
    "PRAGMA busy_timeout=15000;",
    "PRAGMA cache_size=-20000;",      # ~20MB page cache
    "PRAGMA temp_store=MEMORY;",      # temporary tables in memory
    "PRAGMA mmap_size=268435456;",    # 256MB memory mapping
    "PRAGMA wal_autocheckpoint=1000;", # checkpoint every 1000 pages
]


def apply_sqlite_wal_pragmas(db_connection=None) -> None:
    """
    Applies high-throughput WAL mode and concurrency pragmas to an SQLite connection.
    Ensures busy_timeout is set to 15,000ms and synchronous mode is NORMAL.
    """
    conn = db_connection or connection
    if conn.vendor == "sqlite":
        try:
            with conn.cursor() as cursor:
                for pragma in SQLITE_WAL_PRAGMAS:
                    cursor.execute(pragma)
            logger.debug("[DB Concurrency] Applied SQLite WAL pragmas (busy_timeout=15000, synchronous=NORMAL).")
        except Exception as e:
            logger.warning(f"[DB Concurrency] Failed applying SQLite pragmas: {e}")


def is_lock_error(exc: Exception) -> bool:
    """Checks whether an exception indicates an SQLite lock or busy conflict."""
    msg = str(exc).lower()
    return (
        "database is locked" in msg
        or "database table is locked" in msg
        or "busy" in msg
        or "resource temporarily unavailable" in msg
        or "cannot start a transaction within a transaction" in msg
    )


@contextmanager
def atomic_transaction(
    using: Optional[str] = None,
    savepoint: bool = True,
):
    """
    A concurrency-safe context manager wrapping Django's transaction.atomic().
    Ensures position ledger updates and order creations commit cleanly.
    """
    db_alias = using or "default"
    with transaction.atomic(using=db_alias, savepoint=savepoint):
        yield


def execute_atomic_with_retry(
    func: Callable[..., Any],
    *args: Any,
    using: Optional[str] = None,
    max_retries: int = 5,
    initial_delay: float = 0.05,
    backoff_factor: float = 2.0,
    **kwargs: Any,
) -> Any:
    """
    Executes a callable inside an atomic transaction, retrying the entire
    operation if transient SQLite database lock contention is encountered.
    """
    db_alias = using or "default"
    db_conn = connections[db_alias]

    for attempt in range(1, max_retries + 1):
        try:
            with transaction.atomic(using=db_alias):
                return func(*args, **kwargs)
        except (DjangoOperationalError, sqlite3.OperationalError) as exc:
            if is_lock_error(exc) and attempt < max_retries:
                sleep_time = (initial_delay * (backoff_factor ** (attempt - 1))) + random.uniform(0.01, 0.05)
                logger.warning(
                    f"[DB Concurrency] SQLite lock contention (attempt {attempt}/{max_retries}): {exc}. "
                    f"Retrying in {sleep_time:.3f}s..."
                )
                try:
                    db_conn.close_if_unusable_or_obsolete()
                except Exception:
                    pass
                time.sleep(sleep_time)
            else:
                logger.error(
                    f"[DB Concurrency] Atomic execution failed after {attempt} attempts: {exc}",
                    exc_info=True,
                )
                raise


def retry_on_db_lock(
    max_retries: int = 5,
    initial_delay: float = 0.05,
    backoff_factor: float = 2.0,
):
    """
    Decorator that retries database read/write functions when encountering
    transient SQLite database locks.
    """
    def decorator(func: Callable) -> Callable:
        def wrapper(*args, **kwargs) -> Any:
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (DjangoOperationalError, sqlite3.OperationalError) as exc:
                    if is_lock_error(exc) and attempt < max_retries:
                        sleep_time = (initial_delay * (backoff_factor ** (attempt - 1))) + random.uniform(0.01, 0.05)
                        logger.warning(
                            f"[DB Concurrency] Lock in {func.__name__} (attempt {attempt}/{max_retries}): {exc}. "
                            f"Retrying in {sleep_time:.3f}s..."
                        )
                        time.sleep(sleep_time)
                    else:
                        raise
        return wrapper
    return decorator
