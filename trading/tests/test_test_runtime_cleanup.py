"""#200: test-runtime directories are reclaimed, not leaked per process."""

import importlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from trading.services.test_runtime import (
    TEST_RUNTIME_PREFIX,
    cleanup_stale_test_runtime_dirs,
    remove_test_runtime_dir,
)

_CHILD_CODE = (
    "import os, sys; "
    "sys.argv = ['manage.py', 'test']; "
    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', "
    "'momentum_trader.settings'); "
    "import django; "
    "from django.conf import settings; "
    "assert settings.TESTING, 'TESTING must be detected from argv'; "
    "assert settings.RUNTIME_DIR.is_dir(), 'runtime dir must exist while running'; "
    "print('RUNTIME=' + str(settings.RUNTIME_DIR))"
)


class TestRuntimeCleanupTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="runtime-cleanup-test-"))

    def tearDown(self):
        remove_test_runtime_dir([self.root])

    def _runtime_dir(self, name, age_seconds):
        path = self.root / f"{TEST_RUNTIME_PREFIX}{name}"
        path.mkdir()
        (path / "logs").mkdir()
        (path / "logs" / "audit.jsonl").write_text("x", encoding="utf-8")
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def _run_testing_child(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(settings.BASE_DIR) + os.pathsep + env.get(
            "PYTHONPATH", ""
        )
        return subprocess.run(
            [sys.executable, "-c", _CHILD_CODE],
            cwd=settings.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )

    def test_old_orphans_are_removed_and_new_or_excluded_ones_are_kept(self):
        old = self._runtime_dir("old", 2 * 24 * 3600)
        fresh = self._runtime_dir("fresh", 60)
        excluded = self._runtime_dir("current", 2 * 24 * 3600)

        removed = cleanup_stale_test_runtime_dirs(
            self.root,
            exclude=excluded,
            max_age_seconds=24 * 3600,
        )

        self.assertEqual(removed, 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(excluded.exists())

    def test_testing_process_removes_its_runtime_dir_on_exit(self):
        result = self._run_testing_child()

        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(
            line
            for line in result.stdout.splitlines()
            if line.startswith("RUNTIME=")
        )
        runtime_dir = Path(line.split("=", 1)[1])
        self.assertTrue(runtime_dir.name.startswith(TEST_RUNTIME_PREFIX))
        # The child proved the directory existed while it ran; a clean exit
        # must now reclaim it instead of orphaning one directory per process.
        self.assertFalse(runtime_dir.exists())

    def test_testing_process_sweeps_a_crashed_process_orphan(self):
        stale = Path(
            tempfile.mkdtemp(prefix=f"{TEST_RUNTIME_PREFIX}crashed-")
        )
        try:
            (stale / "logs").mkdir()
            (stale / "logs" / "audit.jsonl").write_text("x", encoding="utf-8")
            old = time.time() - 2 * 24 * 3600
            os.utime(stale, (old, old))
            result = self._run_testing_child()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(stale.exists())
        finally:
            remove_test_runtime_dir([stale])

    def test_remove_test_runtime_dir_reclaims_read_only_files(self):
        path = self.root / f"{TEST_RUNTIME_PREFIX}readonly"
        path.mkdir()
        audit_file = path / "audit.jsonl"
        audit_file.write_text("x", encoding="utf-8")
        os.chmod(audit_file, 0o400)

        remove_test_runtime_dir([path])

        self.assertFalse(path.exists())

    def test_audit_modules_do_not_leak_temp_directories(self):
        child_temp = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="audit-leak-probe-")
            )
        )
        # Run the audit rotation tests in-process with tempfile redirected so
        # this check also works under the offline guard, which blocks the
        # child interpreter that an out-of-process run would need.
        module = importlib.import_module(
            "trading.tests.test_legacy_audit_rotation"
        )
        suite = unittest.TestLoader().loadTestsFromModule(module)
        result = unittest.TestResult()
        leaked_paths = []
        try:
            with patch.object(tempfile, "tempdir", str(child_temp)):
                suite.run(result)
            leaked_paths = sorted(child_temp.glob("legacy-audit-*"))
        finally:
            # Reclaim anything an inner test leaked before failing the probe.
            # Otherwise the regression check itself would add to the %TEMP%
            # pollution it exists to prevent (#247).
            remove_test_runtime_dir(leaked_paths)
        self.assertTrue(
            result.wasSuccessful(),
            "audit tests failed: "
            + repr([*result.failures, *result.errors]),
        )
        leaked = sorted(path.name for path in leaked_paths)
        self.assertEqual(leaked, [], f"audit tests leaked temp dirs: {leaked}")
