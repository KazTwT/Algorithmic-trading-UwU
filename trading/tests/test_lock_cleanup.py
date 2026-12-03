"""#180: stale lock files are reclaimed without deleting held locks."""

import os
import tempfile
import time
import uuid
from pathlib import Path

from django.test import SimpleTestCase

from trading.services.process_lock import (
    InterProcessLock,
    _lock_path,
    cleanup_stale_lock_files,
    portfolio_rebalance_lock_name,
)


class LockCleanupTests(SimpleTestCase):
    def test_old_unheld_lock_file_is_removed(self):
        path = _lock_path(f"cleanup-{uuid.uuid4().hex}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        old = time.time() - 8 * 86400
        os.utime(path, (old, old))

        removed = cleanup_stale_lock_files(max_age_seconds=7 * 86400)

        self.assertGreaterEqual(removed, 1)
        self.assertFalse(path.exists())

    def test_held_lock_file_is_preserved(self):
        name = portfolio_rebalance_lock_name(f"held-{uuid.uuid4().hex}")
        lock = InterProcessLock(name)
        self.assertTrue(lock.acquire())
        path = _lock_path(name)
        try:
            old = time.time() - 8 * 86400
            os.utime(path, (old, old))

            cleanup_stale_lock_files(max_age_seconds=7 * 86400)

            self.assertTrue(path.exists())
        finally:
            lock.release()
