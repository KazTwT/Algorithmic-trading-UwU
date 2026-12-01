"""Partially filled broker orders must be polled and eventually settled."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.order_router import get_order_router


class _PartialExecutor:
    def __init__(self, steps):
        self.steps = list(steps)

    def update_trade_status(self, trade):
        status, filled_qty, price = self.steps.pop(0)
        trade.status = status
        trade.filled_quantity = filled_qty
        trade.filled_price = Decimal(str(price))
        trade.order_value = Decimal(str(filled_qty)) * trade.filled_price
        trade.save(
            update_fields=[
                "status",
                "filled_quantity",
                "filled_price",
                "order_value",
            ]
        )
        return True

    def cancel_order(self, *args, **kwargs):
        return True


class _SettlingExecutor(_PartialExecutor):
    """Mimics the real executor: a FILLED poll settles the ledger."""

    def update_trade_status(self, trade):
        updated = super().update_trade_status(trade)
        if updated and trade.status == "FILLED" and not trade.is_settled:
            trade.update_position()
        return updated


class PartialFillLifecycleTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Partial Fill Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def _trade(self):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            status="SUBMITTED",
            is_settled=False,
            external_order_id="partial-1",
        )

    def _evaluate(self, executor):
        router = get_order_router(self.portfolio)
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
        ):
            return router.evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("100.00")}
            )

    def test_partial_is_polled_then_full_fill_settles_once(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("FILLED", 10, "100.00"),
            ]
        )

        first = self._evaluate(executor)
        self.assertEqual(first, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertFalse(trade.is_settled)
        self.assertFalse(Position.objects.filter(portfolio=self.portfolio).exists())

        second = self._evaluate(executor)
        self.assertEqual([t.pk for t in second], [trade.pk])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        # Exactly the full quantity, not 4 + 10.
        self.assertEqual(position.quantity, 10)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9000.00"))

    def test_partial_then_cancel_settles_the_filled_slice(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("CANCELLED", 4, "100.00"),
            ]
        )

        self._evaluate(executor)
        result = self._evaluate(executor)

        self.assertEqual(result, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9600.00"))

    def test_repeated_partial_reports_settle_only_the_final_quantity(self):
        """A working order can report growth many times; never add each slice."""
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 2, "100.00"),
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("PARTIALLY_FILLED", 6, "100.00"),
                ("FILLED", 10, "100.00"),
            ]
        )

        for _ in range(3):
            self.assertEqual(self._evaluate(executor), [])
            trade.refresh_from_db()
            self.assertEqual(trade.status, "PARTIALLY_FILLED")
            self.assertFalse(trade.is_settled)
            self.assertFalse(
                Position.objects.filter(portfolio=self.portfolio).exists()
            )

        settled = self._evaluate(executor)
        self.assertEqual([t.pk for t in settled], [trade.pk])
        trade.refresh_from_db()
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 10)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9000.00"))

    def test_sync_and_evaluate_keeps_a_partial_order_in_the_poll_set(self):
        """A partial order with no holdings must still reach the evaluator."""
        trade = self._trade()
        trade.status = "PARTIALLY_FILLED"
        trade.filled_quantity = 4
        trade.save(update_fields=["status", "filled_quantity"])

        service = AutoTraderService(portfolio=self.portfolio)
        service.order_router = MagicMock()
        service.order_router.evaluate_pending_orders.return_value = []

        service.sync_and_evaluate_pending_orders(
            ticks={"QQQ": Decimal("100.00")}
        )

        service.order_router.evaluate_pending_orders.assert_called_once()

    def test_fractional_partial_settles_exact_units(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", Decimal("4.5"), "100.00"),
                ("FILLED", Decimal("4.5"), "100.00"),
            ]
        )

        self._evaluate(executor)
        self._evaluate(executor)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, Decimal("4.5"))

    def test_settled_fill_is_never_applied_twice(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [("FILLED", 10, "100.00"), ("FILLED", 10, "100.00")]
        )

        first = self._evaluate(executor)
        self.assertEqual([t.pk for t in first], [trade.pk])
        self._evaluate(executor)

        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 10)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9000.00"))

    def test_growing_partial_reports_settle_the_final_quantity_once(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 6, "100.00"),
                ("FILLED", 10, "100.00"),
            ]
        )

        self._evaluate(executor)
        self._evaluate(executor)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        # Exactly the order quantity, never the 6 + 10 partial reports.
        self.assertEqual(position.quantity, 10)

    def test_zero_fill_rejection_moves_nothing(self):
        trade = self._trade()
        executor = _PartialExecutor([("REJECTED", 0, "100.00")])

        self._evaluate(executor)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "REJECTED")
        self.assertFalse(Position.objects.filter(portfolio=self.portfolio).exists())
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"))

    def test_zero_fill_partial_remains_open_and_polled(self):
        trade = self._trade()
        trade.status = "PARTIALLY_FILLED"
        trade.filled_quantity = 0
        trade.save(update_fields=["status", "filled_quantity"])

        executor = MagicMock()
        executor.update_trade_status.return_value = False
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        service.sync_pending_trades()

        executor.update_trade_status.assert_called_once()
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertFalse(trade.is_settled)

    def test_cancel_with_no_fill_moves_nothing(self):
        trade = self._trade()
        executor = _PartialExecutor([("CANCELLED", 0, "100.00")])

        result = self._evaluate(executor)

        self.assertEqual(result, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertFalse(Position.objects.filter(portfolio=self.portfolio).exists())
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"))

    def test_partial_then_rejection_settles_the_filled_slice(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("REJECTED", 4, "100.00"),
            ]
        )

        self._evaluate(executor)
        result = self._evaluate(executor)

        self.assertEqual(result, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "REJECTED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9600.00"))

    def test_partial_then_expiry_settles_the_filled_slice(self):
        trade = self._trade()
        executor = _PartialExecutor(
            [
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("EXPIRED", 4, "100.00"),
            ]
        )

        self._evaluate(executor)
        result = self._evaluate(executor)

        self.assertEqual(result, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "EXPIRED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9600.00"))

    def test_fill_sync_waits_for_the_portfolio_lock(self):
        from trading.services.process_lock import (
            InterProcessLock,
            portfolio_rebalance_lock_name,
        )

        trade = self._trade()
        executor = _SettlingExecutor([("FILLED", 10, "100.00")])
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        lock = InterProcessLock(portfolio_rebalance_lock_name(self.portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            self.assertEqual(service.sync_pending_trades(), 0)
        finally:
            lock.release()

        self.assertFalse(
            Position.objects.filter(portfolio=self.portfolio).exists()
        )
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"))
        trade.refresh_from_db()
        self.assertEqual(trade.status, "SUBMITTED")

        self.assertEqual(service.sync_pending_trades(), 1)
        trade.refresh_from_db()
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 10)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9000.00"))

    def test_working_partial_is_polled_and_left_open(self):
        """A partial that the broker still reports working must stay pollable."""
        trade = self._trade()
        trade.status = "PARTIALLY_FILLED"
        trade.filled_quantity = 4
        trade.save(update_fields=["status", "filled_quantity"])

        executor = MagicMock()
        executor.update_trade_status.return_value = False
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        service.sync_pending_trades()

        executor.update_trade_status.assert_called_once()
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertFalse(trade.is_settled)

    def test_sync_pending_trades_settles_a_partial_that_the_broker_cancels(self):
        trade = self._trade()
        executor = _PartialExecutor([("CANCELLED", 4, "100.00")])
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        self.assertEqual(service.sync_pending_trades(), 1)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9600.00"))

    def test_sync_pending_trades_polls_partial_orders(self):
        trade = self._trade()
        executor = _PartialExecutor([("PARTIALLY_FILLED", 3, "100.00")])
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        updated = service.sync_pending_trades()

        self.assertEqual(updated, 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertEqual(trade.filled_quantity, 3)
