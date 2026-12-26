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
from trading.tests.support import enable_dev_tool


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

    def test_settings_footer_never_shows_the_retired_engine(self):
        # V10.1 was retired on 2026-12-25: a row still holding "v10" is coerced
        # to V8 on save, so the footer can only ever name V8.
        self._set_strategy("v10")
        footer = self._footer(self._get("ui:settings"))
        self.assertTrue(footer.startswith("V8 · "), footer)
        self.assertNotIn("v10.1", footer.lower())

    # --- simulator intro -------------------------------------------------

    def _simulator(self, staged: bool) -> str:
        from datetime import date

        from trading.services import v8_simulator

        enable_dev_tool(self.client)
        bounds = {"min": date(2017, 3, 13), "max": date(2026, 12, 18)}
        source = v8_simulator.SOURCE_CSV if staged else None
        with mock.patch.object(
            v8_simulator, "panel_source", return_value=source
        ), mock.patch.object(v8_simulator, "bounds", return_value=bounds):
            return self._get("ui:simulator")

    def test_simulator_chip_names_v8_when_the_panel_is_staged(self):
        self._set_strategy("v8")
        html = self._simulator(staged=True)
        self.assertEqual(self._chip(html), "V8 simulator · replay")
        self.assertIn("V8 — cross-sectional momentum (live book)", html)

    def test_simulator_chip_says_panel_unavailable_without_the_panel(self):
        self._set_strategy("v8")
        html = self._simulator(staged=False)
        self.assertEqual(
            self._chip(html), "V8 (panel unavailable) simulator · replay"
        )
        self.assertIn("V8 — panel unavailable", html)
        self.assertNotIn('value="v8" data-action', html)

    def test_simulator_offers_v8_only_when_the_panel_is_staged(self):
        self._set_strategy("v8")
        self.assertIn('value="v8" data-action', self._simulator(staged=True))
        self.assertNotIn('value="v8" data-action', self._simulator(staged=False))

    # --- V10-only controls on the V8 book --------------------------------

    def test_settings_flags_overnight_and_short_controls_as_inert(self):
        self._set_strategy("v8")
        html = self._get("ui:settings")
        # V10.1 was retired on 2026-12-25: the overnight controls are gone and
        # the short-selling switch is flagged inert on the long-only V8 book.
        self.assertIn("V8 is long-only", html)
        self.assertNotIn("overnight_execution_mode", html)
        self.assertNotIn("overnight_max_positions", html)

    def test_settings_never_offer_the_retired_engine(self):
        # V10.1 was retired on 2026-12-25: the strategy select has one option.
        self._set_strategy("v10")
        html = self._get("ui:settings")
        self.assertNotIn('value="v10"', html)
        self.assertNotIn("V10.1 — leveraged rotation", html)
