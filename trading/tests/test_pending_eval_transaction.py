"""Pending-order evaluation must not hold SQLite's write lock over broker I/O.

``evaluate_pending_orders`` used to wrap the broker dispatch / status query in
``atomic_transaction()`` (SQLite ``BEGIN IMMEDIATE``).  A slow or retrying
broker call therefore blocked every other writer on the database.  These tests
run without Django's outer TestCase transaction so they observe the real
transaction state of the connection inside the broker call.
"""

import threading
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock, SystemSettings
from trading.services.order_router import get_order_router


class _RecordingExecutor:
    """Broker stub that records the DB transaction state of each network call."""

    def __init__(self, on_enter=None, wait_for=None):
        self.in_atomic = []
        self.calls = []
        self.on_enter = on_enter
        self.wait_for = wait_for
        self.writer_completed_during_call = None
        self.entered = threading.Event()

    def place_advanced_order(self, **kwargs):
        self.in_atomic.append(connection.in_atomic_block)
        self.calls.append(kwargs)
        self.entered.set()
        if self.on_enter is not None:
            self.on_enter()
        if self.wait_for is not None:
            # Did another connection manage to commit while we are "on the
            # wire"?  A held BEGIN IMMEDIATE would keep it waiting.
            self.writer_completed_during_call = self.wait_for.wait(timeout=3.0)
        return SimpleNamespace(
            external_order_id="broker-1",
            snaptrade_order_id="broker-1",
            status="FILLED",
            filled_price=kwargs["price"],
            filled_quantity=kwargs["quantity"],
            error_message="",
        )

    def update_trade_status(self, trade):
        self.in_atomic.append(connection.in_atomic_block)
        self.calls.append(trade.pk)
        trade.status = "FILLED"
        trade.filled_quantity = trade.quantity
        trade.filled_price = trade.price
        trade.order_value = Decimal(str(trade.quantity)) * (trade.price or Decimal("0"))
        trade.save(update_fields=["status", "filled_quantity", "filled_price", "order_value"])
        return True

    def cancel_order(self, *args, **kwargs):
        self.in_atomic.append(connection.in_atomic_block)
        return True


class PendingEvaluationTransactionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Pending Eval Transaction Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def _pending_limit_buy(self, **overrides):
        values = dict(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            status="PENDING",
            is_settled=False,
        )
        values.update(overrides)
        return Trade.objects.create(**values)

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

    def test_broker_dispatch_runs_outside_a_db_transaction(self):
        trade = self._pending_limit_buy()
        executor = _RecordingExecutor()

        filled = self._evaluate(executor)

        self.assertEqual([t.pk for t in filled], [trade.pk])
        self.assertEqual(executor.in_atomic, [False])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertTrue(trade.is_settled)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("9000.00"))

    def test_resting_broker_status_runs_outside_a_db_transaction(self):
        trade = self._pending_limit_buy(
            status="SUBMITTED",
            external_order_id="broker-resting-1",
        )
        executor = _RecordingExecutor()

        filled = self._evaluate(executor)

        self.assertEqual([t.pk for t in filled], [trade.pk])
        self.assertEqual(executor.in_atomic, [False])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")

    def test_another_writer_commits_while_the_broker_call_is_in_flight(self):
        self._pending_limit_buy()

        writer = {"error": None, "done": threading.Event()}

        def _write_probe_row():
            try:
                Stock.objects.create(ticker="WRITE_PROBE", name="Probe")
            except Exception as exc:  # pragma: no cover - assertion reports it
                writer["error"] = exc
            finally:
                connections.close_all()
                writer["done"].set()

        def _start_writer():
            threading.Thread(target=_write_probe_row, daemon=True).start()

        executor = _RecordingExecutor(
            on_enter=_start_writer,
            wait_for=writer["done"],
        )
        filled = self._evaluate(executor)

        self.assertEqual(len(filled), 1)
        self.assertTrue(
            executor.writer_completed_during_call,
            "a concurrent write did not commit while the broker call was in flight",
        )
        self.assertIsNone(writer["error"])
