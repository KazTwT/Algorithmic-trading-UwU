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

    def test_recovery_snapshot_lives_on_the_persistent_data_dir(self):
        self.assertEqual(
            Path(portfolio_restorer.SNAPSHOT_PATH).parent,
            Path(settings.DATA_DIR),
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


class DeployScriptDatabaseFailFastTests(SimpleTestCase):
    def test_deploy_script_never_silently_falls_back_to_sqlite(self):
        script = (
            Path(settings.BASE_DIR) / "render_start.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("set -e", script)
        self.assertNotIn("export USE_SQLITE=1", script)
        self.assertNotIn("Falling back to SQLite", script)
        self.assertIn("python manage.py migrate --noinput", script)


class SingleInstanceLockPersistenceTests(SimpleTestCase):
    def test_release_keeps_the_lock_file(self):
        import tempfile
        from pathlib import Path

        from trading.management.commands.run_autotrader import (
            SingleInstanceLock,
        )

        path = (
            Path(
                self.enterContext(
                    tempfile.TemporaryDirectory(prefix="daemon-lock-")
                )
            )
            / "autotrader.lock"
        )
        lock = SingleInstanceLock(str(path))
        self.assertTrue(lock.acquire())
        lock.release()

        # The inode must stay stable across restarts; deleting it lets a
        # second and third daemon lock different files.
        self.assertTrue(path.exists())
        again = SingleInstanceLock(str(path))
        self.assertTrue(again.acquire())
        again.release()

    def test_missing_lock_directory_is_created(self):
        """A fresh container has no /tmp/quanttrader-locks yet."""
        import tempfile
        from pathlib import Path

        from trading.management.commands.run_autotrader import (
            SingleInstanceLock,
        )

        root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="daemon-lock-"))
        )
        nested = root / "does" / "not" / "exist" / "autotrader.lock"
        lock = SingleInstanceLock(str(nested))
        self.assertTrue(lock.acquire())
        try:
            self.assertTrue(nested.exists())
        finally:
            lock.release()
