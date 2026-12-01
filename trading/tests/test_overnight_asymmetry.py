"""Synthetic tests for the asymmetric ``guarded_entries`` 23/5 mode.

The policy is split by leg:

* a BUY is an entry and keeps the existing 0.50 % / 75 bps entry guard;
* a rotation SELL is deferred to the 09:30 open (never sold into a night dip);
* a RISK_OFF SELL keeps the wide 2.00 % / 300 bps exit budget.

Nothing here touches a real broker.  Quotes and plans are synthetic.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.overnight_execution import OvernightExecutionService
from trading.services.overnight_policy import (
    CODE_BRACKET,
    CODE_DEFERRED_EXIT,
    CODE_DISABLED,
    CODE_EXITS_ONLY,
    CODE_OK,
    CODE_PRICE_OUTSIDE,
    MODE_EXITS_ONLY,
    MODE_GUARDED,
    MODE_GUARDED_ENTRIES,
    MODE_OFF,
    OVERNIGHT_MODES,
    OvernightConfig,
    OvernightQuote,
    assess_order,
    overnight_window_state,
    resolve_config,
)

ET = timezone(timedelta(hours=-5))
MONDAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 20, 10, tzinfo=ET)

GUARDED = OvernightConfig(mode=MODE_GUARDED)
GUARDED_ENTRIES = OvernightConfig(mode=MODE_GUARDED_ENTRIES)
EXITS_ONLY = OvernightConfig(mode=MODE_EXITS_ONLY)


def quote(*, bid="100.00", ask="100.10", as_of=None):
    return OvernightQuote(
        bid=Decimal(str(bid)),
        ask=Decimal(str(ask)),
        bid_size=1000,
        ask_size=1000,
        as_of=as_of or (NOW - timedelta(seconds=5)),
    )


class GuardedEntriesModeTests(SimpleTestCase):
    def test_mode_is_registered_and_predicates_are_correct(self):
        self.assertIn(MODE_GUARDED_ENTRIES, OVERNIGHT_MODES)
        cfg = OvernightConfig(mode=MODE_GUARDED_ENTRIES)
        self.assertTrue(cfg.enabled)
        self.assertTrue(cfg.allows_entries)
        self.assertTrue(cfg.defers_rotation_sells)
        self.assertTrue(cfg.allows_risk_exits)
        self.assertEqual(
            resolve_config(
                SimpleNamespace(overnight_execution_mode="guarded_entries")
            ).mode,
            MODE_GUARDED_ENTRIES,
        )

        # The old modes keep their original predicates.
        self.assertFalse(OvernightConfig(mode=MODE_GUARDED).defers_rotation_sells)
        self.assertFalse(OvernightConfig().enabled)
        self.assertFalse(OvernightConfig(mode=MODE_EXITS_ONLY).allows_entries)

    def _window(self, config=GUARDED_ENTRIES):
        return overnight_window_state(NOW, config=config)

    def assess(self, **overrides):
        params = dict(
            action="BUY",
            quantity=100,
            last_rth_close=Decimal("100.00"),
            quote=quote(),
            now=NOW,
            config=GUARDED_ENTRIES,
            window=self._window(),
            close_proven=True,
            is_risk_exit=False,
        )
        params.update(overrides)
        return assess_order(**params)

    def test_buy_at_plus_030_pct_is_allowed(self):
        decision = self.assess(
            quote=quote(bid="100.20", ask="100.30"),
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, CODE_OK)
        self.assertEqual(decision.limit_price, Decimal("100.30"))
        self.assertEqual(decision.order_type, "LIMIT")
        self.assertTrue(decision.extended_hours)

    def test_buy_still_refuses_a_chase(self):
        decision = self.assess(quote=quote(bid="100.90", ask="101.00"))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_rotation_sell_is_deferred_even_with_a_perfect_quote(self):
        decision = self.assess(
            action="SELL",
            quote=quote(bid="100.01", ask="100.02"),
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_DEFERRED_EXIT)
        self.assertIsNone(decision.limit_price)

    def test_risk_off_sell_still_uses_the_wide_exit_budget(self):
        decision = self.assess(
            action="SELL",
            is_risk_exit=True,
            quote=quote(bid="98.50", ask="98.60"),
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, CODE_OK)
        self.assertEqual(decision.limit_price, Decimal("98.50"))

    def test_bracket_is_still_prohibited(self):
        decision = self.assess(wants_bracket=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_BRACKET)


class GuardedSellFloorTests(SimpleTestCase):
    def _window(self, config=GUARDED):
        return overnight_window_state(NOW, config=config)

    def assess(self, **overrides):
        params = dict(
            action="SELL",
            quantity=100,
            last_rth_close=Decimal("100.00"),
            quote=quote(bid="100.10", ask="100.20"),
            now=NOW,
            config=GUARDED,
            window=self._window(),
            close_proven=True,
            is_risk_exit=False,
        )
        params.update(overrides)
        return assess_order(**params)

    def test_guarded_rotation_sell_below_the_close_is_refused(self):
        decision = self.assess(quote=quote(bid="99.70", ask="99.80"))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_guarded_rotation_sell_above_the_close_is_allowed(self):
        decision = self.assess(quote=quote(bid="100.10", ask="100.20"))
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, CODE_OK)
        self.assertEqual(decision.limit_price, Decimal("100.10"))

    def test_guarded_risk_exit_keeps_two_percent_and_300_bps(self):
        # -1.5 % and a 101 bps spread: both are outside the normal sell gate
        # but inside the risk-exit budget.
        decision = self.assess(
            is_risk_exit=True,
            quote=quote(bid="98.00", ask="99.00"),
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.limit_price, Decimal("98.00"))


class ExistingModeBehaviourTests(SimpleTestCase):
    def _window(self, config):
        return overnight_window_state(NOW, config=config)

    def assess(self, config, **overrides):
        params = dict(
            action="SELL",
            quantity=100,
            last_rth_close=Decimal("100.00"),
            quote=quote(bid="99.75", ask="99.85"),
            now=NOW,
            config=config,
            window=self._window(config),
            close_proven=True,
            is_risk_exit=False,
        )
        params.update(overrides)
        return assess_order(**params)

    def test_off_refuses_everything(self):
        decision = self.assess(OvernightConfig(mode=MODE_OFF))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_DISABLED)

    def test_exits_only_keeps_its_original_half_percent_floor(self):
        buy = self.assess(EXITS_ONLY, action="BUY")
        self.assertFalse(buy.allowed)
        self.assertEqual(buy.code, CODE_EXITS_ONLY)

        # 0.25 % below the close was allowed under the old 0.50 % floor and
        # must remain allowed: only `guarded` got the tighter 0.0 % floor.
        sell = self.assess(EXITS_ONLY)
        self.assertTrue(sell.allowed)
        self.assertEqual(sell.code, CODE_OK)


class _RecordingRouter:
    def __init__(self):
        self.calls = []
        self.cancelled = []

    def route_order(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(id=len(self.calls), source="manual")

    def cancel_order(self, trade_id, reason=""):
        self.cancelled.append((trade_id, reason))
        return True


class GuardedEntriesExecutionTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.overnight_execution_mode = MODE_GUARDED_ENTRIES
        self.settings.overnight_entry_tolerance_pct = Decimal("0.50")
        self.settings.overnight_exit_tolerance_pct = Decimal("2.00")
        self.settings.overnight_max_spread_bps = 75
        self.settings.overnight_exit_max_spread_bps = 300
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Asymmetry Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("100000.00"),
        )
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.qqq = Stock.objects.create(ticker="QQQ", name="QQQ")
        self.as_of = date(2026, 12, 4)
        self.prices = {
            "TQQQ": (self.as_of, Decimal("50.00")),
            "QQQ": (self.as_of, Decimal("300.00")),
        }
        self.router = _RecordingRouter()

    def payload(self, bid, ask):
        return {
            "bid": str(bid),
            "ask": str(ask),
            "bid_size": 1000,
            "ask_size": 1000,
            "timestamp": (NOW - timedelta(seconds=2)).isoformat(),
        }

    def service(self, now=None):
        return OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=now or NOW,
            quote_provider=lambda ticker: (
                self.payload("50.00", "50.10")
                if ticker == "TQQQ"
                else self.payload("300.00", "300.10")
            ),
            router=self.router,
        )

    def test_deferred_rotation_sell_never_reaches_the_router(self):
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )
        plan = {
            "ready": True,
            "as_of": self.as_of,
            "regime": "CALM",
            "allocations": {self.tqqq: 0, self.qqq: 30},
        }
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            result = self.service().execute(plan, prices=self.prices)

        self.assertEqual(self.router.calls, [], result)
        codes = {(item["action"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", CODE_DEFERRED_EXIT), codes)
        self.assertIn(("BUY", "SELL_LEG_FAILED"), codes)

        # 20:30 reconcile has nothing of ours to cancel, and the window is
        # re-armed for the next regular session rather than left in "entry".
        after = self.service(now=datetime(2026, 12, 7, 20, 31, tzinfo=ET))
        self.assertEqual(after.maintain()["cancelled"], 0)
        self.assertEqual(after.window.phase, "after_entry")
        self.assertTrue(after.window.cancel_open_orders)
        next_morning = overnight_window_state(
            datetime(2026, 12, 8, 9, 30, tzinfo=ET), config=GUARDED_ENTRIES
        )
        self.assertNotEqual(next_morning.phase, "entry")

    def test_guarded_entries_still_routes_a_standalone_buy(self):
        plan = {
            "ready": True,
            "as_of": self.as_of,
            "regime": "CALM",
            "allocations": {self.qqq: 30},
        }
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            result = self.service().execute(plan, prices=self.prices)

        self.assertEqual(len(self.router.calls), 1, result)
        call = self.router.calls[0]
        self.assertEqual(call["action"], "BUY")
        self.assertEqual(call["order_type"], "LIMIT")
        self.assertTrue(call["extended_hours"])
        self.assertLessEqual(call["limit_price"], Decimal("300.00") * Decimal("1.005"))

    def test_risk_off_sell_is_routed_with_the_wide_cap(self):
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )
        plan = {
            "ready": True,
            "as_of": self.as_of,
            "regime": "RISK_OFF",
            "allocations": {self.tqqq: 0},
        }
        service = OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=NOW,
            quote_provider=lambda ticker: self.payload("49.25", "49.35"),
            router=self.router,
        )
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            result = service.execute(plan, prices=self.prices)

        self.assertEqual(len(self.router.calls), 1, result)
        call = self.router.calls[0]
        self.assertEqual(call["action"], "SELL")
        self.assertEqual(call["limit_price"], Decimal("49.25"))
        self.assertTrue(call["extended_hours"])
