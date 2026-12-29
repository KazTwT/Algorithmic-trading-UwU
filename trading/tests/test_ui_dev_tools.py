"""Developer mode is a master switch; each developer tool has its own toggle.

Turning developer mode on must not turn every tool on: the effective state is
"master on AND the tool's own switch on", persisted in the session pref
``dev_tools``.  ELI5 is a developer tool now — it lives in the Developer
section, only applies while developer mode is on, and its switch is hidden
with the rest of the tool rows when the master switch is off.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.dev_tools import DEV_TOOL_KEYS, dev_tool_prefs
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase, enable_dev_tool


def _v12_css() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"
    return path.read_text(encoding="utf-8")


def _base_html() -> str:
    path = (
        Path(django_settings.BASE_DIR) / "trading" / "templates" / "ui" / "base.html"
    )
    return path.read_text(encoding="utf-8")


class DevToolGateTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v8", "auto_trading_enabled": False}
        )

    def _prefs(self, **prefs):
        session = self.client.session
        session["ui_prefs"] = prefs
        session.save()

    def test_everything_is_off_by_default(self):
        self.assertEqual(self.client.get(reverse("ui:simulator")).status_code, 404)
        response = self.client.get(reverse("trading:api_random_simulation_date"))
        self.assertEqual(response.status_code, 403)

    def test_developer_mode_alone_does_not_turn_a_tool_on(self):
        self._prefs(dev="on")
        self.assertEqual(self.client.get(reverse("ui:simulator")).status_code, 404)
        response = self.client.get(reverse("trading:api_random_simulation_date"))
        self.assertEqual(response.status_code, 403)

    def test_the_tools_own_switch_turns_it_on(self):
        enable_dev_tool(self.client, "simulator")
        self.assertEqual(self.client.get(reverse("ui:simulator")).status_code, 200)

    def test_the_master_switch_still_gates_a_tool_that_is_on(self):
        self._prefs(dev="off", dev_tools={"simulator": True})
        self.assertEqual(self.client.get(reverse("ui:simulator")).status_code, 404)

    def test_the_simulator_api_is_gated_too(self):
        enable_dev_tool(self.client, "simulator")
        response = self.client.get(reverse("trading:api_random_simulation_date"))
        self.assertNotEqual(response.status_code, 403)

    def test_the_run_api_is_gated_too(self):
        response = self.client.post(reverse("trading:api_run_v8_simulation"), {})
        self.assertEqual(response.status_code, 403)
        self.assertIn("switched off", response.json()["error"])

    def test_the_simulator_export_is_gated_too(self):
        self.assertEqual(self.client.get(reverse("ui:simulator_export")).status_code, 404)


class DevToolPrefsTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v8", "auto_trading_enabled": False}
        )

    def _post(self, payload):
        return self.client.post(
            reverse("ui:prefs"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_each_tool_persists_its_own_switch(self):
        response = self._post({"dev_tools": {"simulator": True}})
        self.assertEqual(response.status_code, 200)
        prefs = self.client.session["ui_prefs"]
        self.assertEqual(prefs["dev_tools"], {"simulator": True})
        self.assertNotIn("eli5", prefs["dev_tools"])

    def test_unknown_tool_keys_are_ignored(self):
        response = self._post({"dev_tools": {"bogus": True, "simulator": True}})
        self.assertEqual(response.status_code, 200)
        prefs = self.client.session["ui_prefs"]
        self.assertEqual(prefs["dev_tools"], {"simulator": True})

    def test_a_non_object_dev_tools_value_is_rejected(self):
        response = self._post({"dev_tools": "yes"})
        self.assertEqual(response.status_code, 400)

    def test_the_legacy_eli5_key_is_still_honoured(self):
        self.assertTrue(dev_tool_prefs({"eli5": True})["eli5"])
        self.assertFalse(dev_tool_prefs({})["eli5"])

    def test_the_per_tool_map_wins_over_the_legacy_key(self):
        prefs = dev_tool_prefs({"eli5": True, "dev_tools": {"eli5": False}})
        self.assertFalse(prefs["eli5"])

    def test_every_registered_tool_defaults_to_off(self):
        self.assertEqual(set(dev_tool_prefs({})), set(DEV_TOOL_KEYS))
        self.assertFalse(any(dev_tool_prefs({}).values()))


class DevToolSettingsPageTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v8", "auto_trading_enabled": False}
        )

    def _settings(self) -> str:
        return self.client.get(reverse("ui:settings")).content.decode("utf-8")

    def test_eli5_lives_in_the_developer_section_only(self):
        body = self._settings()
        display = body.split('id="sec-display"', 1)[1].split("</section>", 1)[0]
        dev = body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn("Explain like I", display)
        self.assertIn("Explain like I", dev)
        self.assertIn("Beta", dev)

    def test_each_tool_has_its_own_switch(self):
        body = self._settings()
        dev = body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        for key in DEV_TOOL_KEYS:
            self.assertIn(f'data-switch="dev_tool:{key}"', dev)
        self.assertIn('data-switch="developer_mode"', dev)

    def test_the_tool_rows_follow_the_draft_master_switch_in_settings(self):
        css = _v12_css()
        self.assertIn('.ovl-rows[data-dev-draft="off"] [data-dev-tool-row]{display:none}', css)
        self.assertNotIn('html:not([data-dev="on"]) [data-dev-tool-row]', css)
        self.assertIn(
            'html:not([data-dev-tools~="simulator"]) [data-dev-tool="simulator"]{display:none}',
            css,
        )
        body = self._settings()
        dev = body.split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertIn('data-dev-tools-list', dev)
        self.assertIn('data-dev-draft="off"', dev)
        session = self.client.session
        session["ui_prefs"] = {"dev": "on"}
        session.save()
        dev = self._settings().split('id="sec-dev"', 1)[1].split("</section>", 1)[0]
        self.assertIn('data-dev-draft="on"', dev)

    def test_the_root_attributes_carry_the_master_and_tool_state(self):
        enable_dev_tool(self.client, "simulator")
        body = self._settings()
        self.assertIn('data-dev="on"', body)
        self.assertIn('data-dev-tools="simulator"', body)

    def test_eli5_only_applies_while_developer_mode_is_on(self):
        css = _v12_css()
        self.assertIn('html[data-dev="on"][data-eli5="on"] .e5-simp{display:inline}', css)
        self.assertNotIn('html[data-eli5="on"] .e5-simp', css)

    def test_the_sidebar_simulator_link_is_tagged_with_its_tool(self):
        self.assertIn('data-dev-tool="simulator"', _base_html())
