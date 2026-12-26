"""#94: broker-synced non-V10 holdings and unpriceable rows must not block V10."""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import PriceData, Stock, SystemSettings
from trading.services.order_router import get_order_router
from trading.services.risk_manager import RiskViolationError


class NonV10HoldingRotationTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Non V10 Holding Rotation",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.qqq = self._stock("QQQ", "100.00", with_bar=True)
        self.bil = self._stock("BIL", "100.00", with_bar=True)
        self.aapl = self._stock("AAPL", None, with_bar=False)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            quantity=Decimal("10"),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("1000.00"),
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.aapl,
            quantity=Decimal("5"),
            average_cost=Decimal("200.0000"),
            current_price=Decimal("200.0000"),
            current_value=Decimal("1000.00"),
        )

    def _stock(self, ticker, close, with_bar):
        stock = Stock.objects.create(ticker=ticker, name=ticker)
        if with_bar:
            PriceData.objects.create(
                stock=stock,
                date="2026-11-30",
                open_price=Decimal(close),
                high=Decimal(close),
                low=Decimal(close),
                close=Decimal(close),
                volume=1000,
            )
        return stock

    def test_stray_holding_sells_at_its_broker_mark(self):
        result = get_order_router(self.portfolio).rebalance(
            {self.qqq: 0, self.aapl: 0, self.bil: 5},
            portfolio=self.portfolio,
            strategy_context="v10",
        )

        sold = {t.stock.ticker: t for t in result["sells"]}
        self.assertIn("QQQ", sold)
        self.assertIn("AAPL", sold)
        self.assertEqual(sold["AAPL"].price, Decimal("200.0000"))
        aapl = Position.objects.get(portfolio=self.portfolio, stock=self.aapl)
        self.assertEqual(aapl.quantity, Decimal("0"))

    def test_stray_holding_with_no_mark_is_skipped(self):
        Position.objects.filter(
            portfolio=self.portfolio, stock=self.aapl
        ).update(current_price=None, current_value=Decimal("0.00"))

        result = get_order_router(self.portfolio).rebalance(
            {self.qqq: 0, self.aapl: 0, self.bil: 5},
            portfolio=self.portfolio,
            strategy_context="v10",
        )

        sold = [t.stock.ticker for t in result["sells"]]
        self.assertIn("QQQ", sold)
        self.assertNotIn("AAPL", sold)
        self.assertTrue(
            Position.objects.filter(
                portfolio=self.portfolio, stock=self.aapl
            ).exists()
        )

    def test_target_with_no_price_is_skipped_and_the_rebalance_continues(self):
        # V10's fixed asset basket is gone, so there is no "must block" list
        # any more: a target with no usable price is skipped and the rest of
        # the rebalance still runs.
        PriceData.objects.filter(stock=self.qqq).delete()
        Position.objects.filter(
            portfolio=self.portfolio, stock=self.qqq
        ).update(current_price=None, current_value=Decimal("0.00"))

        result = get_order_router(self.portfolio).rebalance(
            {self.qqq: 0, self.bil: 5},
            portfolio=self.portfolio,
            strategy_context="v8",
        )

        self.assertEqual([t.stock.ticker for t in result["sells"]], [])
        self.assertEqual([t.stock.ticker for t in result["buys"]], ["BIL"])
        self.assertTrue(
            Position.objects.filter(
                portfolio=self.portfolio, stock=self.qqq
            ).exists()
        )

    def test_short_stray_holding_is_covered_at_its_broker_mark(self):
        Position.objects.filter(
            portfolio=self.portfolio, stock=self.aapl
        ).update(quantity=Decimal("-5"))

        result = get_order_router(self.portfolio).rebalance(
            {self.qqq: 10, self.aapl: 0},
            portfolio=self.portfolio,
            strategy_context="v10",
        )

        bought = {t.stock.ticker: t for t in result["buys"]}
        self.assertIn("AAPL", bought)
        self.assertEqual(bought["AAPL"].price, Decimal("200.0000"))
        aapl = Position.objects.get(portfolio=self.portfolio, stock=self.aapl)
        self.assertEqual(aapl.quantity, Decimal("0"))
