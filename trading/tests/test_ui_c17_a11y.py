"""UI-C17: accessibility & keyboard polish.

The shell had no skip link, the account tabs were wired only visually (no
``aria-controls`` / ``aria-labelledby``, no arrow keys), the simulator chart
was ``aria-hidden`` with no text alternative, and the async status lines
(simulator status, settings search empty state, table filter empty state)
were silent to screen readers.  This pins the landmarks, the tab wiring, the
chart labels and the live regions.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from portfolio.models import EquitySnapshot, Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _read(*parts: str) -> str:
    return (Path(django_settings.BASE_DIR) / Path(*parts)).read_text(encoding="utf-8")


def _base() -> str:
    return _read("trading", "templates", "ui", "base.html")


def _js() -> str:
    return _read("trading", "static", "ui", "v12.js")


def _css() -> str:
    return _read("trading", "static", "ui", "v12.css")


class SkipLinkTests(TestCase):
    def test_base_ships_a_skip_link_to_main(self):
        base = _base()
        self.assertIn('<a class="skip-link" href="#main">Skip to content</a>', base)
        self.assertIn('<main class="grid" id="main" tabindex="-1">', base)

    def test_skip_link_is_off_screen_until_focused(self):
        css = _css()
        self.assertIn(".skip-link{", css)
        self.assertIn(".skip-link:focus{top:12px}", css)
        self.assertIn("top:-64px", css)

    def test_rail_is_a_labelled_landmark(self):
        self.assertIn('<aside class="rail" aria-label="Sidebar">', _base())

    def test_every_page_renders_the_skip_link_and_main_target(self):
        enable_dev_tool(self.client)
        book = Portfolio.objects.create(
            name="A11y Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        urls = [
            reverse("ui:desk"),
            reverse("ui:account", args=[book.id]),
            reverse("ui:signals"),
            reverse("ui:universe"),
            reverse("ui:how"),
            reverse("ui:simulator"),
            reverse("ui:settings"),
            reverse("ui:activity"),
        ]
        for url in urls:
            with self.subTest(url=url):
                body = self.client.get(url).content.decode("utf-8")
                self.assertIn('class="skip-link" href="#main"', body)
                self.assertIn('id="main" tabindex="-1"', body)


class AccountTabAriaTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.book = Portfolio.objects.create(
            name="Tab Aria Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        base = datetime(2026, 12, 1, 21, 0, tzinfo=dt_timezone.utc)
        for i in range(3):
            EquitySnapshot.objects.create(
                portfolio=self.book,
                timestamp=base + timedelta(days=i),
                total_equity=Decimal("100000.00") + i,
                cash_balance=Decimal("100000.00"),
                positions_value=Decimal("0.00"),
            )
        self.url = reverse("ui:account", args=[self.book.id])

    def _page(self, query=""):
        response = self.client.get(self.url + query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _tab_button(self, body, name):
        match = re.search(
            r'<button[^>]*data-tab="%s"[^>]*>' % name, body, re.DOTALL
        )
        self.assertIsNotNone(match, "tab button %r missing" % name)
        return match.group(0)

    def _panel(self, body, name):
        match = re.search(
            r'<div[^>]*id="tab-%s"[^>]*>' % name, body, re.DOTALL
        )
        self.assertIsNotNone(match, "tab panel %r missing" % name)
        return match.group(0)

    def test_each_tab_controls_its_panel(self):
        body = self._page()
        for name in ("holdings", "orders", "trades"):
            with self.subTest(tab=name):
                btn = self._tab_button(body, name)
                self.assertIn('id="tabbtn-%s"' % name, btn)
                self.assertIn('aria-controls="tab-%s"' % name, btn)

    def test_each_panel_is_labelled_by_its_tab(self):
        body = self._page()
        for name in ("holdings", "orders", "trades"):
            with self.subTest(tab=name):
                panel = self._panel(body, name)
                self.assertIn('aria-labelledby="tabbtn-%s"' % name, panel)

    def test_roving_tabindex_follows_the_selected_tab(self):
        body = self._page("?tab=orders")
        self.assertIn('tabindex="0"', self._tab_button(body, "orders"))
        self.assertIn('tabindex="-1"', self._tab_button(body, "holdings"))
        self.assertIn('tabindex="-1"', self._tab_button(body, "trades"))

    def test_arrow_keys_move_between_tabs(self):
        js = _js()
        block = js.split("/* ---- 4b. tabs", 1)[1].split("/* ---- 4c.", 1)[0]
        self.assertIn("ArrowRight", block)
        self.assertIn("ArrowLeft", block)
        self.assertIn("Home", block)
        self.assertIn("End", block)
        self.assertIn("next.focus();", block)
        self.assertIn("b.setAttribute('tabindex', on ? '0' : '-1');", block)


class SimulatorChartAltTests(TestCase):
    def setUp(self):
        self.html = _read("trading", "templates", "ui", "simulator.html")

    def test_chart_svg_is_an_image_with_a_label(self):
        self.assertIn('role="img" aria-label="Simulated equity curve"', self.html)
        self.assertNotIn('preserveAspectRatio="none" aria-hidden="true"', self.html)

    def test_render_updates_the_chart_label_with_the_run(self):
        js = _js()
        self.assertIn("'Simulated equity, ' + r.duration_days + ' sessions, final '", js)

    def test_sim_status_is_a_live_region(self):
        self.assertIn('id="sim-status" role="status"', self.html)

    def test_sim_summary_is_a_live_region(self):
        self.assertIn('id="sim-sub" role="status"', self.html)


class LiveRegionTests(TestCase):
    def test_settings_search_empty_state_is_a_status(self):
        html = _read("trading", "templates", "ui", "settings.html")
        self.assertIn('id="set-empty" role="status"', html)

    def test_filter_empty_state_is_announced(self):
        js = _js()
        self.assertIn("td.setAttribute('role', 'status');", js)
        self.assertIn("No rows match that filter.", js)

    def test_settings_saved_line_stays_live(self):
        html = _read("trading", "templates", "ui", "settings.html")
        self.assertIn('id="set-saved" aria-live="polite"', html)
