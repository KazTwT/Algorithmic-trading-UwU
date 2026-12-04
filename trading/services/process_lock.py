"""Cross-process advisory file locks for the trading runtime.

Django's default LocMem cache is per-process, so ``cache.add(lock_key, ...)``
cannot stop a web-triggered rebalance and the autotrader daemon from running
the same portfolio cycle at the same time.  The two processes then both read
the pre-trade book and submit opposite BIL orders.  These helpers provide an
OS-level, non-blocking, per-process-and-per-machine lock for that critical
section.

Lock files live under the OS temp directory (never in the repository) and are
keyed by a stable name, so every process on the host resolves the same path.
The lock is released on process exit even if the process crashes.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Optional

from contextlib import contextmanager

from decouple import config

_LOCK_SUBDIR = "quanttrader-locks"


def _lock_namespace() -> str:
    """Identify the database this runtime is trading.

    A host-global name let a test run, a second checkout, or a parallel test
    database hold the same lock and make an unrelated runtime skip an order.
    An explicit ``QUANTTRADER_LOCK_NAMESPACE`` override lets a test that
    deliberately spawns a second interpreter point it at the same database.
    """
    override = config("QUANTTRADER_LOCK_NAMESPACE", default="").strip()
    if override:
        return hashlib.sha256(override.encode("utf-8")).hexdigest()[:16]
    try:
        from django.conf import settings

        testing = bool(getattr(settings, "TESTING", False))
    except Exception:
        testing = "test" in " ".join(__import__("sys").argv)
    try:
        from django.db import connection

        info = connection.settings_dict
        ident = "|".join(
            str(info.get(key) or "")
            for key in ("ENGINE", "NAME", "HOST", "PORT")
        )
    except Exception:
        ident = config("SQLITE_PATH", default="").strip() or os.getcwd()
    if testing:
        # Parallel guarded-suite runs share the same in-memory test database
        # name; without a per-process component they would hold each other's
        # order-fill locks and randomly skip fills.  Production keeps the
        # per-database namespace so separate processes still coordinate.
        ident = f"{ident}|test-pid:{os.getpid()}"
    return hashlib.sha256(ident.encode("utf-8")).hexdigest()[:16]


def _lock_path(name: str) -> Path:
    digest = hashlib.sha256(
        f"{_lock_namespace()}:{name}".encode("utf-8")
    ).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / _LOCK_SUBDIR / f"{digest}.lock"


class InterProcessLock:
    """A non-blocking exclusive lock backed by an OS file lock.

    ``acquire()`` returns ``False`` instead of waiting, which is what an
    overlapping trading cycle wants: skip, do not queue a second set of orders.
    """

    def __init__(self, name: str):
        self.path = _lock_path(name)
        self._fp: Optional[Any] = None
        self.is_locked = False

    def acquire(self) -> bool:
        if self.is_locked:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fp = open(self.path, "a+")
            fp.seek(0)
            if os.name == "nt":
                import msvcrt

                getattr(msvcrt, "locking")(fp.fileno(), getattr(msvcrt, "LK_NBLCK"), 1)
            else:
                import fcntl

                lock_flags = getattr(fcntl, "LOCK_EX") | getattr(
                    fcntl, "LOCK_NB"
                )
                fcntl.flock(fp.fileno(), lock_flags)  # type: ignore[attr-defined]
            self._fp = fp
            self.is_locked = True
            return True
        except (OSError, IOError):
            try:
                fp.close()
            except Exception:
                pass
            self._fp = None
            self.is_locked = False
            return False

    def release(self) -> None:
        fp = self._fp
        self._fp = None
        if not self.is_locked or fp is None:
            self.is_locked = False
            return
        try:
            if os.name == "nt":
                import msvcrt

                fp.seek(0)
                getattr(msvcrt, "locking")(fp.fileno(), getattr(msvcrt, "LK_UNLCK"), 1)
            else:
                import fcntl

                fcntl.flock(  # type: ignore[attr-defined]
                    fp.fileno(), getattr(fcntl, "LOCK_UN")
                )
        except Exception:
            pass
        finally:
            try:
                fp.close()
            except Exception:
                pass
            self.is_locked = False


@contextmanager
def interprocess_lock(name: str) -> Iterator[bool]:
    """Yield ``True`` when the exclusive lock was acquired, else ``False``."""

    lock = InterProcessLock(name)
    acquired = lock.acquire()
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


def cleanup_stale_lock_files(max_age_seconds: float = 7 * 86400) -> int:
    """Remove old, unheld lock files from the shared lock directory.

    A held lock is skipped (non-blocking acquire fails).  Removing an unlocked
    file is safe: the next acquirer recreates it.  Without this, every test PID
    namespace and every checkout left a permanent file behind.
    """

    root = Path(tempfile.gettempdir()) / _LOCK_SUBDIR
    if not root.is_dir():
        return 0
    removed = 0
    cutoff = time.time() - max_age_seconds
    for path in root.glob("*.lock"):
        try:
            if path.stat().st_mtime > cutoff:
                continue
            fd = os.open(str(path), os.O_RDWR)
        except OSError:
            continue
        try:
            if os.name == "nt":
                import msvcrt

                getattr(msvcrt, "locking")(fd, getattr(msvcrt, "LK_NBLCK"), 1)
            else:
                import fcntl

                lock_flags = getattr(fcntl, "LOCK_EX") | getattr(
                    fcntl, "LOCK_NB"
                )
                fcntl.flock(fd, lock_flags)  # type: ignore[attr-defined]
        except OSError:
            os.close(fd)
            continue
        try:
            os.close(fd)
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


@contextmanager
def portfolio_locked(portfolio: Any, *, already_locked: bool = False) -> Iterator[bool]:
    """Serialize an order path and refresh the book under the lock.

    Callers that already hold the portfolio lock pass ``already_locked=True``;
    the portfolio row is still refreshed so cash/equity are revalidated under
    the same exclusion boundary.
    """

    if already_locked:
        portfolio.refresh_from_db()
        yield True
        return
    with interprocess_lock(portfolio_rebalance_lock_name(portfolio.pk)) as acquired:
        if acquired:
            portfolio.refresh_from_db()
        yield acquired


def portfolio_rebalance_lock_name(portfolio_id: object) -> str:
    return f"rebalance:portfolio:{portfolio_id}"


def portfolio_sync_lock(method):
    """Serialize a broker reconciliation with rebalance/manual cycles.

    On contention the method does not rewrite the book; it returns the local
    positions and marks the sync partial so the next cycle retries.
    """
    from functools import wraps

    @wraps(method)
    def wrapper(self, portfolio, *args, **kwargs):
        if kwargs.pop("already_locked", False):
            return method(self, portfolio, *args, **kwargs)
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        if not lock.acquire():
            portfolio._broker_sync_ok = False
            portfolio._broker_sync_error = (
                "portfolio cycle lock is held by another process"
            )
            return list(
                portfolio.positions.exclude(quantity=0).select_related("stock")
            )
        try:
            return method(self, portfolio, *args, **kwargs)
        finally:
            lock.release()

    return wrapper


def pending_order_fill_lock_name(portfolio_id: object) -> str:
    """Fills serialize on the same per-portfolio lock as rebalance/manual runs.

    A separate fill namespace let a settlement land between a rebalance's
    position and open-order snapshots, duplicating sells and inflating cash.
    """
    return portfolio_rebalance_lock_name(portfolio_id)


__all__ = [
    "InterProcessLock",
    "interprocess_lock",
    "pending_order_fill_lock_name",
    "portfolio_rebalance_lock_name",
]
