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
from pathlib import Path
from typing import Iterator, Optional

from contextlib import contextmanager

_LOCK_SUBDIR = "quanttrader-locks"


def _lock_path(name: str) -> Path:
    digest = hashlib.sha256(str(name).encode("utf-8")).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / _LOCK_SUBDIR / f"{digest}.lock"


class InterProcessLock:
    """A non-blocking exclusive lock backed by an OS file lock.

    ``acquire()`` returns ``False`` instead of waiting, which is what an
    overlapping trading cycle wants: skip, do not queue a second set of orders.
    """

    def __init__(self, name: str):
        self.path = _lock_path(name)
        self._fp: Optional[object] = None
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

                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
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
                msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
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


def portfolio_rebalance_lock_name(portfolio_id: object) -> str:
    return f"rebalance:portfolio:{portfolio_id}"


__all__ = [
    "InterProcessLock",
    "interprocess_lock",
    "portfolio_rebalance_lock_name",
]
