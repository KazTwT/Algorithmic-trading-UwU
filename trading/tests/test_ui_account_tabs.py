"""The account page's tabs must be deep-linkable and the desk must use that.

UI-A6: the desk's "All orders" card linked to ``/accounts/<id>/`` with no tab
selected, so it landed on Holdings.  The account view now reads ``?tab=`` and
the desk link carries ``?tab=orders``; the tab click keeps the URL in step.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class AccountTabDeepLinkTests(TestCase):
    def setUp(self):
        self.book = Portfolio.objects.create(
            name="Tab Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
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

    # ---- default ---------------------------------------------------------

    def test_default_page_opens_holdings(self):
        body = self._page()
        self.assertIn(" on", self._tab_button(body, "holdings"))
        self.assertIn(" on", self._panel(body, "holdings"))
        self.assertNotIn(" on", self._tab_button(body, "orders"))
        self.assertNotIn(" on", self._panel(body, "orders"))

    # ---- deep links ------------------------------------------------------

    def test_tab_query_opens_the_orders_panel(self):
        body = self._page("?tab=orders")
        self.assertIn(" on", self._tab_button(body, "orders"))
        self.assertIn(" on", self._panel(body, "orders"))
        self.assertNotIn(" on", self._tab_button(body, "holdings"))
        self.assertNotIn(" on", self._panel(body, "holdings"))

    def test_tab_query_opens_the_fills_panel(self):
        body = self._page("?tab=trades")
        self.assertIn(" on", self._tab_button(body, "trades"))
        self.assertIn(" on", self._panel(body, "trades"))
        self.assertNotIn(" on", self._panel(body, "holdings"))

    def test_unknown_tab_falls_back_to_holdings(self):
        body = self._page("?tab=nope")
        self.assertIn(" on", self._tab_button(body, "holdings"))
        self.assertIn(" on", self._panel(body, "holdings"))
        self.assertNotIn(" on", self._panel(body, "orders"))

    def test_active_tab_is_marked_aria_selected(self):
        body = self._page("?tab=orders")
        self.assertIn('aria-selected="true"', self._tab_button(body, "orders"))
        self.assertIn('aria-selected="false"', self._tab_button(body, "holdings"))

    # ---- the desk link ---------------------------------------------------

    def test_desk_all_orders_link_selects_the_orders_tab(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"target_portfolio": self.book}
        )
        body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn(
            'href="%s?tab=orders"' % self.url, body
        )

    # ---- the click keeps the URL in step ---------------------------------

    def test_tab_click_updates_the_query_string(self):
        js = (
            Path(__file__).resolve().parents[1] / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("url.searchParams.set('tab', name);", js)
        self.assertIn(
            "window.history.replaceState(null, '', url.pathname + url.search + url.hash);",
            js,
        )
