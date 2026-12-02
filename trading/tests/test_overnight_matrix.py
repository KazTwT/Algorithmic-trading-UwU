"""#188: guarded overnight policy matrix (mode x phase x sell fill x quote)."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.overnight_execution import OvernightExecutionService
from trading.services.overnight_policy import (
    CODE_DEFERRED_EXIT,
    CODE_STALE_QUOTE,
    CODE_WIDE_SPREAD,
    MODE_EXITS_ONLY,
    MODE_GUARDED,
    MODE_GUARDED_ENTRIES,
    MODE_OFF,
)

ET = timezone(timedelta(hours=-5))
MONDAY = date(2026, 12, 7)
PHASES = {
    "pre_entry": datetime(2026, 12, 7, 19, 59, tzinfo=ET),
    "entry": datetime(2026, 12, 7, 20, 5, tzinfo=ET),
    "maintenance": datetime(2026, 12, 7, 20, 30, tzinfo=ET),
    "closed": datetime(2026, 12, 7, 21, 0, tzinfo=ET),
}
MODE_VALUES = (MODE_OFF, MODE_EXITS_ONLY, MODE_GUARDED, MODE_GUARDED_ENTRIES)
SELL_STATES = ("filled", "working", "rejected")
BUY_QUOTES = ("good", "wide", "stale")


class MatrixRouter:
    def __init__(self, sell_state):
        self.calls = []
        self.sell_state = sell_state

    def route_order(self, **kwargs):
        self.calls.append(kwargs)
        action = kwargs["action"]
        if action == "SELL" and self.sell_state == "rejected":
            raise RuntimeError("broker rejected the funding sell")
        status = "FILLED"
        filled = kwargs.get("quantity", 0)
        if action == "SELL" and self.sell_state == "working":
            status = "SUBMITTED"
            filled = 0
        return SimpleNamespace(
            id=len(self.calls),
            source="manual",
            status=status,
            filled_quantity=filled,
        )


def _settings(mode):
    return SystemSettings(
        execution_mode="broker",
        overnight_execution_mode=mode,
        overnight_entry_tolerance_pct=Decimal("0.50"),
        overnight_exit_tolerance_pct=Decimal("2.00"),
        overnight_max_spread_bps=75,
        overnight_exit_max_spread_bps=300,
    )


class GuardedOvernightMatrixTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Overnight Matrix",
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
            "allocations": {self.tqqq: 0, self.bil: 1000},
            "equity": Decimal("100000.00"),
        }
        self.prices = {
            "TQQQ": (MONDAY, Decimal("50.00")),
            "BIL": (MONDAY, Decimal("100.00")),
        }

    def _provider(self, now, buy_quote):
        def fetch(ticker):
            if ticker == "TQQQ":
                return {
                    "bid": "50.00",
                    "ask": "50.10",
                    "bid_size": 1000,
                    "ask_size": 1000,
                    "timestamp": (now - timedelta(seconds=5)).isoformat(),
                }
            if buy_quote == "wide":
                bid, ask = "95.00", "105.00"  # far outside 75 bps
            else:
                bid, ask = "99.95", "100.05"
            stamp = now - timedelta(seconds=5)
            if buy_quote == "stale":
                stamp = now - timedelta(minutes=10)
            return {
                "bid": bid,
                "ask": ask,
                "bid_size": 1000,
                "ask_size": 1000,
                "timestamp": stamp.isoformat(),
            }

        return fetch

    def _run(self, mode, phase, sell_state, buy_quote):
        now = PHASES[phase]
        router = MatrixRouter(sell_state)
        service = OvernightExecutionService(
            self.portfolio,
            settings=_settings(mode),
            now=now,
            quote_provider=self._provider(now, buy_quote),
            router=router,
        )
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            result = service.execute(self.plan, prices=self.prices)
        return router, result

    def test_mode_phase_sell_and_quote_matrix(self):
        for mode, phase, sell_state, buy_quote in product(
            MODE_VALUES, PHASES, SELL_STATES, BUY_QUOTES
        ):
            with self.subTest(
                mode=mode, phase=phase, sell=sell_state, quote=buy_quote
            ):
                router, result = self._run(mode, phase, sell_state, buy_quote)
                actions = [call["action"] for call in router.calls]
                codes = {
                    (item["action"], item["code"]) for item in result["skipped"]
                }

                if mode == MODE_OFF or phase != "entry":
                    self.assertEqual(actions, [], result)
                    self.assertEqual(result["executed"], [], result)
                    continue

                if mode == MODE_GUARDED_ENTRIES:
                    self.assertEqual(actions, [], result)
                    self.assertIn(("SELL", CODE_DEFERRED_EXIT), codes)
                    self.assertIn(("BUY", "SELL_LEG_FAILED"), codes)
                    continue

                if mode == MODE_EXITS_ONLY:
                    self.assertEqual(actions, ["SELL"], result)
                    if sell_state == "rejected":
                        self.assertEqual(result["executed"], [], result)
                    else:
                        self.assertEqual(
                            [item["action"] for item in result["executed"]],
                            ["SELL"],
                        )
                    self.assertFalse(
                        any(item["action"] == "BUY" for item in result["executed"])
                    )
                    continue

                # guarded
                self.assertEqual(actions[0], "SELL", result)
                if sell_state == "rejected":
                    self.assertEqual(actions, ["SELL"], result)
                    self.assertEqual(result["executed"], [], result)
                    self.assertIn(("BUY", "SELL_LEG_FAILED"), codes)
                elif sell_state == "working":
                    self.assertEqual(actions, ["SELL"], result)
                    self.assertIn(("BUY", "SELL_NOT_FILLED"), codes)
                else:
                    if buy_quote == "good":
                        self.assertEqual(actions, ["SELL", "BUY"], result)
                        self.assertEqual(
                            [item["action"] for item in result["executed"]],
                            ["SELL", "BUY"],
                        )
                    else:
                        self.assertEqual(actions, ["SELL"], result)
                        expected = (
                            CODE_WIDE_SPREAD
                            if buy_quote == "wide"
                            else CODE_STALE_QUOTE
                        )
                        self.assertIn(("BUY", expected), codes)
