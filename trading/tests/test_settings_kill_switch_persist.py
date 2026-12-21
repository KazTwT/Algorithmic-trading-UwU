"""UI-A2: the Settings form's Kill switch toggle must survive the save.

``save_settings`` calls the risk manager (which writes the kill-switch fields
through its own ``SystemSettings`` instance) and then saves the view's own
instance.  If that instance is stale the save writes the old value back and the
toggle silently reverts.
"""

from django.core.cache import cache
from django.urls import reverse

from trading.models import SystemSettings
from trading.services.risk_manager import get_risk_manager
from trading.tests.support import AuthenticatedTestCase as TestCase


class SettingsKillSwitchPersistTests(TestCase):
    def setUp(self):
        cache.clear()
        self.risk = get_risk_manager()
        self.risk.reset_kill_switch(cleared_by="test_setup")
        cache.clear()

    def tearDown(self):
        self.risk.reset_kill_switch(cleared_by="test_teardown")
        cache.clear()

    def _post(self, **data):
        data.setdefault("format", "json")
        return self.client.post(reverse("trading:save_settings"), data)

    def test_engaging_from_the_settings_form_persists(self):
        response = self._post(kill_switch_active="on")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=SystemSettings.get_settings().pk)
        self.assertTrue(row.kill_switch_active)
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_clearing_from_the_settings_form_persists(self):
        self.risk.trigger_kill_switch("test", anomaly_type="TEST")
        cache.clear()

        response = self._post(kill_switch_active="off")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=SystemSettings.get_settings().pk)
        self.assertFalse(row.kill_switch_active)
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_toggle_does_not_clobber_a_field_saved_in_the_same_post(self):
        response = self._post(kill_switch_active="on", max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=SystemSettings.get_settings().pk)
        self.assertTrue(row.kill_switch_active)
        self.assertEqual(row.max_signals, 17)
