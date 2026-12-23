"""UI-C4: the Evaluation interval copy must match the control it sits next to.

The v12 Settings page used to say "Below one minute switches the engine into
rapid-fire mode automatically" next to a ``min="1" step="1"`` number input, so
the browser rejected every value the copy promised.  Sub-minute cadence has its
own control on the same page (the Rapid fire switch + seconds field), so the
copy now states the 1-1440 range and points at that row.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


def _settings_html() -> str:
    path = (
        Path(django_settings.BASE_DIR)
        / "trading"
        / "templates"
        / "ui"
        / "settings.html"
    )
    return path.read_text(encoding="utf-8")


class EvaluationIntervalCopyTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v10", "auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode("utf-8")
        self.trading = self.body.split('id="sec-trading"', 1)[1].split(
            "</section>", 1
        )[0]

    def test_the_copy_no_longer_promises_a_sub_minute_auto_switch(self):
        self.assertNotIn("Below one minute", self.trading)
        self.assertNotIn("rapid-fire mode automatically", self.trading)

    def test_the_copy_states_the_range_the_input_accepts(self):
        self.assertIn("Minutes between cycles (1–1440)", self.trading)
        self.assertIn("Rapid fire below", self.trading)

    def test_the_interval_input_matches_the_copy(self):
        self.assertIn(
            'type="number" min="1" max="1440" step="1"\n'
            '                   name="execution_interval_minutes"',
            self.trading,
        )

    def test_the_sub_minute_control_is_the_rapid_fire_row(self):
        self.assertIn('data-switch="rapid_fire_enabled"', self.trading)
        self.assertIn('name="rapid_fire_interval_seconds"', self.trading)
        self.assertIn('min="2" max="3600" step="1"', self.trading)

    def test_the_rapid_fire_row_drives_sub_minute_cadence_end_to_end(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v10",
                "execution_interval_minutes": "15",
                "rapid_fire_enabled": "on",
                "rapid_fire_interval_seconds": "30",
                "format": "json",
            },
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = SystemSettings.get_settings()
        self.assertTrue(settings_obj.rapid_fire_enabled)
        self.assertEqual(settings_obj.rapid_fire_interval_seconds, 30)
        self.assertEqual(settings_obj.execution_interval_minutes, 15)

    def test_the_template_source_carries_the_new_copy(self):
        html = _settings_html()
        self.assertIn("Minutes between cycles (1–1440)", html)
        self.assertNotIn("Below one minute", html)
