"""Disposable runtime directories for the test suite.

Django's test settings need isolated audit/data directories, but a plain
``mkdtemp`` leaves one directory behind for every test process.  This module
owns the prefix, the normal-exit cleanup, and the best-effort sweep of older
orphans.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Iterable, Optional

TEST_RUNTIME_PREFIX = "quanttrader-test-runtime-"
STALE_AFTER_SECONDS = 6 * 60 * 60


def remove_test_runtime_dir(paths: Iterable[Path]) -> None:
    """Best-effort removal of test runtime directories.

    Windows can hold file handles slightly longer than POSIX, so a plain
    ``rmtree`` may fail on the first attempt.  Clear read-only bits and retry
    once rather than leaking the directory (and its synthetic audit logs).
    """

    for path in paths:
        path = Path(path)
        if not path.exists():
            continue
        try:
            shutil.rmtree(path)
            continue
        except OSError:
            pass
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    os.chmod(os.path.join(root, name), 0o700)
                except OSError:
                    pass
        shutil.rmtree(path, ignore_errors=True)


def cleanup_stale_test_runtime_dirs(
    temp_root: Optional[Path] = None,
    *,
    exclude: Optional[Path] = None,
    max_age_seconds: int = STALE_AFTER_SECONDS,
) -> int:
    """Remove old test-runtime directories; never touch the live one.

    A crashed test process cannot run its exit hook, so the next test process
    sweeps directories older than ``max_age_seconds``.  Concurrent runs are
    protected by that age threshold.
    """

    root = Path(temp_root or tempfile.gettempdir())
    excluded = Path(exclude).resolve() if exclude is not None else None
    cutoff = time.time() - max(0, int(max_age_seconds))
    removed = 0
    for path in root.glob(f"{TEST_RUNTIME_PREFIX}*"):
        try:
            if not path.is_dir():
                continue
            if excluded is not None and path.resolve() == excluded:
                continue
            if path.stat().st_mtime > cutoff:
                continue
            remove_test_runtime_dir([path])
            if not path.exists():
                removed += 1
        except OSError:
            continue
    return removed
