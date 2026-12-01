"""#68: tests must never touch the real kill switch, snapshot, or heartbeat."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from trading.services import portfolio_restorer, watchdog
from trading.services.risk_manager import RiskGuardrailService


class TestRuntimePathIsolationTests(SimpleTestCase):
    def test_runtime_dir_is_a_temp_directory(self):
        self.assertTrue(settings.TESTING)
        self.assertNotEqual(Path(settings.RUNTIME_DIR), Path(settings.BASE_DIR))

    def test_kill_switch_lives_in_the_test_runtime(self):
        path = RiskGuardrailService.get_kill_switch_file_path()
        self.assertEqual(Path(path).parent, Path(settings.RUNTIME_DIR))
        self.assertNotEqual(Path(path).parent, Path(settings.BASE_DIR))

    def test_recovery_snapshot_lives_in_the_test_runtime(self):
        self.assertEqual(
            Path(portfolio_restorer.SNAPSHOT_PATH).parent,
            Path(settings.RUNTIME_DIR),
        )
        self.assertNotEqual(
            Path(portfolio_restorer.SNAPSHOT_PATH).parent,
            Path(settings.BASE_DIR),
        )

    def test_watchdog_heartbeat_lives_in_the_test_runtime(self):
        self.assertEqual(
            Path(watchdog.HEARTBEAT_FILE).parent,
            Path(settings.RUNTIME_DIR),
        )
        self.assertNotEqual(
            Path(watchdog.HEARTBEAT_FILE).parent,
            Path(settings.BASE_DIR),
        )
