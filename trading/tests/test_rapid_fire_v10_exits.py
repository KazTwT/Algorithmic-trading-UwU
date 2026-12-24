"""V10.1 and V8 must not be liquidated by the retired V5 rapid-fire exit rules."""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings, TradingSignal
from trading.services.autotrader import AutoTraderService
from trading.services.risk_manager import get_risk_manager


class _RapidFireExitGuardMixin:
    """Shared fixture: a holding that the V5 rules would liquidate on a -25% tick.

    The portfolio is large enough that the V5 waterline floor ($100,500) does
    not fire, so the only rule that can sell is the per-position hard stop.
    """

    STRATEGY = "v10"
    TICKER = "TQQQ"

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.strategy = self.STRATEGY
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
            name=f"{self.STRATEGY} Rapid Fire Portfolio",
            initial_cash=Decimal("200000.00"),
            current_cash=Decimal("198000.00"),
            total_value=Decimal("200000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker=self.TICKER, name=self.TICKER)
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("200.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("2000.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.0000"),
        )

    def test_rapid_fire_does_not_run_v5_exits(self):
        service = AutoTraderService(portfolio=self.portfolio)

        result = service.evaluate_rapid_fire_ticks(
            {self.TICKER: Decimal("150.00")},
        )

        # A -25% tick breaches the legacy hard stop (and the ATR stop).  The
        # live engines only exit on their own signal, so no intraday sell
        # signal/trade may be created.
        self.assertEqual(result["executed_exits"], [])
        self.assertFalse(
            TradingSignal.objects.filter(
                stock=self.stock, signal_type="SELL"
            ).exists()
        )
        self.position.refresh_from_db()
        self.assertEqual(self.position.quantity, 10)


class RapidFireV10ExitGuardTests(_RapidFireExitGuardMixin, TestCase):
    STRATEGY = "v10"
    TICKER = "TQQQ"


class RapidFireV8ExitGuardTests(_RapidFireExitGuardMixin, TestCase):
    STRATEGY = "v8"
    TICKER = "CASY"
