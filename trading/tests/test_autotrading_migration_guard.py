"""#208: a data migration must never arm live auto-trading from a log."""

import importlib
from datetime import timedelta

from django.apps import apps as django_apps
from django.test import TestCase
from django.utils import timezone

from trading.models import AutomationLog, SystemSettings

_OLD_PERMANENT_PAUSE_LOG = (
    "[MANUAL OVERRIDE] Manual emergency liquidation completed. "
    "Automated V10.1 re-entry paused; re-enable auto-trading to resume."
)
_NEW_COOLDOWN_LOG = (
    "[MANUAL OVERRIDE] Manual emergency liquidation completed. "
    "Automated V10.1 re-entry paused briefly; the next cycle resumes "
    "after the cooldown."
)


class _CurrentModels:
    """Migration ``apps`` shim backed by the real models registry."""

    def get_model(self, app_label, model_name):
        return django_apps.get_model(app_label, model_name)


def _run_restore_automation():
    module = importlib.import_module(
        "trading.migrations.0020_restore_auto_trading_after_override"
    )
    module.restore_automation(_CurrentModels(), None)


class AutoTradingMigrationGuardTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = False
        self.settings.rapid_fire_enabled = False
        self.settings.manual_liquidation_at = None
        self.settings.save()

    def _override_log(self, details, hours_ago=2):
        log = AutomationLog.objects.create(
            action="ORDER_EXEC", status="WARNING", details=details
        )
        AutomationLog.objects.filter(pk=log.pk).update(
            timestamp=timezone.now() - timedelta(hours=hours_ago)
        )

    def _settings(self):
        return SystemSettings.objects.get(pk=self.settings.pk)

    def test_old_permanent_pause_log_does_not_reenable_trading(self):
        # The historical row may have been switched off deliberately before
        # the liquidation; the log cannot prove otherwise.
        self._override_log(_OLD_PERMANENT_PAUSE_LOG)

        _run_restore_automation()

        settings = self._settings()
        self.assertFalse(settings.auto_trading_enabled)
        self.assertIsNone(settings.manual_liquidation_at)

    def test_new_cooldown_log_does_not_reenable_trading(self):
        self._override_log(_NEW_COOLDOWN_LOG)

        _run_restore_automation()

        settings = self._settings()
        self.assertFalse(settings.auto_trading_enabled)
        self.assertIsNone(settings.manual_liquidation_at)

    def test_operator_off_switch_without_any_override_is_untouched(self):
        _run_restore_automation()

        self.assertFalse(self._settings().auto_trading_enabled)

    def test_migration_never_disables_an_enabled_desk(self):
        self.settings.auto_trading_enabled = True
        self.settings.save(update_fields=["auto_trading_enabled"])
        self._override_log(_OLD_PERMANENT_PAUSE_LOG)

        _run_restore_automation()

        self.assertTrue(self._settings().auto_trading_enabled)

    def test_missing_settings_row_is_a_noop(self):
        SystemSettings.objects.all().delete()
        self._override_log(_OLD_PERMANENT_PAUSE_LOG)

        _run_restore_automation()

        self.assertFalse(SystemSettings.objects.exists())
