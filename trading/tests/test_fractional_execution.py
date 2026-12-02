"""#89/#90: fractional positions liquidate and record exact units."""

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade, TradeFill
from trading.models import Stock, SystemSettings, AutomationLog
from trading.services.order_router import get_order_router


class FractionalLiquidationTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Fractional Liquidation",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=Decimal("0.4"),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("40.00"),
        )

    def test_panic_liquidation_skips_while_a_cycle_holds_the_lock(self):
        from trading.services.process_lock import (
            InterProcessLock,
            portfolio_rebalance_lock_name,
        )

        lock = InterProcessLock(portfolio_rebalance_lock_name(self.portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            trades = get_order_router(self.portfolio).panic_liquidate_all(
                portfolio=self.portfolio, reason="overlap"
            )
        finally:
            lock.release()

        self.assertEqual(trades, [])
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0.4"))

    def test_panic_liquidate_all_closes_a_sub_share_position(self):
        trades = get_order_router(self.portfolio).panic_liquidate_all(
            portfolio=self.portfolio, reason="test"
        )

        self.assertEqual(len(trades), 1)
        self.assertEqual(Decimal(str(trades[0].quantity)), Decimal("0.4"))
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))


class PanicLiquidationOrderSweepTests(TestCase):
    """#132/#133: the emergency flat must cancel every resting order."""

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Panic Order Sweep",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.held = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        self.flat = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.50"),
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.held,
            quantity=Decimal("1"),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("100.00"),
        )

    def _orphan_sell(self) -> Trade:
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.flat,
            trade_type="SELL",
            order_type="STOP",
            quantity=3,
            stop_price=Decimal("90.00"),
            status="SUBMITTED",
        )

    def test_panic_liquidate_all_cancels_an_orphan_sell_on_a_flat_ticker(self):
        orphan = self._orphan_sell()

        report = get_order_router(self.portfolio).panic_liquidate_all_report(
            portfolio=self.portfolio, reason="emergency"
        )

        orphan.refresh_from_db()
        self.assertEqual(orphan.status, "CANCELLED")
        self.assertEqual(report.cancel_failures, [])
        self.assertEqual(report.remaining_open_orders, [])
        self.assertTrue(report.complete)
        self.assertEqual(
            Position.objects.get(
                portfolio=self.portfolio, stock=self.held
            ).quantity,
            Decimal("0"),
        )

    def test_panic_liquidate_cancels_orders_even_without_a_position(self):
        orphan = self._orphan_sell()

        result = get_order_router(self.portfolio).panic_liquidate(
            stock=self.flat, portfolio=self.portfolio
        )

        self.assertIsNone(result)
        orphan.refresh_from_db()
        self.assertEqual(orphan.status, "CANCELLED")

    def test_report_surfaces_cancel_failures_and_still_working_orders(self):
        orphan = self._orphan_sell()
        router = get_order_router(self.portfolio)

        with patch.object(router, "cancel_order", return_value=False):
            report = router.panic_liquidate_all_report(
                portfolio=self.portfolio, reason="emergency"
            )

        self.assertEqual(report.cancel_failures, [orphan.id])
        self.assertEqual(report.remaining_open_orders, [orphan.id])
        self.assertFalse(report.complete)

        log = (
            AutomationLog.objects.filter(action="ORDER_EXEC")
            .order_by("-timestamp")
            .first()
        )
        self.assertEqual(log.status, "ERROR")
        self.assertIn("Cancel failures", log.details)
        self.assertIn("Orders still working", log.details)


class FractionalBrokerSerializationTests(TestCase):
    def test_alpaca_order_payload_keeps_fractional_units(self):
        from trading.services.alpaca_client import AlpacaClient

        captured = {}

        def transport(method, path, headers, payload):
            captured.update(payload or {})
            return 200, {"id": "ord-1", "status": "accepted"}

        client = AlpacaClient(
            api_key="k", secret_key="s", transport_override=transport
        )
        client.submit_order("QQQ", qty=Decimal("0.4"), side="buy")

        self.assertEqual(captured["qty"], "0.4")

    def test_alpaca_client_lookup_only_returns_none_on_404(self):
        from trading.services.alpaca_client import (
            AlpacaAPIError,
            AlpacaExecutionService,
        )

        class _Client:
            def __init__(self, status):
                self.status = status

            def get_order_by_client_order_id(self, _cid):
                raise AlpacaAPIError("boom", status_code=self.status)

        service = AlpacaExecutionService(client=_Client(404))
        self.assertIsNone(service.get_order_by_client_order_id("sor_1"))
        service = AlpacaExecutionService(client=_Client(503))
        with self.assertRaises(AlpacaAPIError):
            service.get_order_by_client_order_id("sor_1")


class KillSwitchLiquidationTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.kill_switch_active = True
        self.settings.kill_switch_reason = "[TEST] engaged"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Kill Switch Liquidation",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=Decimal("1"),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("100.00"),
        )

    def test_emergency_liquidation_can_close_positions_while_killed(self):
        trades = get_order_router(self.portfolio).panic_liquidate_all(
            portfolio=self.portfolio, reason="kill switch test"
        )

        self.assertEqual(len(trades), 1)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))

    def test_regular_orders_are_still_blocked_while_killed(self):
        from trading.services.risk_manager import RiskViolationError

        with self.assertRaises(RiskViolationError) as ctx:
            get_order_router(self.portfolio).route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("100.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "KILL_SWITCH_ACTIVE")


class FractionalFillRecordingTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Fractional Recording",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )

    def test_trade_and_fill_keep_fractional_quantity(self):
        trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("10.4"),
            price=Decimal("100.00"),
        )
        trade.refresh_from_db()
        self.assertEqual(Decimal(str(trade.quantity)), Decimal("10.4"))

        fill = TradeFill.record_fill(
            trade=trade,
            fill_price=Decimal("100.00"),
            fill_quantity=Decimal("0.4"),
        )
        fill.refresh_from_db()
        self.assertEqual(Decimal(str(fill.fill_quantity)), Decimal("0.4"))

    def test_audit_log_keeps_fractional_quantity(self):
        # Audit writes are deferred until the fill transaction commits.
        with self.captureOnCommitCallbacks(execute=True):
            trade = Trade.record_filled_trade(
                portfolio=self.portfolio,
                stock=self.stock,
                trade_type="BUY",
                quantity=Decimal("10.4"),
                price=Decimal("100.00"),
            )
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        records = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        record = next(
            r
            for r in reversed(records)
            if r.get("trade_id") == trade.id
        )
        self.assertEqual(record["quantity"], 10.4)


class _AlpacaBookClient:
    is_paper = True

    def get_account(self):
        return {"cash": "600.00", "equity": "1000.00"}

    def list_positions(self):
        return [
            {
                "symbol": "QQQ",
                "qty": "4",
                "avg_entry_price": "100.00",
                "current_price": "100.00",
                "market_value": "400.00",
                "unrealized_pl": "0.00",
            }
        ]


class AlpacaTerminalPartialSyncTests(TestCase):
    def test_synced_positions_mark_terminal_partial_settled(self):
        from trading.services.alpaca_client import AlpacaExecutionService

        portfolio = Portfolio.objects.create(
            name="Alpaca Terminal Partial",
            initial_cash=Decimal("600.00"),
            current_cash=Decimal("600.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        Position.objects.create(
            portfolio=portfolio,
            stock=stock,
            quantity=Decimal("4"),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("400.00"),
        )
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=Decimal("4"),
            price=Decimal("100.00"),
            status="CANCELLED",
            filled_quantity=Decimal("4"),
            external_order_id="alp-partial-cancel",
            is_settled=False,
        )

        AlpacaExecutionService(client=_AlpacaBookClient()).sync_portfolio_positions(
            portfolio
        )

        trade.refresh_from_db()
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(portfolio=portfolio, stock=stock)
        self.assertEqual(position.quantity, Decimal("4"))
        portfolio.refresh_from_db()
        self.assertEqual(portfolio.current_cash, Decimal("600.00"))


class SnapTradeFractionalUpdateTests(TestCase):
    def test_update_trade_status_keeps_sub_share_fill(self):
        from types import SimpleNamespace

        from trading.services.snaptrade_client import TradingExecutor

        class _Response:
            def __init__(self, body):
                self.body = body

        class _AccountInfo:
            def get_user_account_order_detail_v2(self, **kwargs):
                return _Response(
                    {
                        "status": "EXECUTED",
                        "filled_units": 0.4,
                        "execution_price": 400.0,
                    }
                )

        portfolio = Portfolio.objects.create(
            name="Snap Fractional Update",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-frac-user",
            snaptrade_account_id="snap-frac-account",
            snaptrade_user_secret="snap-frac-secret",
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=Decimal("0.4"),
            price=Decimal("400.00"),
            status="SUBMITTED",
            external_order_id="ord-frac-1",
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = SimpleNamespace(account_information=_AccountInfo())

        executor.update_trade_status(trade)
        trade.refresh_from_db()

        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(Decimal(str(trade.filled_quantity)), Decimal("0.4"))


class NotificationFractionalQuantityTests(TestCase):
    def test_payload_keeps_sub_share_quantity(self):
        from trading.services.notification_queue import format_trade_payload

        portfolio = Portfolio.objects.create(
            name="Notification Fractional",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=Decimal("0.4"),
            price=Decimal("400.00"),
            status="FILLED",
        )
        payload = format_trade_payload(trade)
        self.assertEqual(payload["quantity"], 0.4)
