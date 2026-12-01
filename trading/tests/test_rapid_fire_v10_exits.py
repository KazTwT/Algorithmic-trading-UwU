"""V10.1 must not be liquidated by the retired V5 rapid-fire exit rules."""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings, TradingSignal
from trading.services.autotrader import AutoTraderService
from trading.services.risk_manager import get_risk_manager


class RapidFireV10ExitGuardTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.strategy = "v10"
        self.settings.auto_trading_enabled = True
        self.settings.rapid_fire_enabled = True
        self.settings.profit_target_pct = Decimal("5.00")
        self.settings.trailing_stop_pct = Decimal("10.00")
        self.settings.stop_loss_pct = Decimal("5.00")
        self.settings.save()

        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_setup")
        risk_mgr.reset_circuit_breaker()

        self.portfolio = Portfolio.objects.create(
            name="V10 Rapid Fire Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("8000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="TQQQ", name="ProShares UltraPro QQQ")
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("2000.00"),
            unrealized_pnl=Decimal("1000.00"),
            unrealized_pnl_percent=Decimal("100.0000"),
        )

    def test_rapid_fire_does_not_run_v5_atr_take_profit_on_v10_holdings(self):
        service = AutoTraderService(portfolio=self.portfolio)

        result = service.evaluate_rapid_fire_ticks(
            {"TQQQ": Decimal("150.00")},
        )

        # A 25% drawdown from the peak would trigger the legacy ATR trailing
        # stop.  V10.1 only exits on the next session's target, so no sell
        # signal/trade may be created intraday.
        self.assertEqual(result["executed_exits"], [])
        self.assertFalse(
            TradingSignal.objects.filter(
                stock=self.stock, signal_type="SELL"
            ).exists()
        )
        self.position.refresh_from_db()
        self.assertEqual(self.position.quantity, 10)
