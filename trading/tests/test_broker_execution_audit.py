"""Regression tests for the Phase 4 brokerage/execution audit.

Each test pins a bug that was confirmed in the owned execution modules:

* SnapTrade sync treated an empty broker position list as an API failure and
  left stale local positions behind.
* Alpaca persisted the broker spelling ``CANCELED`` instead of the ledger
  status ``CANCELLED``.
* The rapid-fire loop crashed with ``UnboundLocalError`` when pending-order
  evaluation failed.
* The circuit breaker passed a ``Trade`` instance to ``cancel_order`` (which
  expects a primary key), so broker buy orders were never actually cancelled.
* Resting orders were always reconciled through SnapTrade, even for Alpaca
  direct portfolios.
* A broker rejection created two REJECTED rows for one order attempt.
* Paper mode still polled the broker for pending trades.
* The executor captured at construction survived settings/portfolio changes.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.autotrader import AutoTraderService
from trading.services.order_router import get_order_router
from trading.services.snaptrade_client import TradingExecutor


class _Response:
    def __init__(self, body):
        self.body = body


class _EmptySnapTradeAccountInfo:
    """Broker that reports a flat account: no positions, cash only."""

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response([{"cash": 5000.0, "total": 5000.0, "buying_power": 5000.0}])

    def get_account_details(self, **kwargs):
        return _Response({"balance": {"cash": 5000.0, "total": 5000.0}})

    def get_user_account_orders_v2(self, **kwargs):
        return _Response({"orders": []})


class _EmptySnapTrade:
    def __init__(self):
        self.account_information = _EmptySnapTradeAccountInfo()


class _StatusAlpacaClient:
    def __init__(self, status):
        self.status = status
        self.submitted = []

    def submit_order(self, **kwargs):
        self.submitted.append(kwargs)
        return {"id": "alp-cancel-1", "status": self.status}

    def get_order(self, order_id):
        return {"id": order_id, "status": self.status}


class BrokerageAuditTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="Audit Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.short_selling_enabled = False
        self.settings.kill_switch_active = False
        self.settings.circuit_breaker_triggered = False
        self.settings.save()

        from trading.services.risk_manager import get_risk_manager

        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_setup")
        risk_mgr.reset_circuit_breaker()

    def tearDown(self):
        from trading.services.risk_manager import get_risk_manager

        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_teardown")
        risk_mgr.reset_circuit_breaker()
        cache.clear()


class SnapTradeStalePositionTests(BrokerageAuditTestCase):
    def test_empty_broker_positions_close_stale_local_rows(self):
        portfolio = Portfolio.objects.create(
            name="SnapTrade Flat Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            snaptrade_user_id="snap-user-audit",
            snaptrade_account_id="snap-account-audit",
            snaptrade_user_secret="snap-secret-audit",
            is_active=True,
        )
        stale = Position.objects.create(
            portfolio=portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("90.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _EmptySnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            synced = executor.sync_portfolio_positions(portfolio)

        self.assertEqual(synced, [])
        stale.refresh_from_db()
        self.assertEqual(stale.quantity, 0)
        self.assertEqual(stale.current_value, Decimal("0.00"))
        portfolio.refresh_from_db()
        self.assertEqual(portfolio.current_cash, Decimal("5000.00"))
        self.assertEqual(portfolio.sync_status, "OK")


class AlpacaTerminalStatusTests(BrokerageAuditTestCase):
    def test_canceled_submission_is_persisted_as_cancelled(self):
        executor = AlpacaExecutionService(client=_StatusAlpacaClient("canceled"))

        trade = executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
        )

        self.assertEqual(trade.status, "CANCELLED")
        self.assertNotEqual(trade.status, "CANCELED")

    def test_canceled_poll_is_persisted_as_cancelled(self):
        executor = AlpacaExecutionService(client=_StatusAlpacaClient("canceled"))
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="alp-cancel-2",
        )

        self.assertTrue(executor.update_trade_status(trade))
        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")


class RapidFireFailureTests(BrokerageAuditTestCase):
    def test_pending_order_failure_does_not_crash_cycle(self):
        trader = AutoTraderService(portfolio=self.portfolio)
        trader.order_router = MagicMock()
        trader.order_router.evaluate_pending_orders.side_effect = RuntimeError(
            "broker unavailable"
        )

        result = trader.evaluate_rapid_fire_ticks({}, positions=[])

        self.assertTrue(result["success"])
        self.assertEqual(result["executed_exits"], [])
        trader.order_router.evaluate_pending_orders.assert_called_once()

    def test_circuit_breaker_cancels_broker_buy_by_primary_key(self):
        trader = AutoTraderService(portfolio=self.portfolio)
        trader.order_router = MagicMock()
        trader.order_router.cancel_order.return_value = True

        position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        pending_buy = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="broker-buy-1",
        )
        today = timezone.now().date()
        trader._circuit_breaker_baseline[today] = Decimal("100000.00")

        result = trader.check_circuit_breaker(
            calculation_date=today,
            log_alert=False,
            positions=[position],
            current_value=Decimal("50000.00"),
        )

        self.assertTrue(result["triggered"])
        trader.order_router.cancel_order.assert_called()
        called_with = trader.order_router.cancel_order.call_args.args[0]
        self.assertIsInstance(called_with, int)
        self.assertEqual(called_with, pending_buy.id)
        pending_buy.refresh_from_db()
        self.assertEqual(pending_buy.status, "CANCELLED")


class RestingBrokerOrderRoutingTests(BrokerageAuditTestCase):
    def test_resting_order_uses_configured_backend_executor(self):
        self.settings.execution_mode = "broker"
        self.settings.save()
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        resting = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="STOP",
            quantity=10,
            price=Decimal("100.00"),
            stop_price=Decimal("90.00"),
            status="SUBMITTED",
            external_order_id="alp-resting-1",
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ), patch(
            "trading.services.order_router._get_broker_executor", return_value=executor
        ), patch(
            "trading.services.snaptrade_client.get_trading_executor",
            side_effect=AssertionError("SnapTrade must not poll Alpaca orders"),
        ):
            filled = router.evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("80.00")}
            )

        self.assertEqual(filled, [])
        executor.update_trade_status.assert_called_once()
        self.assertEqual(executor.update_trade_status.call_args.args[0].id, resting.id)


class BrokerRejectionRecordTests(BrokerageAuditTestCase):
    def test_broker_rejection_does_not_duplicate_trade_row(self):
        self.settings.execution_mode = "broker"
        self.settings.save()

        def _place_and_fail(**kwargs):
            Trade.objects.create(
                portfolio=kwargs["portfolio"],
                stock=kwargs["stock"],
                trade_type=kwargs["action"],
                order_type=kwargs["order_type"],
                quantity=kwargs["quantity"],
                price=kwargs["price"],
                status="REJECTED",
                external_order_id=kwargs["client_order_id"],
                error_message="broker rejected",
            )
            raise RuntimeError("broker rejected")

        executor = MagicMock()
        executor.place_advanced_order.side_effect = _place_and_fail
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ), patch(
            "trading.services.order_router._get_broker_executor", return_value=executor
        ):
            with self.assertRaises(Exception):
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=5,
                    price=Decimal("100.00"),
                    allow_duplicate=True,
                )

        trades = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trades.count(), 1)
        trade = trades.get()
        self.assertEqual(trade.status, "REJECTED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))


class PaperModeExecutorLeakTests(BrokerageAuditTestCase):
    def test_paper_mode_does_not_poll_broker_for_pending_trades(self):
        trader = AutoTraderService(portfolio=self.portfolio)
        trader.trading_executor = MagicMock()
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="paper-pending-1",
        )

        updated = trader.sync_pending_trades()

        self.assertEqual(updated, 0)
        trader.trading_executor.update_trade_status.assert_not_called()

    def test_execution_context_is_refreshed_after_mode_change(self):
        trader = AutoTraderService(portfolio=self.portfolio)
        sentinel = MagicMock()

        trader.settings.execution_mode = "broker"
        with patch(
            "trading.services.order_router._get_broker_executor",
            return_value=sentinel,
        ):
            trader._refresh_execution_context()
        self.assertIs(trader.trading_executor, sentinel)

        trader.settings.execution_mode = "paper"
        trader._refresh_execution_context()
        self.assertIsNone(trader.trading_executor)


class AmbiguousBrokerSubmissionTests(BrokerageAuditTestCase):
    """#51: an unknown submission result must reconcile, not resubmit."""

    def setUp(self):
        super().setUp()
        self.settings.execution_mode = "broker"
        self.settings.save()

    def _route(self, executor, allow_duplicate=True):
        router = get_order_router(self.portfolio)
        executor.place_advanced_order.side_effect = RuntimeError(
            "read timeout: no response from broker"
        )
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            return router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=5,
                price=Decimal("100.00"),
                allow_duplicate=allow_duplicate,
            )

    def test_timeout_without_broker_order_stays_pending_not_rejected(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = None

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertFalse(trade.is_settled)
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_next_cycle_is_blocked_instead_of_submitting_a_duplicate(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = None

        with self.assertRaises(Exception):
            self._route(executor)
        executor.place_advanced_order.reset_mock()

        from trading.services.risk_manager import RiskViolationError

        with self.assertRaises(RiskViolationError) as ctx:
            self._route(executor, allow_duplicate=False)

        self.assertEqual(ctx.exception.risk_code, "DUPLICATE_ORDER")
        executor.place_advanced_order.assert_not_called()
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio, stock=self.stock
            ).count(),
            1,
        )

    def test_broker_order_found_by_client_id_is_attached(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "id": "alpaca-order-9",
            "status": "NEW",
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertEqual(trade.external_order_id, "alpaca-order-9")

    def test_found_order_reuses_the_executor_pending_row(self):
        """The executor already persisted a PENDING row; reconciliation must
        attach the broker id to it, not mint a second row."""
        executor = MagicMock()

        def _place_then_timeout(**kwargs):
            Trade.objects.create(
                portfolio=kwargs["portfolio"],
                stock=kwargs["stock"],
                trade_type=kwargs["action"],
                order_type=kwargs["order_type"],
                quantity=kwargs["quantity"],
                price=kwargs["price"],
                status="PENDING",
                external_order_id=kwargs["client_order_id"],
            )
            raise RuntimeError("read timeout: no response from broker")

        executor.place_advanced_order.side_effect = _place_then_timeout
        executor.get_order_by_client_order_id.return_value = {
            "id": "alpaca-order-9",
            "status": "NEW",
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trades = Trade.objects.filter(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(trades.count(), 1)
        trade = trades.get()
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertEqual(trade.external_order_id, "alpaca-order-9")

    def test_no_reconciliation_api_keeps_the_ambiguous_order_open(self):
        """An executor without a client-id lookup must still avoid REJECTED."""
        from trading.services.risk_manager import RiskViolationError  # noqa: F401

        class _NoLookupExecutor:
            def place_advanced_order(self, **kwargs):
                raise RuntimeError("503 gateway timeout")

        router = get_order_router(self.portfolio)
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=_NoLookupExecutor(),
        ):
            with self.assertRaises(Exception):
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=5,
                    price=Decimal("100.00"),
                    allow_duplicate=True,
                )

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_reconciliation_lookup_failure_does_not_become_rejected(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.side_effect = RuntimeError(
            "broker lookup unavailable"
        )

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        # The submission outcome is still unknown, so the row stays open and
        # the duplicate guard prevents a second submission.
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_lookup_without_an_id_keeps_the_client_order_id(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "status": "NEW"
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_broker_lookup_filled_order_is_left_for_the_poller(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "id": "alpaca-order-filled",
            "status": "FILLED",
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        # The fill details are settled by update_trade_status, not inferred
        # from the reconciliation snapshot.
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertEqual(trade.external_order_id, "alpaca-order-filled")

    def test_broker_lookup_proving_expiry_is_terminal(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "id": "alpaca-order-expired",
            "status": "EXPIRED",
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "EXPIRED")
        self.assertEqual(trade.external_order_id, "alpaca-order-expired")

    def test_client_id_poll_fills_an_ambiguous_order(self):
        from datetime import timedelta

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="sor_ambiguous_1",
            is_settled=False,
        )
        Trade.objects.filter(pk=trade.pk).update(
            created_at=timezone.now() - timedelta(minutes=1)
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        executor.get_order_by_client_order_id.return_value = {
            "status": "FILLED",
            "filled_qty": 1,
            "filled_avg_price": "100.00",
        }

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_quantity, 1)

    def test_client_id_cancel_applies_the_filled_slice_once(self):
        from datetime import timedelta

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="sor_cancel_partial",
            filled_quantity=Decimal("2"),
            filled_price=Decimal("100.00"),
            is_settled=False,
        )
        Trade.objects.filter(pk=trade.pk).update(
            created_at=timezone.now() - timedelta(minutes=1)
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        executor.get_order_by_client_order_id.return_value = {
            "status": "CANCELED",
            "filled_qty": 2,
            "filled_avg_price": "100.00",
        }

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertTrue(trade.is_settled)
        position = self.portfolio.positions.get(stock=self.stock)
        self.assertEqual(position.quantity, Decimal("2"))

    def test_young_never_found_order_waits_for_reconciliation(self):
        from datetime import timedelta

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="sor_ambiguous_young",
            is_settled=False,
        )
        Trade.objects.filter(pk=trade.pk).update(
            created_at=timezone.now() - timedelta(minutes=1)
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        executor.get_order_by_client_order_id.return_value = None

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        trade.refresh_from_db()
        # Inside the reconciliation window: keep waiting, do not release yet.
        self.assertEqual(trade.status, "SUBMITTED")

    def test_settled_partial_is_not_evaluated_again(self):
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="PARTIALLY_FILLED",
            external_order_id="alp-settled-partial",
            filled_quantity=1,
            is_settled=True,
        )
        executor = MagicMock()

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        self.assertEqual(filled, [])
        executor.update_trade_status.assert_not_called()
        self.assertFalse(
            self.portfolio.positions.filter(stock=self.stock).exists()
        )

    def test_failed_lookup_never_expires_the_order(self):
        from datetime import timedelta

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="sor_lookup_outage",
            is_settled=False,
        )
        Trade.objects.filter(pk=trade.pk).update(
            created_at=timezone.now() - timedelta(minutes=10)
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        executor.get_order_by_client_order_id.side_effect = RuntimeError(
            "429 rate limited"
        )

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        trade.refresh_from_db()
        # An outage is not proof the broker never saw the order.
        self.assertEqual(trade.status, "SUBMITTED")

    def test_never_found_ambiguous_order_expires(self):
        from datetime import timedelta

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="sor_ambiguous_2",
            is_settled=False,
        )
        Trade.objects.filter(pk=trade.pk).update(
            created_at=timezone.now() - timedelta(minutes=10)
        )
        executor = MagicMock()
        executor.update_trade_status.return_value = False
        executor.get_order_by_client_order_id.return_value = None

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"AAPL": Decimal("100.00")}
            )

        trade.refresh_from_db()
        self.assertEqual(trade.status, "EXPIRED")

    def test_terminal_lookup_without_an_id_keeps_the_client_id(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "status": "CANCELED"
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "CANCELLED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_broker_lookup_proving_cancel_is_terminal(self):
        """If reconciliation finds the order already dead, close it out."""
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = {
            "id": "alpaca-order-dead",
            "status": "CANCELED",
        }

        with self.assertRaises(Exception):
            self._route(executor)

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "CANCELLED")
        self.assertEqual(trade.external_order_id, "alpaca-order-dead")

    def test_connection_reset_is_ambiguous_and_stays_open(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = None
        executor.place_advanced_order.side_effect = ConnectionResetError(
            "connection reset by peer"
        )
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            with self.assertRaises(Exception):
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=5,
                    price=Decimal("100.00"),
                    allow_duplicate=True,
                )

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertTrue(trade.external_order_id.startswith("sor_"))

    def test_status_code_rejection_is_terminal_without_lookup(self):
        """A structured 422 is deterministic even if the text is terse."""
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = None
        broker_error = RuntimeError("unprocessable entity")
        broker_error.status_code = 422
        executor.place_advanced_order.side_effect = broker_error
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            with self.assertRaises(Exception):
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=5,
                    price=Decimal("100.00"),
                    allow_duplicate=True,
                )

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "REJECTED")
        executor.get_order_by_client_order_id.assert_not_called()

    def test_deterministic_rejection_is_still_terminal(self):
        executor = MagicMock()
        executor.get_order_by_client_order_id.return_value = None
        router = get_order_router(self.portfolio)
        executor.place_advanced_order.side_effect = RuntimeError(
            "403 insufficient buying power"
        )

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            with self.assertRaises(Exception):
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=5,
                    price=Decimal("100.00"),
                    allow_duplicate=True,
                )

        trade = Trade.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(trade.status, "REJECTED")
