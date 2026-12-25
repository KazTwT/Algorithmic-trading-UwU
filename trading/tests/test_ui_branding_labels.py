"""UI-B12: strategy branding must follow the selected engine, not hardcode V10.1.

The Settings footer printed ``v10.1`` while the live book was on V8, and the
Simulator intro said "Replays Strategy V10.1" without saying it only supports
V10.1.  Both now derive from ``SystemSettings.strategy``.
"""

from __future__ import annotations

import re
from unittest import mock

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

    def _simulator(self, staged: bool) -> str:
        from datetime import date

        from trading.services import v8_simulator

        bounds = {"min": date(2017, 3, 13), "max": date(2026, 12, 18)}
        source = v8_simulator.SOURCE_CSV if staged else None
        with mock.patch.object(
            v8_simulator, "panel_source", return_value=source
        ), mock.patch.object(v8_simulator, "bounds", return_value=bounds):
            return self._get("ui:simulator")

    def test_simulator_chip_names_both_engines_when_the_panel_is_staged(self):
        self._set_strategy("v8")
        html = self._simulator(staged=True)
        self.assertEqual(self._chip(html), "V10.1 + V8 simulator · replay")
        self.assertIn("V8 — cross-sectional momentum (live book)", html)

    def test_simulator_chip_is_v10_only_without_the_panel(self):
        self._set_strategy("v8")
        html = self._simulator(staged=False)
        self.assertEqual(self._chip(html), "V10.1 simulator · replay")
        self.assertIn("V8 replay needs the research panel", html)
        self.assertNotIn('value="v8"', html)

    def test_simulator_offers_the_v8_option_only_when_the_panel_is_staged(self):
        self._set_strategy("v10")
        self.assertIn('value="v8"', self._simulator(staged=True))
        self.assertNotIn('value="v8"', self._simulator(staged=False))

    # --- V10-only controls on the V8 book --------------------------------

    def test_settings_flags_overnight_and_short_controls_as_v10_only_on_v8(self):
        self._set_strategy("v8")
        html = self._get("ui:settings")
        self.assertIn("V8 has no overnight book", html)
        self.assertIn("V8 is long-only", html)

    def test_settings_do_not_flag_v10_only_controls_on_v10(self):
        self._set_strategy("v10")
        html = self._get("ui:settings")
        self.assertNotIn("V8 has no overnight book", html)
        self.assertNotIn("V8 is long-only", html)
