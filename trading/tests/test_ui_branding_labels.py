"""UI-B12: strategy branding must follow the selected engine, not hardcode V10.1.

The Settings footer printed ``v10.1`` while the live book was on V8, and the
Simulator intro said "Replays Strategy V10.1" without saying it only supports
V10.1.  Both now derive from ``SystemSettings.strategy``.
"""

from __future__ import annotations

import re

from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class BrandingLabelTests(TestCase):
    def _set_strategy(self, strategy: str) -> None:
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": strategy}
        )

    def _get(self, name: str) -> str:
        return self.client.get(reverse(name)).content.decode("utf-8")

    def _footer(self, html: str) -> str:
        match = re.search(r'<div class="ovl-nav-foot">(.*?)</div>', html, re.S)
        self.assertIsNotNone(match, "settings footer not found")
        return " ".join(match.group(1).split())

    def _chip(self, html: str) -> str:
        match = re.search(r'<span class="chip">([^<]*)</span>', html)
        self.assertIsNotNone(match, "header chip not found")
        return match.group(1)

    # --- settings footer -------------------------------------------------

    def test_settings_footer_shows_v8_when_strategy_is_v8(self):
        self._set_strategy("v8")
        footer = self._footer(self._get("ui:settings"))
        self.assertTrue(footer.startswith("V8 · "), footer)
        self.assertNotIn("v10.1", footer.lower())

    def test_settings_footer_shows_v10_when_strategy_is_v10(self):
        self._set_strategy("v10")
        footer = self._footer(self._get("ui:settings"))
        self.assertTrue(footer.startswith("V10.1 · "), footer)

    # --- simulator intro -------------------------------------------------

    def test_simulator_is_labelled_a_v10_simulator(self):
        self._set_strategy("v8")
        html = self._get("ui:simulator")
        self.assertIn("V10.1 simulator", html)
        self.assertEqual(self._chip(html), "V10.1 simulator · replay")

    def test_simulator_says_v8_replay_is_not_available_when_live_is_v8(self):
        self._set_strategy("v8")
        html = self._get("ui:simulator")
        self.assertIn("V8 replay is not available here", html)

    def test_simulator_does_not_mention_v8_when_strategy_is_v10(self):
        self._set_strategy("v10")
        html = self._get("ui:simulator")
        self.assertNotIn("V8 replay is not available", html)
        self.assertIn("V10.1 simulator", html)
