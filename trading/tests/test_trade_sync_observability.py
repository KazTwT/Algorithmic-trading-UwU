"""#155: settlement failures are visible at WARNING and in /health/."""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.trade_sync_status import (
    get_trade_sync_status,
    record_failure,
    reset_trade_sync_status,
)
from trading.services.watchdog import check_system_health


class TradeSyncObservabilityTests(TestCase):
    def setUp(self):
        reset_trade_sync_status()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.auto_trading_enabled = True
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Trade Sync Health",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

        # These tests are about trade-sync observability, not V8 panel
        # readiness.  Pretend the cross-section is fresh so the health gate
        # stays quiet.
        panel_patch = patch(
            "trading.services.watchdog._v8_panel_health",
            return_value={
                "expected_session": "2026-12-16",
                "last_session": "2026-12-16",
                "stale": False,
            },
        )
        panel_patch.start()
        self.addCleanup(panel_patch.stop)

    def tearDown(self):
        reset_trade_sync_status()

    def _pending_trade(self, external_order_id="alp-settlement-1"):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            status="SUBMITTED",
            external_order_id=external_order_id,
            is_settled=False,
        )

    def test_healthy_status_is_exposed_with_zero_failures(self):
        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        self.assertEqual(
            health["trade_sync"],
            {"consecutive_failures": 0, "healthy": True},
        )

    def test_settlement_failure_is_warned_and_counted(self):
        self._pending_trade()

        class _ExplodingExecutor:
            def update_trade_status(self, trade):
                raise RuntimeError("broker settle timeout")

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _ExplodingExecutor()

        with self.assertLogs("trading.services.autotrader", level="WARNING"):
            service._sync_pending_trades_locked()

        status = get_trade_sync_status()
        self.assertEqual(status["consecutive_failures"], 1)
        self.assertFalse(status["healthy"])

    def test_paper_cycle_does_not_clear_prior_failures(self):
        record_failure("persistent settlement failure")

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "paper"
        service.trading_executor = None

        service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 1
        )

    def test_successful_sync_resets_the_counter(self):
        record_failure("old failure")

        class _OkExecutor:
            def update_trade_status(self, trade):
                return False

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _OkExecutor()

        service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 0
        )

    def test_successful_sync_restores_healthy_status(self):
        for index in range(3):
            record_failure(f"failure-{index}")

        class _OkExecutor:
            def update_trade_status(self, trade):
                return False

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _OkExecutor()
        service._sync_pending_trades_locked()

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertEqual(
            health["trade_sync"]["consecutive_failures"], 0
        )
        self.assertTrue(health["trade_sync"]["healthy"])

    def test_one_failed_cycle_with_two_trades_counts_once(self):
        class _ExplodingExecutor:
            def update_trade_status(self, trade):
                raise RuntimeError("settle still failing")

        self._pending_trade("alp-a")
        self._pending_trade("alp-b")
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _ExplodingExecutor()

        with self.assertLogs("trading.services.autotrader", level="WARNING"):
            service._sync_pending_trades_locked()

        # The counter is per failed cycle, not per failed row: three cycles
        # (health's threshold), not three individual trades, must alert.
        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 1
        )

    def test_two_failed_cycles_stay_below_the_health_threshold(self):
        class _ExplodingExecutor:
            def update_trade_status(self, trade):
                raise RuntimeError("settle still failing")

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _ExplodingExecutor()
        self._pending_trade()

        with self.assertLogs("trading.services.autotrader", level="WARNING"):
            service._sync_pending_trades_locked()
            service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 2
        )
        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(
            health["trade_sync"]["consecutive_failures"], 2
        )
        self.assertFalse(health["trade_sync"]["healthy"])

    def test_health_degrades_after_three_failed_settlements(self):
        for index in range(3):
            record_failure(f"failure-{index}")

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertEqual(
            health["trade_sync"]["consecutive_failures"], 3
        )
        self.assertFalse(health["trade_sync"]["healthy"])

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)
        self.assertNotIn("failure-0", str(health))


class BrokerStatusOutageTests(TradeSyncObservabilityTests):
    """#290: a broker-status outage must not look like a healthy sync."""

    def test_alpaca_status_outage_counts_as_a_failed_cycle(self):
        from trading.services.alpaca_client import AlpacaExecutionService

        class _OutageClient:
            def get_order(self, order_id):
                raise RuntimeError("broker order endpoint 503")

            def cancel_order(self, order_id):
                return True

        self._pending_trade("alp-outage")
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = AlpacaExecutionService(
            client=_OutageClient()
        )

        with self.assertLogs("trading.services.autotrader", level="WARNING"):
            service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 1
        )
        self.assertFalse(get_trade_sync_status()["healthy"])

    def test_alpaca_status_outage_raises_a_typed_transport_error(self):
        from trading.services.alpaca_client import AlpacaExecutionService
        from trading.services.broker_errors import BrokerOrderStatusError

        class _OutageClient:
            def get_order(self, order_id):
                raise RuntimeError("broker order endpoint 503")

            def cancel_order(self, order_id):
                return True

        trade = self._pending_trade("alp-typed-outage")
        service = AlpacaExecutionService(client=_OutageClient())

        with self.assertRaises(BrokerOrderStatusError):
            service.update_trade_status(trade)

    def test_an_unchanged_pending_order_does_not_clear_prior_failures(self):
        record_failure("persistent settlement failure")
        self._pending_trade()

        class _UnchangedExecutor:
            def update_trade_status(self, trade):
                return False

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _UnchangedExecutor()
        service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 1
        )

    def test_a_confirmed_pending_order_resets_the_counter(self):
        record_failure("old failure")
        self._pending_trade()

        class _ConfirmedExecutor:
            def update_trade_status(self, trade):
                return True

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _ConfirmedExecutor()
        service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 0
        )

    def test_snaptrade_status_outage_raises_instead_of_returning_false(self):
        from types import SimpleNamespace

        from trading.services.snaptrade_client import TradingExecutor

        portfolio = Portfolio.objects.create(
            name="Snap Outage",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-outage-user",
            snaptrade_account_id="snap-outage-account",
            snaptrade_user_secret="snap-outage-secret",
            is_active=True,
        )
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="snap-outage-order",
            is_settled=False,
        )

        class _DownAccountInfo:
            def get_user_account_order_detail_v2(self, **kwargs):
                raise RuntimeError("detail endpoint 503")

            def get_user_account_orders_v2(self, **kwargs):
                raise RuntimeError("orders endpoint 503")

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = SimpleNamespace(
            account_information=_DownAccountInfo()
        )
        with patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ):
            service = AutoTraderService(portfolio=portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = executor

        with self.assertLogs("trading.services.autotrader", level="WARNING"):
            service._sync_pending_trades_locked()

        self.assertEqual(
            get_trade_sync_status()["consecutive_failures"], 1
        )
        trade.refresh_from_db()
        self.assertEqual(trade.status, "SUBMITTED")
