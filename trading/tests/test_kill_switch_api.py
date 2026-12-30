"""#120: kill-switch API control actions must be explicit and URL-correct."""

from django.urls import reverse

from trading.services.risk_manager import get_risk_manager
from trading.tests.support import AuthenticatedTestCase as TestCase


class KillSwitchAPITests(TestCase):
    def setUp(self):
        self.risk = get_risk_manager()
        self.risk.reset_kill_switch(cleared_by="test_setup")

    def tearDown(self):
        self.risk.reset_kill_switch(cleared_by="test_teardown")

    def test_toggle_without_action_is_rejected(self):
        response = self.client.post(reverse("trading:api_toggle_kill_switch"))

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_unknown_action_cannot_clear_an_active_kill_switch(self):
        self.risk.trigger_kill_switch("test", anomaly_type="TEST")

        response = self.client.post(
            reverse("trading:api_toggle_kill_switch"),
            {"action": "typo"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_reset_url_without_action_never_engages(self):
        response = self.client.post(reverse("trading:api_reset_kill_switch"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertFalse(response.json()["kill_switch_active"])
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_reset_url_ignores_an_engage_action(self):
        self.risk.trigger_kill_switch("test", anomaly_type="TEST")

        response = self.client.post(
            reverse("trading:api_reset_kill_switch"),
            {"action": "engage"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["kill_switch_active"])
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_toggle_explicit_actions_still_work(self):
        engaged = self.client.post(
            reverse("trading:api_toggle_kill_switch"),
            {"action": "engage"},
        )
        self.assertEqual(engaged.status_code, 200)
        self.assertTrue(engaged.json()["kill_switch_active"])
        self.assertTrue(self.risk.is_kill_switch_active()[0])

        reset = self.client.post(
            reverse("trading:api_toggle_kill_switch"),
            {"action": "reset"},
        )
        self.assertEqual(reset.status_code, 200)
        self.assertFalse(reset.json()["kill_switch_active"])
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_trigger_publishes_external_alert(self):
        from unittest.mock import Mock, patch

        publisher = Mock()
        with patch(
            "trading.services.notification_service.get_notification_publisher",
            return_value=publisher,
        ):
            self.risk.trigger_kill_switch("drawdown breach", anomaly_type="DRAWDOWN")

        publisher.publish_alert.assert_called_once()
        kwargs = publisher.publish_alert.call_args.kwargs
        self.assertEqual(kwargs["alert_type"], "DANGER")
        self.assertIn("kill switch", kwargs["title"].lower())
        self.assertIn("drawdown breach", kwargs["message"])
