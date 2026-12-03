"""#227: every OS lock must share the database namespace but keep its own key."""

import os
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from trading.management.commands.run_autotrader import SingleInstanceLock
from trading.services import process_lock


class LockNamespaceContractTests(SimpleTestCase):
    _NAMES = (
        "portfolio:1",
        "sor:1:QQQ:BUY",
        "autotrader-single-instance",
    )

    def _paths(self, namespace):
        with patch.dict(
            os.environ, {"QUANTTRADER_LOCK_NAMESPACE": namespace}, clear=False
        ):
            return (
                {name: process_lock._lock_path(name) for name in self._NAMES},
                SingleInstanceLock().lockfile_path,
            )

    def test_locks_share_the_database_namespace_and_keep_distinct_keys(self):
        paths_a, single_a = self._paths("database-a")
        paths_b, single_b = self._paths("database-b")

        # Same database: every lock key is a distinct file.
        self.assertEqual(
            len(set(paths_a.values())), len(self._NAMES)
        )
        # Different databases: the same logical lock resolves elsewhere.
        for name in self._NAMES:
            self.assertNotEqual(paths_a[name], paths_b[name])
        # The daemon lock uses the same namespace as portfolio/SOR locks.
        self.assertEqual(Path(single_a), paths_a["autotrader-single-instance"])
        self.assertEqual(Path(single_b), paths_b["autotrader-single-instance"])
        self.assertNotEqual(single_a, single_b)

    def test_lock_files_live_under_the_shared_temp_directory(self):
        paths, single = self._paths("database-a")
        for path in list(paths.values()) + [single]:
            self.assertIn("quanttrader-locks", str(path))
