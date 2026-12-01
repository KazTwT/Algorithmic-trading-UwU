"""T4: end-to-end proof of the risk brakes under gaps and partial failures.

Everything here is synthetic: no live order is submitted and no real ledger is
written.  The V10.1 signal, the 23/5 policy and the cash-only invariant are not
modified by these tests; they are the contract being measured.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portfolio.models import PerformanceMetric, Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.engine_v10 import CASH_CUSHION, V10Engine
from trading.services.order_router import get_order_router
from trading.services.risk_manager import (
    CIRCUIT_BREAKER_TRIGGERED,
    KILL_SWITCH_ACTIVE,
    RiskGuardrailService,
    RiskViolationError,
)
from trading.services.strategy_v10 import CALM, CHOPPY
from trading.tests.support import AuthenticatedTestCase


def _weekdays(count, start=date(2023, 1, 2)):
    days, cursor = [], start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _series(days, base, drift, wobble=0.0015):
    return [
        base * ((1.0 + drift) ** index) * (1.0 + (wobble if index % 2 else -wobble))
        for index in range(len(days))
    ]


def _series_to_last(days, base, drift, wobble, last):
    raw = _series(days, base, drift, wobble)
    factor = float(last) / raw[-1]
    return [round(price * factor, 4) for price in raw]


class GapStressSizingTests(TestCase):
    """Overnight gaps on the held fund cannot turn 1.0x cash into margin."""

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v10"
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.days = _weekdays(260)
        self.portfolio = Portfolio.objects.create(
            name="Gap Stress Portfolio",
            initial_cash=Decimal("105000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("105000.00"),
            is_active=True,
        )

    def _write_universe(self, qqq_wobble):
        PriceData.objects.all().delete()
        # Scale every series so the last close is exactly $100.00.  That makes
        # the gap arithmetic in the assertions exact rather than approximate.
        specs = {
            "QQQ": (300.0, 0.0008, qqq_wobble),
            "TQQQ": (50.0, 0.0024, 0.0015),
            "QLD": (70.0, 0.0016, 0.0015),
            "BIL": (100.0, 0.0, 0.0),
        }
        for ticker, (base, drift, wobble) in specs.items():
            stock, _ = Stock.objects.get_or_create(
                ticker=ticker, defaults={"name": f"{ticker} ETF"}
            )
            prices = _series_to_last(
                self.days, base, drift, wobble, 100.0
            )
            PriceData.objects.bulk_create(
                [
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=price,
                        high=round(price * 1.005, 4),
                        low=round(price * 0.995, 4),
                        close=price,
                        adjusted_close=price,
                        volume=1_000_000,
                    )
                    for day, price in zip(self.days, prices)
                ]
            )

    def _run_gap(self, held, target, qqq_wobble, expected_regime, gap):
        self._write_universe(qqq_wobble)
        Position.objects.all().delete()

        shares = Decimal("1000")
        gap_price = (Decimal("100.00") * (Decimal("1.00") - gap)).quantize(
            Decimal("0.0001")
        )
        held_stock = Stock.objects.get(ticker=held)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=held_stock,
            quantity=shares,
            average_cost=Decimal("100.0000"),
            current_price=gap_price,
            current_value=(shares * gap_price).quantize(Decimal("0.01")),
        )
        self.portfolio.current_cash = Decimal("5000.00")
        self.portfolio.save(update_fields=["current_cash"])

        plan = V10Engine(
            portfolio=self.portfolio,
            settings=self.settings,
            decision_date=self.days[-1],
        ).plan()

        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["regime"], expected_regime)
        self.assertEqual(plan["holdings"], f"{target} 100%")
        self.assertEqual(plan["weight_gross"], 1.0)
        self.assertEqual(plan["targets"][0]["ticker"], target)
        self.assertEqual(plan["targets"][0]["weight"], 1.0)

        equity = Decimal("5000.00") + (shares * gap_price)
        self.assertEqual(plan["equity"], equity)

        allocation = {
            stock.ticker: quantity for stock, quantity in plan["allocations"].items()
        }
        self.assertEqual(allocation[held], 0)
        target_price = Decimal(str(plan["targets"][0]["price"]))
        expected_quantity = int((equity * CASH_CUSHION) / target_price)
        self.assertEqual(allocation[target], expected_quantity)

        # The held position is already below 1.0x after the gap; the next
        # target is funded only from the gapped book, never from margin.
        held_gross = (shares * gap_price) / equity
        self.assertLessEqual(held_gross, Decimal("1.00"))

        buy_cost = Decimal(expected_quantity) * target_price
        sale_proceeds = shares * gap_price
        cash_after = Decimal("5000.00") + sale_proceeds - buy_cost
        self.assertEqual(cash_after, Decimal("300.00"))
        self.assertGreaterEqual(cash_after, Decimal("0.00"))

        target_gross = buy_cost / equity
        self.assertLessEqual(target_gross, Decimal("1.00"))
        self.assertLessEqual(target_gross, CASH_CUSHION)

        # Bring the post-gap, post-rebalance book forward and prove the next
        # plan is still evaluable and still cash-only.
        Position.objects.all().delete()
        target_stock = Stock.objects.get(ticker=target)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=target_stock,
            quantity=Decimal(expected_quantity),
            average_cost=target_price,
            current_price=target_price,
            current_value=buy_cost.quantize(Decimal("0.01")),
        )
        self.portfolio.current_cash = cash_after.quantize(Decimal("0.01"))
        self.portfolio.save(update_fields=["current_cash"])

        next_plan = V10Engine(
            portfolio=self.portfolio,
            settings=self.settings,
            decision_date=self.days[-1],
        ).plan()
        self.assertTrue(next_plan["ready"], next_plan["message"])
        next_allocation = {
            stock.ticker: quantity
            for stock, quantity in next_plan["allocations"].items()
        }
        self.assertEqual(next_allocation[target], expected_quantity)
        self.assertLessEqual(
            Decimal(expected_quantity) * target_price / next_plan["equity"],
            Decimal("1.00"),
        )

    def test_qqq_gap_rotates_to_tqqq_without_margin(self):
        for gap in (Decimal("0.08"), Decimal("0.15"), Decimal("0.25")):
            with self.subTest(held="QQQ", gap=str(gap)):
                self._run_gap("QQQ", "TQQQ", 0.0015, CALM, gap)

    def test_qld_gap_rotates_to_tqqq_without_margin(self):
        for gap in (Decimal("0.08"), Decimal("0.15"), Decimal("0.25")):
            with self.subTest(held="QLD", gap=str(gap)):
                self._run_gap("QLD", "TQQQ", 0.0015, CALM, gap)

    def test_tqqq_gap_rotates_to_qqq_without_margin(self):
        for gap in (Decimal("0.08"), Decimal("0.15"), Decimal("0.25")):
            with self.subTest(held="TQQQ", gap=str(gap)):
                self._run_gap("TQQQ", "QQQ", 0.0180, CHOPPY, gap)


class _RiskSettingsMixin:
    def _init_risk_settings(self, **overrides):
        for var in ("TRADING_KILL_SWITCH", "EMERGENCY_HALT"):
            import os

            os.environ.pop(var, None)
        kill_file = RiskGuardrailService.get_kill_switch_file_path()
        if kill_file.exists():
            kill_file.unlink()

        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.strategy = "v10"
        self.settings.circuit_breaker_drawdown_pct = Decimal("5.00")
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.kill_switch_active = False
        self.settings.kill_switch_reason = ""
        self.settings.kill_switch_activated_at = None
        for key, value in overrides.items():
            setattr(self.settings, key, value)
        self.settings.save()

    def tearDown(self):
        import os

        kill_file = RiskGuardrailService.get_kill_switch_file_path()
        if kill_file.exists():
            kill_file.unlink()
        for var in ("TRADING_KILL_SWITCH", "EMERGENCY_HALT"):
            os.environ.pop(var, None)
        RiskGuardrailService.reset_circuit_breaker()
        super().tearDown()


class DailyDrawdownBreakerTests(_RiskSettingsMixin, TestCase):
    def setUp(self):
        self._init_risk_settings()
        self.today = timezone.now().date()
        self.yesterday = self.today - timedelta(days=1)
        self.portfolio = Portfolio.objects.create(
            name="Breaker Hardening",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("100000.00"),
            broker_total_equity=Decimal("100000.00"),
            snaptrade_account_id="live-risk-hardening",
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=1,
            average_cost=Decimal("1000.00"),
            current_price=Decimal("1000.00"),
            current_value=Decimal("1000.00"),
        )

    def _set_equity(self, value):
        self.portfolio.broker_total_equity = Decimal(value)
        self.portfolio.total_value = Decimal(value)
        self.portfolio.save(
            update_fields=["broker_total_equity", "total_value"]
        )

    def test_trip_blocks_buys_allows_exits_cools_down_and_rearms(self):
        PerformanceMetric.record_daily(self.portfolio, self.yesterday)
        self._set_equity("95000.00")

        pending_buy = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="PENDING",
            external_order_id="ORD-BREAKER-TEST",
            is_settled=False,
        )
        queued_signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=1,
        )

        result = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=self.today, log_alert=True
        )

        self.assertTrue(result["triggered"])
        self.assertEqual(result["drop_pct"], Decimal("5.00"))
        self.assertEqual(result["baseline_value"], Decimal("100000.00"))
        self.assertFalse(result["baseline_missing"])

        self.settings.refresh_from_db()
        self.assertTrue(self.settings.circuit_breaker_triggered)
        self.assertIsNotNone(self.settings.circuit_breaker_triggered_at)
        pending_buy.refresh_from_db()
        self.assertEqual(pending_buy.status, "CANCELLED")
        self.assertFalse(TradingSignal.objects.filter(pk=queued_signal.pk).exists())
        self.assertTrue(
            AutomationLog.objects.filter(
                action="CIRCUIT_BREAKER",
                details__contains="Emergency Hard Circuit Breaker",
            ).exists()
        )

        buy = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
        )
        self.assertFalse(buy.is_approved)
        self.assertEqual(buy.risk_code, CIRCUIT_BREAKER_TRIGGERED)

        sell = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="SELL",
            quantity=1,
            price=Decimal("100.00"),
        )
        self.assertTrue(sell.is_approved)
        forced_exit = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="SELL",
            quantity=1,
            price=Decimal("100.00"),
            is_liquidation=True,
        )
        self.assertTrue(forced_exit.is_approved)

        # Same-day recovery is a cooldown, not a re-arm.
        self._set_equity("100000.00")
        cooldown = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=self.today, log_alert=False
        )
        self.assertTrue(cooldown["triggered"])
        self.assertIn("cooldown", cooldown["reason"].lower())
        self.settings.refresh_from_db()
        self.assertTrue(self.settings.circuit_breaker_triggered)

        still_blocked = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
        )
        self.assertFalse(still_blocked.is_approved)
        self.assertEqual(still_blocked.risk_code, CIRCUIT_BREAKER_TRIGGERED)

        # A new calculation date with the drawdown clear re-arms the brake.
        rearmed = RiskGuardrailService.check_circuit_breaker(
            self.portfolio,
            calculation_date=self.today + timedelta(days=1),
            log_alert=False,
        )
        self.assertFalse(rearmed["triggered"])
        self.settings.refresh_from_db()
        self.assertFalse(self.settings.circuit_breaker_triggered)

        allowed_again = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
        )
        self.assertTrue(allowed_again.is_approved, allowed_again.rejection_reason)

    def test_missing_baseline_fails_closed_and_never_silently_skips(self):
        # No PerformanceMetric row exists for this live account.
        result = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=self.today, log_alert=True
        )

        self.assertTrue(result["triggered"])
        self.assertTrue(result["baseline_missing"])
        self.assertEqual(result["baseline_value"], Decimal("0.00"))
        self.assertIn("baseline unavailable", result["reason"].lower())

        self.settings.refresh_from_db()
        self.assertTrue(self.settings.circuit_breaker_triggered)
        self.assertTrue(
            AutomationLog.objects.filter(
                action="CIRCUIT_BREAKER",
                status="ERROR",
                details__contains="baseline unavailable",
            ).exists()
        )

        blocked = RiskGuardrailService.validate_order(
            portfolio=self.portfolio,
            stock=self.stock,
            order_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
        )
        self.assertFalse(blocked.is_approved)
        self.assertEqual(blocked.risk_code, CIRCUIT_BREAKER_TRIGGERED)

        # Even after a baseline is written later the same day, the breaker
        # stays in cooldown until a new calculation date.
        PerformanceMetric.record_daily(self.portfolio, self.yesterday)
        same_day = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=self.today, log_alert=False
        )
        self.assertTrue(same_day["triggered"])
        self.assertIn("cooldown", same_day["reason"].lower())

        self._set_equity("99000.00")
        next_day = RiskGuardrailService.check_circuit_breaker(
            self.portfolio,
            calculation_date=self.today + timedelta(days=1),
            log_alert=False,
        )
        self.assertFalse(next_day["triggered"])
        self.settings.refresh_from_db()
        self.assertFalse(self.settings.circuit_breaker_triggered)

    def test_autotrader_breaker_path_also_fails_closed_without_a_baseline(self):
        from trading.services.autotrader import AutoTraderService

        trader = AutoTraderService(portfolio=self.portfolio)
        trader.settings = self.settings
        trader.order_router = get_order_router(self.portfolio)

        result = trader.check_circuit_breaker(
            calculation_date=self.today, log_alert=False
        )

        self.assertTrue(result["triggered"])
        self.assertTrue(result["baseline_missing"])
        self.assertIn("baseline unavailable", result["reason"].lower())


class KillSwitchHardeningTests(_RiskSettingsMixin, TestCase):
    def setUp(self):
        self._init_risk_settings()
        self.portfolio = Portfolio.objects.create(
            name="Kill Switch Hardening",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=100,
            average_cost=Decimal("10.0000"),
            current_price=Decimal("10.0000"),
            current_value=Decimal("1000.00"),
        )

    def test_kill_switch_blocks_entry_but_allows_emergency_exit_then_rearms(self):
        RiskGuardrailService.trigger_kill_switch(
            reason="T4 kill-switch test", anomaly_type="TEST"
        )
        active, _reason = RiskGuardrailService.is_kill_switch_active()
        self.assertTrue(active)

        router = get_order_router(self.portfolio)
        with self.assertRaises(RiskViolationError) as blocked:
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("10.00"),
            )
        self.assertEqual(blocked.exception.risk_code, KILL_SWITCH_ACTIVE)

        liquidated = router.panic_liquidate_all(
            portfolio=self.portfolio, reason="Emergency exit while killed"
        )
        self.assertEqual(len(liquidated), 1)
        self.assertEqual(liquidated[0].status, "FILLED")
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("1000.00"))

        self.assertTrue(
            AutomationLog.objects.filter(action="KILL_SWITCH").exists()
        )
        self.assertTrue(
            AutomationLog.objects.filter(
                action="ORDER_EXEC",
                details__contains="[PANIC LIQUIDATION]",
            ).exists()
        )

        # Re-arm and prove a normal entry is accepted again.
        RiskGuardrailService.reset_kill_switch(cleared_by="T4 test")
        active, _reason = RiskGuardrailService.is_kill_switch_active()
        self.assertFalse(active)
        self.assertTrue(
            AutomationLog.objects.filter(
                action="KILL_SWITCH",
                status="SUCCESS",
                details__contains="RESET",
            ).exists()
        )

        trade = router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("10.00"),
        )
        self.assertEqual(trade.status, "FILLED")
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("1"))


class LiquidationQuoteFailureTests(_RiskSettingsMixin, TestCase):
    def setUp(self):
        self._init_risk_settings()
        self.portfolio = Portfolio.objects.create(
            name="Liquidation Quote Hardening",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.0000"),
            current_price=None,
            current_value=Decimal("0.00"),
        )

    def _verified_close(self, close="100.0000"):
        PriceData.objects.create(
            stock=self.stock,
            date=date(2023, 1, 3),
            open_price=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            adjusted_close=Decimal(close),
            volume=1_000_000,
            session_kind=PriceData.SESSION_UNKNOWN,
        )

    def test_missing_quote_uses_last_verified_close_with_an_explicit_reason(self):
        self._verified_close("100.0000")

        trades = get_order_router(self.portfolio).panic_liquidate_all(
            portfolio=self.portfolio, reason="missing quote fallback"
        )

        self.assertEqual(len(trades), 1)
        trade = trades[0]
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("100.0000"))
        self.assertIn("LIQUIDATION_PRICE_FALLBACK", trade.error_message)
        self.assertIn("last verified RTH close", trade.error_message)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("1000.00"))

    def test_stale_mark_uses_verified_close_instead_of_the_stale_price(self):
        self._verified_close("100.0000")
        Position.objects.filter(pk=self.position.pk).update(
            current_price=Decimal("200.0000"),
            current_value=Decimal("2000.00"),
            last_updated=timezone.now() - timedelta(days=10),
        )

        trades = get_order_router(self.portfolio).panic_liquidate_all(
            portfolio=self.portfolio, reason="stale quote fallback"
        )

        self.assertEqual(len(trades), 1)
        trade = trades[0]
        self.assertEqual(trade.filled_price, Decimal("100.0000"))
        self.assertIn("stale", trade.error_message.lower())
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))

    def test_no_quote_and_no_verified_close_fails_loudly_and_stays_open(self):
        trades = get_order_router(self.portfolio).panic_liquidate_all(
            portfolio=self.portfolio, reason="no quote at all"
        )

        self.assertEqual(trades, [])
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("10"))
        self.assertFalse(
            Trade.objects.filter(
                portfolio=self.portfolio, status="FILLED"
            ).exists()
        )
        self.assertTrue(
            AutomationLog.objects.filter(
                action="ERROR",
                status="ERROR",
                details__contains="[LIQUIDATION_FAILED]",
            ).exists()
        )
        self.assertTrue(
            AutomationLog.objects.filter(
                action="ORDER_EXEC",
                status="ERROR",
                details__contains="require operator action",
            ).exists()
        )


class _PartialExitExecutor:
    def __init__(self, steps):
        self.steps = list(steps)

    def update_trade_status(self, trade):
        status, filled_qty, price = self.steps.pop(0)
        trade.status = status
        trade.filled_quantity = Decimal(str(filled_qty))
        trade.filled_price = Decimal(str(price))
        trade.order_value = trade.filled_quantity * trade.filled_price
        trade.save(
            update_fields=[
                "status",
                "filled_quantity",
                "filled_price",
                "order_value",
            ]
        )
        return True


class PartialExitLifecycleTests(_RiskSettingsMixin, TestCase):
    def setUp(self):
        self._init_risk_settings(execution_mode="broker")
        self.portfolio = Portfolio.objects.create(
            name="Partial Exit Hardening",
            initial_cash=Decimal("0.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal("1000.00"),
        )

    def _trade(self):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="SUBMITTED",
            is_settled=False,
            external_order_id="partial-sell-1",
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

    def test_partial_exit_is_polled_and_full_fill_settles_only_once(self):
        trade = self._trade()
        executor = _PartialExitExecutor(
            [
                ("PARTIALLY_FILLED", 4, "100.00"),
                ("FILLED", 10, "100.00"),
            ]
        )

        self.assertEqual(self._evaluate(executor), [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertFalse(trade.is_settled)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("10"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("0.00"))

        settled = self._evaluate(executor)
        self.assertEqual([t.pk for t in settled], [trade.pk])
        trade.refresh_from_db()
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("0"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("1000.00"))

    def test_partial_exit_cancel_keeps_the_residual_position_and_cash(self):
        trade = self._trade()
        executor = _PartialExitExecutor(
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
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("6"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("400.00"))


class ManualLiquidationFailureSurfaceTests(_RiskSettingsMixin, AuthenticatedTestCase):
    def setUp(self):
        self._init_risk_settings()
        self.portfolio = Portfolio.objects.create(
            name="Manual Liquidation Failure",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.0000"),
            current_price=None,
            current_value=Decimal("0.00"),
        )

    def test_web_liquidation_is_not_a_false_success_when_no_price_exists(self):
        response = self.client.post(
            reverse("trading:liquidate_all_positions", args=[self.portfolio.id])
        )

        self.assertEqual(response.status_code, 500)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["failed_tickers"], ["QQQ"])
        self.assertIn("failed_tickers", payload)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, Decimal("10"))
