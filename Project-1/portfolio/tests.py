from django.test import TestCase
from decimal import Decimal
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade, PerformanceMetric
from trading.models import Stock, PriceData, TradingSignal


class PortfolioModelTestCase(TestCase):
    def setUp(self):
        self.stock = Stock.objects.create(
            ticker="MSFT",
            name="Microsoft Corporation",
        )
        PriceData.objects.create(
            stock=self.stock,
            date=timezone.now().date(),
            open_price=Decimal("450.00"),
            high=Decimal("450.00"),
            low=Decimal("450.00"),
            close=Decimal("450.00"),
            volume=1000000,
        )
        self.portfolio = Portfolio.objects.create(
            name="Alpha Fund",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_portfolio_initial_state(self):
        self.assertEqual(self.portfolio.current_cash, Decimal("100000.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("100000.00"))
        self.assertEqual(self.portfolio.get_current_positions().count(), 0)

    def test_position_add_and_remove_shares(self):
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=0,
            average_cost=Decimal("0.00"),
        )
        # Buy 10 shares at $400
        pos.add_shares(10, Decimal("400.00"))
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.average_cost, Decimal("400.00"))

        # Buy 10 more shares at $500 (average cost should be $450)
        pos.add_shares(10, Decimal("500.00"))
        self.assertEqual(pos.quantity, 20)
        self.assertEqual(pos.average_cost, Decimal("450.00"))

        # Update value at current price $450
        pos.update_current_value(Decimal("450.00"))
        self.assertEqual(pos.current_value, Decimal("9000.00"))
        self.assertEqual(pos.unrealized_pnl, Decimal("0.00"))

        # Sell 10 shares at $480
        pos.remove_shares(10, Decimal("480.00"))
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.average_cost, Decimal("450.00"))

        # Liquidate remaining 10 shares
        pos.remove_shares(10, Decimal("480.00"))
        self.assertEqual(pos.quantity, 0)
        self.assertEqual(pos.current_value, Decimal("0.00"))

    def test_trade_update_position_buy_and_sell(self):
        # Execute BUY trade: 10 shares at $400 ($4,000 total)
        buy_trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("400.00"),
            filled_quantity=10,
            filled_price=Decimal("400.00"),
            status="FILLED",
            filled_at=timezone.now(),
        )
        buy_trade.update_position()

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("96000.00"))
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.current_value, Decimal("4000.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("100000.00"))

        # Execute SELL trade: 5 shares at $450 ($2,250 proceeds)
        sell_trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            quantity=5,
            price=Decimal("450.00"),
            filled_quantity=5,
            filled_price=Decimal("450.00"),
            status="FILLED",
            filled_at=timezone.now(),
        )
        sell_trade.update_position()

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("98250.00"))
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 5)

    def test_signals_cleared_on_portfolio_hard_delete(self):
        # Create unexecuted signal
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=10,
            target_value=Decimal("1000.00"),
            is_executed=False,
        )
        self.assertTrue(TradingSignal.objects.filter(id=sig.id, is_executed=False).exists())
        # Delete portfolio
        self.portfolio.delete()
        # Verify signal was deleted
        self.assertFalse(TradingSignal.objects.filter(id=sig.id).exists())

    def test_signals_cleared_on_portfolio_deactivation(self):
        # Create unexecuted signal
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="SELL",
            target_quantity=5,
            target_value=Decimal("500.00"),
            is_executed=False,
        )
        self.assertTrue(TradingSignal.objects.filter(id=sig.id, is_executed=False).exists())
        # Soft delete / deactivate portfolio
        self.portfolio.is_active = False
        self.portfolio.save()
        # Verify signal was deleted
        self.assertFalse(TradingSignal.objects.filter(id=sig.id).exists())

