"""#252: startup must log failed signal/check imports instead of swallowing them."""

from unittest.mock import patch

from django.apps import apps
from django.db.backends.signals import connection_created
from django.test import SimpleTestCase


class StartupImportFailureTests(SimpleTestCase):
    def test_failed_signal_and_checks_imports_are_logged(self):
        config = apps.get_app_config("trading")

        def _explode(module_name):
            raise ImportError(f"{module_name} exploded")

        with (
            patch("trading.apps.importlib.import_module", side_effect=_explode),
            patch.object(connection_created, "connect"),
        ):
            with self.assertLogs("trading.apps", level="ERROR") as captured:
                config.ready()

        output = "\n".join(captured.output)
        self.assertIn("trading.signals", output)
        self.assertIn("trading.checks", output)
        self.assertIn("exploded", output)
