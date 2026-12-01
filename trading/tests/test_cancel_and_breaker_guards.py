"""Broker cancel failures must not release an order; breakers cancel buys."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.order_router import get_order_router
from trading.services.risk_manager import RiskGuardrailService


class _CancelExecutor:
    def __init__(self, result=True):
        self.result = result

    def cancel_order(self, order_id, portfolio=None):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class CancelFailureTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Cancel Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def _trade(self, external_order_id):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="PENDING",
            is_settled=False,
            external_order_id=external_order_id,
        )

    def test_failed_broker_cancel_keeps_the_order_open(self):
        trade = self._trade("alp-live-1")
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._get_broker_executor",
            return_value=_CancelExecutor(RuntimeError("broker 503")),
        ):
            self.assertFalse(router.cancel_order(trade.id, reason="test"))

        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

    def test_unconfirmed_broker_cancel_keeps_the_order_open(self):
        trade = self._trade("alp-live-2")
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._get_broker_executor",
            return_value=_CancelExecutor(False),
        ):
            self.assertFalse(router.cancel_order(trade.id, reason="test"))

        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

    def test_confirmed_broker_cancel_marks_cancelled(self):
        trade = self._trade("alp-live-3")
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._get_broker_executor",
            return_value=_CancelExecutor(True),
        ):
            self.assertTrue(router.cancel_order(trade.id, reason="test"))

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")

    def test_internal_order_cancels_without_a_broker(self):
        trade = self._trade("ORD-INTERNAL")
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._get_broker_executor"
        ) as executor:
            self.assertTrue(router.cancel_order(trade.id, reason="test"))
            executor.assert_not_called()

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")


class SnapTradeCancelFailureTests(TestCase):
    def test_broker_exception_does_not_mark_the_local_order_cancelled(self):
        from types import SimpleNamespace

        from trading.services.snaptrade_client import TradingExecutor

        portfolio = Portfolio.objects.create(
            name="Snap Cancel Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="snap-user",
            snaptrade_account_id="snap-account",
            snaptrade_user_secret="snap-secret",
            is_active=True,
        )
        stock = Stock.objects.create(ticker="BIL", name="BIL")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="SUBMITTED",
            is_settled=False,
            external_order_id="snap-order-1",
        )

        class _Trading:
            def cancel_order(self, **kwargs):
                raise RuntimeError("broker 503")

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = SimpleNamespace(trading=_Trading())

        self.assertFalse(
            executor.cancel_order(
                "snap-order-1", portfolio=portfolio, user_secret="snap-secret"
            )
        )
        trade.refresh_from_db()
        self.assertEqual(trade.status, "SUBMITTED")


class CircuitBreakerCancelsInFlightBuysTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.circuit_breaker_drawdown_pct = Decimal("5.00")
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Breaker Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("8000.00"),
            total_value=Decimal("8000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="TQQQ", name="ProShares UltraPro QQQ")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=1,
            average_cost=Decimal("1000.00"),
            current_price=Decimal("1000.00"),
            current_value=Decimal("1000.00"),
        )
        self.pending_buy = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("1000.00"),
            limit_price=Decimal("1000.00"),
            status="PENDING",
            is_settled=False,
        )

    def test_breaker_cancels_in_flight_buy_orders(self):
        result = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=date(2026, 11, 30), log_alert=False
        )

        self.assertTrue(result["triggered"])
        self.pending_buy.refresh_from_db()
        self.assertEqual(self.pending_buy.status, "CANCELLED")
