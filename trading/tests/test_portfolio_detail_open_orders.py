"""#241: portfolio detail must list every working order status."""

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.tests.support import AuthenticatedTestCase


class PortfolioDetailOpenOrderStatusTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.portfolio = Portfolio.objects.create(
            name="Open Orders UI",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")

    def _order(self, status, ticker="QQQ"):
        stock = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})[0]
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status=status,
            is_settled=False,
        )

    def test_partial_and_venue_specific_working_statuses_are_listed(self):
        for status in ("PARTIALLY_FILLED", "ACCEPTED", "NEW", "HELD"):
            self._order(status, ticker=status[:4])

        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertNotIn("No open or pending orders", content)
        for status in ("PARTIALLY_FILLED", "ACCEPTED", "NEW", "HELD"):
            with self.subTest(status=status):
                self.assertIn(self._order(status, ticker=status[:4]).stock.ticker, content)

    def test_empty_state_still_shows_when_no_working_orders_exist(self):
        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("No open or pending orders", response.content.decode("utf-8"))
