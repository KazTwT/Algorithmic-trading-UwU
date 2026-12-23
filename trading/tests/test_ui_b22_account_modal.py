"""UI-B22: the account switcher modal must fit the viewport.

``.modal .sheet`` had no ``max-height`` / ``overflow`` and ``.modal`` is a
``position:fixed`` grid with ``place-items:center``, so with 21 active books the
sheet was 1633px tall in a 900px viewport: the top and bottom were off-screen,
the page could not scroll, and only 11 of 21 rows were reachable by click or
keyboard.

The fix caps the sheet at ``calc(100vh - 40px)``, makes it a flex column so the
title and footer stay put, and lets ``.acct-list`` scroll inside it.  The footer
also wraps now — at 390px the three buttons used to run past the sheet edge.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _rule(css: str, selector: str) -> str:
    """Return the declaration block for ``selector`` (first match)."""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


class AccountModalRenderTests(AuthenticatedTestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.books = [
            Portfolio.objects.create(
                name=f"Book {i:02d}",
                initial_cash=Decimal("100000.00"),
                current_cash=Decimal("100000.00"),
                total_value=Decimal("100000.00"),
                is_active=True,
            )
            for i in range(1, 21)
        ]

    def test_modal_lists_every_book(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn('id="acct-modal"', html)
        self.assertEqual(html.count('class="acct-row'), 20)
        for book in self.books:
            self.assertIn(book.name, html)

    def test_modal_keeps_its_footer_controls(self):
        html = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        modal = html.split('id="acct-modal"', 1)[1].split('id="new-acct-modal"', 1)[0]
        self.assertIn("data-close", modal)
        self.assertIn("Manage accounts", modal)
        self.assertIn("New account", modal)


class AccountModalCssTests(AuthenticatedTestCase):
    def setUp(self):
        self.css = _asset("v12.css")

    def test_sheet_is_capped_to_the_viewport(self):
        block = _rule(self.css, ".modal .sheet")
        self.assertIn("max-height:calc(100vh - 40px)", block)
        self.assertIn("overflow-y:auto", block)
        self.assertIn("display:flex", block)
        self.assertIn("flex-direction:column", block)

    def test_account_list_scrolls_inside_the_sheet(self):
        block = _rule(self.css, ".modal .sheet > .acct-list")
        self.assertIn("overflow-y:auto", block)
        self.assertIn("min-height:0", block)

    def test_footer_wraps_and_is_separated_from_the_list(self):
        self.assertIn("flex-wrap:wrap", _rule(self.css, ".modal .m-foot"))
        block = _rule(self.css, ".modal .sheet > .acct-list + .m-foot")
        self.assertIn("border-top", block)
