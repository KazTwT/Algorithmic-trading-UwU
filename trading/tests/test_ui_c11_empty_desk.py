"""UI-C11: an empty desk must onboard, and the paper-book form must take options.

With zero accounts the Overview used to render the full trading dashboard —
"Equity · Core $0.00", "0 orders", a regime panel for a book that does not
exist — and the New account sheet only offered a bare "New paper book" button
even though ``create_account`` already accepts name / initial_cash /
description.  These tests pin the onboarding panel, the optional fields and the
POST path that reads them.
"""

from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase

WINTER_UTC = datetime(2026, 12, 20, 19, 33, 22, tzinfo=dt_timezone.utc)


def _make_portfolio():
    return Portfolio.objects.create(
        name="Desk Book",
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


class EmptyDeskTests(AuthenticatedTestCase):
    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_empty_desk_offers_the_onboarding_panel(self):
        html = self._desk()
        self.assertIn('<p class="e-t">No accounts yet</p>', html)
        self.assertIn('data-open="new-acct-modal"', html)
        self.assertIn(f'href="{reverse("ui:how")}"', html)

    def test_empty_desk_does_not_render_the_dashboard(self):
        html = self._desk()
        self.assertNotIn("Equity · Core", html)
        self.assertNotIn("Open orders", html)
        self.assertNotIn("Annualised", html)
        self.assertNotIn("Max drawdown", html)
        self.assertNotIn("Gross exposure", html)

    def test_empty_desk_chrome_does_not_claim_a_running_book(self):
        html = self._desk()
        self.assertIn("No evaluation scheduled", html)
        self.assertNotIn("Next evaluation", html)
        self.assertNotIn("Paper · ", html)

    def test_empty_desk_keeps_the_shell(self):
        html = self._desk()
        self.assertIn('rel="icon"', html)
        self.assertIn("instrument-theme", html)
        self.assertIn('<aside class="rail" aria-label="Sidebar">', html)
        self.assertIn('<footer class="statusbar">', html)

    def test_desk_with_a_book_keeps_the_dashboard(self):
        _make_portfolio()
        html = self._desk()
        self.assertIn("Equity · Desk Book", html)
        self.assertIn("Open orders", html)
        self.assertNotIn('<p class="e-t">No accounts yet</p>', html)


class NewPaperBookFormTests(AuthenticatedTestCase):
    def _paper_form(self, url=None):
        html = self.client.get(url or reverse("ui:desk")).content.decode("utf-8")
        self.assertIn('id="paper-form"', html)
        return html.split('id="paper-form"', 1)[1].split("</form>", 1)[0]

    def test_modal_offers_optional_name_cash_and_description(self):
        form = self._paper_form()
        self.assertIn('name="kind" value="paper"', form)
        self.assertIn('name="name"', form)
        self.assertIn('name="initial_cash"', form)
        self.assertIn('name="description"', form)
        self.assertIn("optional", form)

    def test_account_page_ships_the_same_form(self):
        book = _make_portfolio()
        form = self._paper_form(reverse("ui:account", args=[book.id]))
        self.assertIn('name="initial_cash"', form)

    def test_create_account_reads_the_optional_fields(self):
        response = self.client.post(
            reverse("ui:create_account"),
            {
                "kind": "paper",
                "name": "Momentum Lab",
                "initial_cash": "25000",
                "description": "V8 paper book",
            },
        )
        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get(name="Momentum Lab")
        self.assertEqual(book.initial_cash, Decimal("25000"))
        self.assertEqual(book.current_cash, Decimal("25000"))
        self.assertEqual(book.total_value, Decimal("25000"))
        self.assertEqual(book.description, "V8 paper book")

    def test_blank_fields_fall_back_to_defaults(self):
        with patch("trading.ui_views.timezone.now", return_value=WINTER_UTC):
            response = self.client.post(
                reverse("ui:create_account"),
                {"kind": "paper", "name": "", "initial_cash": "", "description": ""},
            )
        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get()
        self.assertEqual(book.name, "Paper Dec 20 14:33")
        self.assertEqual(book.initial_cash, Decimal("100000"))
        self.assertEqual(book.description, "")

    def test_non_positive_cash_falls_back_to_the_default(self):
        self.client.post(
            reverse("ui:create_account"),
            {"kind": "paper", "name": "Zero Book", "initial_cash": "0"},
        )
        book = Portfolio.objects.get(name="Zero Book")
        self.assertEqual(book.initial_cash, Decimal("100000"))
