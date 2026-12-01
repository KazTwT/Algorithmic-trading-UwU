"""Realized execution-quality (slippage) tests.

Every test uses a synthetic venue/executor or a directly persisted ledger row.
No broker network call is made.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade, TradeFill
from trading.models import AutomationLog, PriceData, Stock, SystemSettings
from trading.services.execution_quality import (
    SESSION_OVERNIGHT,
    SESSION_REGULAR,
    SOURCE_DECISION,
    SOURCE_SUBMIT,
    SOURCE_UNKNOWN,
    aggregate_execution_quality,
    measure_execution_quality,
    signed_slippage_bps,
)

ET = timezone(timedelta(hours=-5))
BPS = Decimal("0.0001")


def _bps(value: str) -> Decimal:
    return Decimal(value).quantize(BPS, rounding=ROUND_HALF_UP)


class ExecutionQualityMathTests(TestCase):
    def test_buy_above_reference_is_positive_cost(self):
        quality = measure_execution_quality(
            action="BUY",
            fill_price=Decimal("100.50"),
            decision_reference=Decimal("100.00"),
        )
        self.assertEqual(quality.slippage_bps, Decimal("50.0000"))
        self.assertEqual(quality.slippage_source, SOURCE_DECISION)
        self.assertGreater(quality.slippage_bps, Decimal("0"))

    def test_sell_below_reference_is_positive_cost(self):
        quality = measure_execution_quality(
            action="SELL",
            fill_price=Decimal("99.50"),
            decision_reference=Decimal("100.00"),
        )
        self.assertEqual(quality.slippage_bps, Decimal("50.0000"))
        self.assertGreater(quality.slippage_bps, Decimal("0"))

    def test_buy_below_reference_is_a_negative_cost_credit(self):
        value = signed_slippage_bps(Decimal("100.00"), Decimal("99.50"), "BUY")
        self.assertEqual(value, Decimal("-50.0000"))

    def test_submit_reference_is_a_labelled_fallback(self):
        quality = measure_execution_quality(
            action="BUY",
            fill_price=Decimal("100.20"),
            submit_reference=Decimal("100.00"),
        )
        self.assertEqual(quality.slippage_bps, Decimal("20.0000"))
        self.assertEqual(quality.slippage_source, SOURCE_SUBMIT)


class ExecutionQualityPersistenceTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.slippage_alert_cap_bps = 25
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Execution Quality Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
        )
        self.qqq = Stock.objects.create(ticker="QQQ", name="QQQ")
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.bil = Stock.objects.create(ticker="BIL", name="BIL")

    def _filled_trade(
        self,
        *,
        stock=None,
        action="BUY",
        filled_price="100.50",
        decision_reference="100.00",
        submit_reference="100.20",
        is_overnight=False,
        status="FILLED",
    ):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock or self.qqq,
            trade_type=action,
            order_type="LIMIT",
            quantity=100,
            filled_quantity=100,
            price=Decimal(filled_price),
            limit_price=Decimal(submit_reference) if submit_reference else None,
            filled_price=Decimal(filled_price),
            status=status,
            is_settled=True,
            is_overnight=is_overnight,
            decision_reference_price=(
                Decimal(decision_reference) if decision_reference else None
            ),
            decision_reference_source="rth_close" if decision_reference else "",
            submit_reference_price=(
                Decimal(submit_reference) if submit_reference else None
            ),
        )
        trade.refresh_from_db()
        return trade

    def test_missing_reference_is_unknown_never_zero(self):
        trade = self._filled_trade(decision_reference=None, submit_reference=None)

        self.assertIsNone(trade.slippage_bps)
        self.assertEqual(trade.slippage_source, SOURCE_UNKNOWN)
        self.assertEqual(trade.slippage_session, SESSION_REGULAR)
        self.assertNotEqual(trade.slippage_bps, Decimal("0"))

    def test_partial_fills_use_the_quantity_weighted_average(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=100,
            filled_quantity=60,
            price=Decimal("100.20"),
            limit_price=Decimal("100.20"),
            filled_price=None,
            status="PARTIALLY_FILLED",
            is_settled=True,
            decision_reference_price=Decimal("100.00"),
            decision_reference_source="rth_close",
            submit_reference_price=Decimal("100.20"),
        )
        TradeFill.objects.create(
            trade=trade,
            timestamp=datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc),
            fill_price=Decimal("100.20"),
            fill_quantity=40,
        )
        TradeFill.objects.create(
            trade=trade,
            timestamp=datetime(2026, 12, 1, 9, 31, tzinfo=timezone.utc),
            fill_price=Decimal("100.30"),
            fill_quantity=20,
        )

        trade.refresh_from_db()
        expected_average = (
            Decimal("100.20") * 40 + Decimal("100.30") * 20
        ) / Decimal(60)
        expected_bps = _bps(
            (expected_average - Decimal("100.00")) / Decimal("100.00") * Decimal("10000")
        )
        self.assertEqual(trade.slippage_bps, expected_bps)
        self.assertEqual(trade.slippage_source, SOURCE_DECISION)

    def test_cap_breach_logs_an_alert(self):
        self._filled_trade(filled_price="100.50", decision_reference="100.00")

        breach = AutomationLog.objects.filter(
            status="WARNING", details__contains="SLIPPAGE CAP BREACH"
        )
        self.assertEqual(breach.count(), 1)
        self.assertIn("QQQ", breach.first().details)
        self.assertIn("50.0000 bps", breach.first().details)

    def test_configurable_cap_can_silence_an_alert(self):
        self.settings.slippage_alert_cap_bps = 100
        self.settings.save()

        self._filled_trade(filled_price="100.50", decision_reference="100.00")

        self.assertFalse(
            AutomationLog.objects.filter(details__contains="SLIPPAGE CAP BREACH").exists()
        )

    def test_aggregate_report_counts_unknown_and_groups_by_ticker_and_session(self):
        self._filled_trade(
            stock=self.tqqq, filled_price="100.10", decision_reference="100.00"
        )
        self._filled_trade(
            stock=self.tqqq, filled_price="100.30", decision_reference="100.00"
        )
        self._filled_trade(
            stock=self.bil,
            action="SELL",
            filled_price="99.90",
            decision_reference="100.00",
            is_overnight=True,
        )
        self._filled_trade(stock=self.qqq, decision_reference=None, submit_reference=None)

        report = aggregate_execution_quality(settings_obj=self.settings)
        overall = report["overall"]

        self.assertEqual(overall["count"], 3)
        self.assertEqual(overall["unknown"], 1)
        self.assertEqual(overall["mean_bps"], Decimal("16.6667"))
        self.assertEqual(overall["median_bps"], Decimal("10.0000"))
        self.assertEqual(overall["p95_bps"], Decimal("30.0000"))
        self.assertEqual(overall["breaches"], 1)

        self.assertEqual(report["by_ticker"]["TQQQ"]["count"], 2)
        self.assertEqual(report["by_ticker"]["BIL"]["count"], 1)
        self.assertEqual(report["by_session"][SESSION_REGULAR]["count"], 2)
        self.assertEqual(report["by_session"][SESSION_REGULAR]["unknown"], 1)
        self.assertEqual(report["by_session"][SESSION_OVERNIGHT]["count"], 1)
        self.assertEqual(report["by_ticker_session"]["TQQQ|regular"]["count"], 2)

    def test_report_command_emits_machine_readable_json(self):
        self._filled_trade(
            stock=self.tqqq, filled_price="100.10", decision_reference="100.00"
        )

        output = StringIO()
        call_command("execution_quality_report", "--json", stdout=output)
        payload = json.loads(output.getvalue())

        self.assertEqual(payload["overall"]["count"], 1)
        self.assertEqual(payload["overall"]["mean_bps"], "10.0000")
        self.assertEqual(payload["by_ticker"]["TQQQ"]["median_bps"], "10.0000")


class FakeVenue:
    """A synthetic broker that reports an average fill per leg."""

    supports_extended_hours = True

    def __init__(self, slippage: Decimal = Decimal("0.25")):
        self.slippage = slippage
        self.calls = []

    def place_advanced_order(self, portfolio, stock, action, **kwargs):
        self.calls.append({"stock": stock.ticker, "action": action, **kwargs})
        price = Decimal(str(kwargs.get("price") or "100.00"))
        fill = price + self.slippage if action == "BUY" else price - self.slippage
        quantity = int(kwargs.get("quantity") or 1)
        return Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type=action,
            order_type=kwargs.get("order_type", "LIMIT"),
            quantity=quantity,
            filled_quantity=quantity,
            price=price,
            limit_price=price if kwargs.get("order_type") == "LIMIT" else None,
            filled_price=fill,
            status="FILLED",
            filled_at=datetime.now(tz=timezone.utc),
            is_settled=False,
            is_overnight=bool(kwargs.get("extended_hours")),
            external_order_id=f"fake-{len(self.calls)}",
        )

    def update_trade_status(self, trade):
        return True

    def cancel_order(self, order_id, portfolio=None):
        return True


class RouterAndOvernightExecutionTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.overnight_execution_mode = "guarded"
        self.settings.slippage_alert_cap_bps = 25
        self.settings.overnight_entry_tolerance_pct = Decimal("0.50")
        self.settings.overnight_exit_tolerance_pct = Decimal("2.00")
        self.settings.overnight_max_spread_bps = 75
        self.settings.overnight_exit_max_spread_bps = 300
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Venue Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("100000.00"),
        )
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.bil = Stock.objects.create(ticker="BIL", name="BIL")
        for stock, close in ((self.tqqq, "50.00"), (self.bil, "100.00")):
            PriceData.objects.create(
                stock=stock,
                date=date(2026, 12, 7),
                open_price=Decimal(close),
                high=Decimal(close),
                low=Decimal(close),
                close=Decimal(close),
                volume=1000,
            )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )

    def test_rth_router_records_the_decision_close(self):
        from trading.services.order_router import get_order_router

        venue = FakeVenue(slippage=Decimal("0.10"))
        router = get_order_router(self.portfolio)
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=venue,
            ),
        ):
            result = router.rebalance(
                {self.tqqq: 0},
                portfolio=self.portfolio,
                strategy_context="v10",
                decision_references={"TQQQ": Decimal("50.00")},
            )

        self.assertEqual(len(result["sells"]), 1)
        trade = Trade.objects.get(pk=result["sells"][0].pk)
        self.assertEqual(trade.decision_reference_price, Decimal("50.0000"))
        self.assertEqual(trade.decision_reference_source, "rth_close")
        self.assertEqual(trade.submit_reference_price, Decimal("50.0000"))
        self.assertEqual(trade.slippage_session, SESSION_REGULAR)
        # Sell filled 0.10 below the 50.00 decision close = 20 bps cost.
        self.assertEqual(trade.decision_slippage_bps, Decimal("20.0000"))
        self.assertEqual(trade.slippage_source, SOURCE_DECISION)

    def test_overnight_fill_is_measured_and_tagged(self):
        from trading.services.overnight_execution import OvernightExecutionService

        now = datetime(2026, 12, 7, 20, 5, tzinfo=ET)
        plan = {
            "ready": True,
            "as_of": date(2026, 12, 7),
            "regime": "CALM",
            "allocations": {self.tqqq: 0, self.bil: 40},
            "targets": [],
            "equity": Decimal("100000.00"),
        }
        prices = {
            "TQQQ": (date(2026, 12, 7), Decimal("50.00")),
            "BIL": (date(2026, 12, 7), Decimal("100.00")),
        }

        def quote(ticker):
            if ticker == "TQQQ":
                bid, ask = "49.90", "50.00"
            else:
                bid, ask = "99.95", "100.05"
            return {
                "bid": bid,
                "ask": ask,
                "bid_size": 1000,
                "ask_size": 1000,
                "timestamp": (now - timedelta(seconds=3)).isoformat(),
            }

        venue = FakeVenue(slippage=Decimal("0.10"))
        service = OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=now,
            quote_provider=quote,
        )
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=venue,
            ),
        ):
            result = service.execute(plan, prices=prices)

        self.assertTrue(result["success"], result)
        self.assertEqual([call["action"] for call in venue.calls], ["SELL", "BUY"])
        for leg in result["executed"]:
            trade = Trade.objects.get(pk=leg["trade_id"])
            self.assertTrue(trade.is_overnight)
            self.assertEqual(trade.slippage_session, SESSION_OVERNIGHT)
            self.assertIsNotNone(trade.slippage_bps)
            self.assertEqual(trade.slippage_source, SOURCE_DECISION)

        sell = Trade.objects.get(pk=result["executed"][0]["trade_id"])
        self.assertEqual(sell.decision_reference_price, Decimal("50.0000"))
        self.assertEqual(sell.submit_reference_price, Decimal("49.9000"))
        # Sell limit 49.90, filled 49.80, decision close 50.00 -> 40 bps.
        self.assertEqual(sell.decision_slippage_bps, Decimal("40.0000"))
        self.assertGreater(sell.submit_slippage_bps, Decimal("0"))
