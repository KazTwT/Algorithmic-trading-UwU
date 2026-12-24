"""UI-B17: accounts copy and status labels must match what the engine does.

* The switcher sheet claimed each book has "its own strategy, its own regime
  state" — strategy, risk limits, auto-trading and the kill switch are one
  global ``SystemSettings`` row and only the target book is engine-managed.
* The rail account button showed cash only (``Paper · $348.44 cash``) while the
  equity was six figures.
"""

from __future__ import annotations

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class AccountCopyTestCase(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.book = Portfolio.objects.create(
            name="Main Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("348.44"),
            total_value=Decimal("106000.00"),
            # Broker equity is the ground truth the desk recomputes from, so the
            # rail subtitle keeps the six-figure equity instead of cash + positions.
            snaptrade_account_id="acct-main",
            broker_total_equity=Decimal("106000.00"),
            is_active=True,
        )
        self.other = Portfolio.objects.create(
            name="Second Book",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        settings_obj.target_portfolio = self.book
        settings_obj.save(update_fields=["target_portfolio"])
        stock = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF"
        )
        Position.objects.create(
            portfolio=self.book,
            stock=stock,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("110.00"),
            current_value=Decimal("1100.00"),
            unrealized_pnl=Decimal("100.00"),
            unrealized_pnl_percent=Decimal("10.00"),
        )

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response

    def _modal(self):
        body = self._desk().content.decode("utf-8")
        return body.split('id="acct-modal"', 1)[1].split('id="new-acct-modal"', 1)[0]

    def test_switcher_sheet_copy_does_not_claim_per_account_strategy(self):
        modal = self._modal()
        self.assertNotIn("its own strategy", modal)
        self.assertIn("shared settings", modal)

    def test_switcher_row_subtitle_is_account_specific(self):
        modal = self._modal()
        row = modal.split('class="acct-n">Main Book<', 1)[1].split("</button>", 1)[0]
        self.assertIn("$348.44 cash", row)
        self.assertNotIn("V10.1", row)

    def test_rail_subtitle_shows_equity_not_cash(self):
        response = self._desk()
        subtitle = response.context["current_account"]["subtitle"]
        self.assertIn("$106,000.00 equity", subtitle)
        self.assertNotIn("cash", subtitle)

    def test_popover_head_marks_the_target_book(self):
        body = self._desk().content.decode("utf-8")
        head = body.split('id="acct-pop"', 1)[1].split('id="acct-switch"', 1)[0]
        self.assertIn("Target", head)
