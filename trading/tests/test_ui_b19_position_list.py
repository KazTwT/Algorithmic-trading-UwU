"""UI-B19: the Overview Position card must show the whole book, not just the lead.

The card rendered only ``top_position`` with a ``1 of N`` chip and no list of
the rest, so a 4-name V8 book hid three holdings behind the account page.
The card now lists the remaining holdings (ticker, value, P&L) under the lead
position and links to the account's holdings tab.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class PositionListTests(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.portfolio = Portfolio.objects.create(
            name="Four Name Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        settings_obj.target_portfolio = self.portfolio
        settings_obj.save(update_fields=["target_portfolio"])

    def _position(self, ticker, value, pnl):
        # The desk view re-marks every position from quantity x current_price,
        # so the stored value and P&L have to agree with those two fields.
        value = Decimal(value)
        pnl = Decimal(pnl)
        qty = Decimal("10")
        price = value / qty
        cost = (value - pnl) / qty
        stock = Stock.objects.create(ticker=ticker, name=f"{ticker} Corp")
        return Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=qty,
            average_cost=cost,
            current_price=price,
            current_value=value,
            unrealized_pnl=pnl,
            unrealized_pnl_percent=(pnl / (value - pnl) * 100) if value != pnl else Decimal("0"),
        )

    def _desk(self) -> str:
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _rest(self, html: str) -> str:
        match = re.search(r'<ul class="pos-rest"[^>]*>(.*?)</ul>', html, re.S)
        self.assertIsNotNone(match, "pos-rest list missing from the desk page")
        return " ".join(match.group(1).split())

    def test_multi_position_desk_lists_the_other_holdings(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("QQQ", "30000.00", "300.00")
        self._position("HYG", "15000.00", "-150.00")
        self._position("IWM", "5000.00", "50.00")
        rest = self._rest(self._desk())
        for ticker in ("QQQ", "HYG", "IWM"):
            self.assertIn(f'<span class="tk2">{ticker}</span>', rest)
        self.assertIn("$30,000.00", rest)
        self.assertIn("$15,000.00", rest)
        self.assertIn("$5,000.00", rest)
        self.assertIn("$300.00", rest)
        self.assertIn("-$150.00", rest)

    def test_lead_position_is_not_repeated_in_the_list(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("QQQ", "30000.00", "300.00")
        html = self._desk()
        rest = self._rest(html)
        self.assertNotIn("SPY", rest)
        self.assertIn('<div class="tk">SPY</div>', html)

    def test_view_all_link_points_at_the_holdings_tab(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("QQQ", "30000.00", "300.00")
        html = self._desk()
        url = reverse("ui:account", args=[self.portfolio.pk])
        self.assertIn(f'href="{url}?tab=holdings"', html)
        self.assertIn("View all 2 holdings", html)

    def test_chip_counts_the_holdings(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("QQQ", "30000.00", "300.00")
        self.assertIn("2 holdings", self._desk())

    def test_single_position_has_no_list_or_link(self):
        self._position("SPY", "50000.00", "500.00")
        html = self._desk()
        self.assertNotIn('class="pos-rest"', html)
        self.assertNotIn("View all", html)
        self.assertIn("1 holding<", html)

    def test_no_positions_has_no_list_or_link(self):
        html = self._desk()
        self.assertNotIn('class="pos-rest"', html)
        self.assertNotIn("View all", html)
        self.assertIn("0 holdings", html)

    def test_negative_pnl_is_not_marked_up(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("HYG", "15000.00", "-150.00")
        rest = self._rest(self._desk())
        self.assertIn('<span class="pnl">-$150.00', rest)
        self.assertNotIn('<span class="pnl up">-$150.00', rest)

    def test_positive_pnl_is_marked_up(self):
        self._position("SPY", "50000.00", "500.00")
        self._position("QQQ", "30000.00", "300.00")
        rest = self._rest(self._desk())
        self.assertIn('<span class="pnl up">$300.00', rest)
