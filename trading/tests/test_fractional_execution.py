"""#89/#90: fractional positions liquidate and record exact units."""

import json
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade, TradeFill
from trading.models import Stock, SystemSettings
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
        self.assertEqual(Decimal(str(trade.quantity)), Decimal("10.4"))

        fill = TradeFill.record_fill(
            trade=trade,
            fill_price=Decimal("100.00"),
            fill_quantity=Decimal("0.4"),
        )
        self.assertEqual(Decimal(str(fill.fill_quantity)), Decimal("0.4"))

    def test_audit_log_keeps_fractional_quantity(self):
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
