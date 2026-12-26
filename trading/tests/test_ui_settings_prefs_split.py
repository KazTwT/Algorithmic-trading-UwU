"""UI-B14: Settings must not mix instant and Save-gated preferences silently.

Theme, ELI5 and Show developer tools write ``/ui/prefs/`` the moment they
change, while every trading field waits for ``Save changes``.  The page now
says so (an "Applies now" badge on each reading preference and a footer note),
Cancel/close puts the reading preferences back, and the whole trading form —
rapid fire included — is saved in one request instead of two.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


def _v12_js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _settings_html() -> str:
    path = (
        Path(django_settings.BASE_DIR)
        / "trading"
        / "templates"
        / "ui"
        / "settings.html"
    )
    return path.read_text(encoding="utf-8")


def _base_html() -> str:
    path = (
        Path(django_settings.BASE_DIR)
        / "trading"
        / "templates"
        / "ui"
        / "base.html"
    )
    return path.read_text(encoding="utf-8")


class SettingsPrefsSeparationTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v10", "auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode("utf-8")

    def test_reading_preferences_are_labelled_as_applying_immediately(self):
        display = self.body.split('id="sec-display"', 1)[1].split("</section>", 1)[0]
        dev = self.body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertIn("Applies now", display)
        self.assertIn("Applies now", dev)
        self.assertIn("apply the moment you change them", display)
        self.assertIn("Save changes</b> does not touch them", display)

    def test_the_footer_says_reading_preferences_apply_immediately(self):
        self.assertIn("Reading preferences apply immediately", self.body)
        self.assertIn("Cancel restores them", self.body)

    def test_cancel_and_close_are_marked_for_the_revert(self):
        self.assertIn('data-cancel-settings', self.body)
        # both the X in the header and the Cancel button in the footer
        self.assertEqual(self.body.count("data-cancel-settings"), 2)

    def test_the_js_reverts_reading_preferences_on_cancel(self):
        js = _v12_js()
        self.assertIn("function revertPrefs()", js)
        self.assertIn("data-cancel-settings", js)
        self.assertIn("window.__setTheme(prefStart.theme)", js)
        self.assertIn("window.__setEli5(prefStart.eli5)", js)
        self.assertIn("window.__setDev(prefStart.dev)", js)

    def test_the_pref_post_survives_the_navigation(self):
        self.assertIn("keepalive: true", _v12_js())

    def test_first_paint_clears_eli5_when_localstorage_says_off(self):
        """A revert writes localStorage '0'; the server-rendered data-eli5="on"
        must not survive the next page load, or the switch snaps back on."""
        base = _base_html()
        self.assertIn("else if (ev === '0') tools.eli5 = false", base)
        self.assertIn("else r.removeAttribute('data-eli5')", base)
        js = _v12_js()
        self.assertIn("else if (ev === '0') tools.eli5 = false", js)
        self.assertIn("else root.removeAttribute('data-eli5')", js)


class SettingsSingleRequestSaveTests(TestCase):
    def test_the_form_no_longer_splits_rapid_fire_into_a_second_request(self):
        self.assertNotIn('data-split="rapid"', _settings_html())
        js = _v12_js()
        block = js.split("/* ---- 4g. settings save", 1)[1].split(
            "/* ---- 4h. simulator", 1
        )[0]
        self.assertEqual(block.count("post(form.action"), 1)
        self.assertNotIn("rapid.toString()", js)

    def test_rapid_fire_switch_wins_over_the_interval_in_one_post(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v10",
                "execution_interval_minutes": "15",
                "rapid_fire_enabled": "on",
                "rapid_fire_interval_seconds": "5",
                "format": "json",
            },
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = SystemSettings.get_settings()
        self.assertTrue(settings_obj.rapid_fire_enabled)
        self.assertEqual(settings_obj.rapid_fire_interval_seconds, 5)
        self.assertEqual(settings_obj.execution_interval_minutes, 15)

    def test_rapid_fire_off_with_a_normal_interval_stays_off(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.rapid_fire_enabled = True
        settings_obj.save()

        self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v10",
                "execution_interval_minutes": "15",
                "rapid_fire_enabled": "",
                "rapid_fire_interval_seconds": "5",
                "format": "json",
            },
        )
        self.assertFalse(SystemSettings.get_settings().rapid_fire_enabled)

    def test_an_interval_below_one_minute_still_turns_rapid_fire_on(self):
        self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v10",
                "execution_interval_minutes": "0.5",
                "rapid_fire_enabled": "",
                "format": "json",
            },
        )
        settings_obj = SystemSettings.get_settings()
        self.assertTrue(settings_obj.rapid_fire_enabled)
        self.assertEqual(settings_obj.rapid_fire_interval_seconds, 30)

    def test_a_partial_post_can_still_turn_rapid_fire_off(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.rapid_fire_enabled = True
        settings_obj.save()

        self.client.post(
            reverse("trading:save_settings"),
            {"rapid_fire_enabled": "", "format": "json"},
        )
        self.assertFalse(SystemSettings.get_settings().rapid_fire_enabled)

    def test_the_whole_form_lands_in_one_commit(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v8",
                "auto_trading_enabled": "on",
                "execution_interval_minutes": "15",
                "rapid_fire_enabled": "on",
                "rapid_fire_interval_seconds": "5",
                "stop_loss_pct": "7.5",
                "max_capital_per_stock": "250000",
                "format": "json",
            },
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.strategy, "v8")
        self.assertTrue(settings_obj.auto_trading_enabled)
        self.assertTrue(settings_obj.rapid_fire_enabled)
        self.assertEqual(settings_obj.stop_loss_pct, 7.5)
        self.assertEqual(settings_obj.max_capital_per_stock, 250000)

    def test_a_failed_save_does_not_half_apply_the_form(self):
        from unittest.mock import patch

        before = SystemSettings.get_settings()
        before_strategy = before.strategy
        before_stop = before.stop_loss_pct

        with patch.object(
            SystemSettings, "save", side_effect=RuntimeError("boom")
        ):
            response = self.client.post(
                reverse("trading:save_settings"),
                {
                    "strategy": "v8",
                    "stop_loss_pct": "9.9",
                    "format": "json",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["success"])
        after = SystemSettings.get_settings()
        self.assertEqual(after.strategy, before_strategy)
        self.assertEqual(after.stop_loss_pct, before_stop)
