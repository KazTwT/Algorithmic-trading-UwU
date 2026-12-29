"""Settings: every control is Save-gated — nothing "Applies now".

Theme, developer mode and each developer tool are posted with the rest of the
Settings form.  Flipping a switch or changing the theme only marks the form
dirty; the server persists the UI preferences in the same successful save as
the trading fields, and Cancel simply discards the edits.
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


def _v12_css() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"
    return path.read_text(encoding="utf-8")


class SettingsPrefsSeparationTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v10", "auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode("utf-8")

    def test_no_setting_is_labelled_applies_now(self):
        self.assertNotIn("Applies now", self.body)
        self.assertNotIn("apply the moment you change them", self.body)
        self.assertNotIn("apply immediately", self.body)
        self.assertNotIn("Reading preferences apply immediately", self.body)
        self.assertIn("saved with the rest of Settings when you press <b>Save changes</b>", self.body)
        self.assertIn("All settings are saved together with Save changes", self.body)

    def test_reading_preferences_are_part_of_the_form(self):
        display = self.body.split('id="sec-display"', 1)[1].split("</section>", 1)[0]
        dev = self.body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertIn('name="ui_pref_theme"', display)
        self.assertIn('name="ui_pref_dev"', dev)
        self.assertIn('name="ui_pref_tool_simulator"', dev)
        self.assertIn('name="ui_pref_tool_eli5"', dev)
        self.assertIn('data-field="ui_pref_dev"', dev)

    def test_developer_tool_rows_reveal_as_draft_without_applying(self):
        """Turning the master switch on reveals the tool rows inside the form
        before Save, but only the draft wrapper attribute changes."""
        dev = self.body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertIn("data-dev-tools-list", dev)
        self.assertIn('data-dev-draft="off"', dev)
        css = _v12_css()
        self.assertNotIn('html:not([data-dev="on"]) [data-dev-tool-row]', css)
        self.assertIn('.ovl-rows[data-dev-draft="off"] [data-dev-tool-row]{display:none}', css)
        js = _v12_js()
        self.assertIn("data-dev-tools-list", js)
        self.assertIn("setAttribute('data-dev-draft'", js)

    def test_cancel_and_close_are_marked(self):
        self.assertIn('data-cancel-settings', self.body)
        # both the X in the header and the Cancel button in the footer
        self.assertEqual(self.body.count("data-cancel-settings"), 2)

    def test_the_js_does_not_apply_or_post_reading_preferences_immediately(self):
        js = _v12_js()
        block = js.split("/* ---- 4g. settings save", 1)[1].split(
            "/* ---- 4h. simulator", 1
        )[0]
        self.assertNotIn("revertPrefs", js)
        self.assertNotIn("window.__setTheme(sel.value)", js)
        self.assertNotIn("window.__setDev(on)", js)
        self.assertNotIn("window.__setDevTool(", block)
        self.assertNotIn("window.__setEli5(", block)
        self.assertIn("function applySavedPrefs()", block)
        self.assertIn("localStorage.setItem('instrument-theme', theme)", block)
        self.assertIn("localStorage.setItem('instrument-dev', devOn ? '1' : '0')", block)

    def test_first_paint_clears_eli5_when_localstorage_says_off(self):
        """A saved 'off' writes localStorage '0'; the server-rendered
        data-eli5="on" must not survive the next page load."""
        base = _base_html()
        self.assertIn("else if (ev === '0') tools.eli5 = false", base)
        self.assertIn("else r.removeAttribute('data-eli5')", base)
        js = _v12_js()
        self.assertIn("else if (ev === '0') tools.eli5 = false", js)
        self.assertIn("else root.removeAttribute('data-eli5')", js)


class SettingsPrefsSaveTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v8", "auto_trading_enabled": False}
        )

    def _save(self, extra=None):
        data = {
            "full_form": "1",
            "strategy": "v8",
            "format": "json",
        }
        if extra:
            data.update(extra)
        return self.client.post(reverse("trading:save_settings"), data)

    def test_theme_and_developer_prefs_save_with_the_form(self):
        response = self._save(
            {
                "ui_pref_theme": "light",
                "ui_pref_dev": "on",
                "ui_pref_tool_simulator": "on",
                "ui_pref_tool_eli5": "",
            }
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        prefs = self.client.session["ui_prefs"]
        self.assertEqual(prefs["theme"], "light")
        self.assertEqual(prefs["dev"], "on")
        self.assertEqual(prefs["dev_tools"], {"simulator": True, "eli5": False})

        html = self.client.get(reverse("ui:settings")).content.decode("utf-8")
        self.assertIn('data-theme="light"', html)
        self.assertIn('data-dev="on"', html)
        self.assertIn('data-dev-tools="simulator"', html)

    def test_an_invalid_theme_does_not_overwrite_the_stored_one(self):
        self._save({"ui_pref_theme": "light"})
        response = self._save({"ui_pref_theme": "neon", "ui_pref_dev": "off"})
        self.assertEqual(response.status_code, 200)
        prefs = self.client.session["ui_prefs"]
        self.assertEqual(prefs["theme"], "light")
        self.assertEqual(prefs["dev"], "off")

    def test_a_failed_save_does_not_apply_reading_preferences(self):
        from unittest.mock import patch

        before = dict(self.client.session.get("ui_prefs") or {})
        with patch.object(SystemSettings, "save", side_effect=RuntimeError("boom")):
            response = self._save(
                {
                    "ui_pref_theme": "light",
                    "ui_pref_dev": "on",
                    "ui_pref_tool_simulator": "on",
                }
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["success"])
        after = dict(self.client.session.get("ui_prefs") or {})
        self.assertEqual(after, before)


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
