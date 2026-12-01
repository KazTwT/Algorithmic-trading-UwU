"""Execution-level tests for the guarded 23/5 path.

These use a synthetic plan, synthetic quotes, and a recording router.  They do
not touch a broker: the point is to prove that the service only emits bounded
limit orders, never a bracket/market order, and that a failed sell leg cannot
fund an overnight buy.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.overnight_execution import (
    OvernightExecutionService,
    quote_from_broker_payload,
)

ET = timezone(timedelta(hours=-5))
MONDAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 20, 5, tzinfo=ET)


class RecordingRouter:
    def __init__(self, fail_tickers=(), none_tickers=()):
        self.calls = []
        self.cancelled = []
        self.fail_tickers = set(fail_tickers)
        self.none_tickers = set(none_tickers)

    def route_order(self, **kwargs):
        self.calls.append(kwargs)
        ticker = kwargs["stock"].ticker
        if ticker in self.fail_tickers:
            raise RuntimeError("broker rejected the order")
        if ticker in self.none_tickers:
            return None
        return SimpleNamespace(id=len(self.calls), source="manual")

    def cancel_order(self, trade_id, reason=""):
        self.cancelled.append((trade_id, reason))
        return True


def _settings(mode="guarded"):
    return SystemSettings(
        execution_mode="broker",
        overnight_execution_mode=mode,
        overnight_entry_tolerance_pct=Decimal("0.50"),
        overnight_exit_tolerance_pct=Decimal("2.00"),
        overnight_max_spread_bps=75,
        overnight_exit_max_spread_bps=300,
    )


def _quote_payload(bid="100.00", ask="100.10", size=1000):
    return {
        "bid": bid,
        "ask": ask,
        "bid_size": size,
        "ask_size": size,
        "timestamp": (NOW - timedelta(seconds=5)).isoformat(),
    }


class OvernightExecutionTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Overnight Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("100000.00"),
        )
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.bil = Stock.objects.create(ticker="BIL", name="BIL")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )
        self.plan = {
            "ready": True,
            "as_of": MONDAY,
            "regime": "CALM",
            "holdings": "BIL 100%",
            "allocations": {self.tqqq: 0, self.bil: 1000},
            "targets": [],
            "equity": Decimal("100000.00"),
            "notes": (),
        }
        self.prices = {
            "TQQQ": (MONDAY, Decimal("50.00")),
            "BIL": (MONDAY, Decimal("100.00")),
        }

    def _quotes(self, ticker):
        if ticker == "TQQQ":
            return _quote_payload(bid="49.90", ask="50.00")
        return _quote_payload(bid="99.95", ask="100.05")

    def _service(self, router=None, mode="guarded", **kwargs):
        return OvernightExecutionService(
            self.portfolio,
            settings=_settings(mode),
            now=kwargs.pop("now", NOW),
            quote_provider=kwargs.pop("quote_provider", self._quotes),
            router=router or RecordingRouter(),
            **kwargs,
        )

    def test_guarded_plan_emits_limit_only_extended_hours_orders(self):
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertTrue(result["success"])
        self.assertEqual([call["action"] for call in router.calls], ["SELL", "BUY"])
        for call in router.calls:
            self.assertEqual(call["order_type"], "LIMIT")
            self.assertTrue(call["extended_hours"])
            self.assertEqual(call["time_in_force"], "DAY")
            self.assertIsNotNone(call["limit_price"])
            self.assertNotIn("take_profit_price", call)

    def test_exits_only_never_submits_the_buy_leg(self):
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router, mode="exits_only").execute(
                self.plan, prices=self.prices
            )

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        self.assertEqual(result["executed"][0]["action"], "SELL")

    def test_failed_sell_leg_blocks_the_buy_leg(self):
        router = RecordingRouter(fail_tickers={"TQQQ"})
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        codes = {(item["action"], item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", "TQQQ", "ROUTER_REJECTED"), codes)
        self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)

    def test_router_returning_none_is_not_treated_as_a_fill(self):
        router = RecordingRouter(none_tickers={"TQQQ"})
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        codes = {(item["action"], item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", "TQQQ", "ROUTER_RETURNED_NONE"), codes)
        self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)

    def test_paper_mode_is_a_dry_run(self):
        self.portfolio.broker_is_paper = True
        self.portfolio.save(update_fields=["broker_is_paper"])
        settings = _settings()
        settings.execution_mode = "paper"
        router = RecordingRouter()
        service = OvernightExecutionService(
            self.portfolio,
            settings=settings,
            now=NOW,
            quote_provider=self._quotes,
            router=router,
        )
        result = service.execute(self.plan, prices=self.prices)
        self.assertEqual(router.calls, [])
        self.assertEqual(result["code"], "DRY_RUN")

    def test_stale_verified_close_is_refused(self):
        self.prices["TQQQ"] = (date(2026, 12, 4), Decimal("50.00"))
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)
        self.assertEqual(router.calls, [])
        codes = {(item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("TQQQ", "STALE_VERIFIED_CLOSE"), codes)

    def test_cutoff_cancels_only_overnight_orders(self):
        overnight = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        regular = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=False,
        )
        router = RecordingRouter()
        service = self._service(
            router, now=datetime(2026, 12, 7, 20, 31, tzinfo=ET)
        )
        result = service.maintain()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual([item[0] for item in router.cancelled], [overnight.id])
        regular.refresh_from_db()
        self.assertEqual(regular.status, "SUBMITTED")

    def test_turning_the_mode_off_cancels_an_existing_night_order(self):
        overnight = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="ACCEPTED",
            is_overnight=True,
        )
        router = RecordingRouter()
        service = self._service(router, mode="off")
        result = service.maintain()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual([item[0] for item in router.cancelled], [overnight.id])

    def test_quote_payload_requires_two_sides_and_timestamp(self):
        self.assertIsNone(quote_from_broker_payload({"bid": "1.00"}))
        self.assertIsNone(
            quote_from_broker_payload(
                {"bid": "1.00", "ask": "1.01", "bid_size": 1, "ask_size": 1}
            )
        )
        parsed = quote_from_broker_payload(_quote_payload())
        self.assertEqual(parsed.bid, Decimal("100.00"))
        self.assertEqual(parsed.ask, Decimal("100.10"))
