"""23/5 overnight-market regression tests for Strategy V10.1.

There is no historical 23/5 data yet, so these tests build synthetic bars and
quotes that model the sessions defined by the 2026 exchange filings:

* the Day Session (04:00-20:00 ET) with its 16:00 official close,
* the 20:00-21:00 maintenance pause,
* the Night Session (21:00-04:00 ET), whose trade date is the next business day,
* the 20:00 ET Alpaca/BOATS overnight book used for guarded execution.

The tests are intentionally adversarial: every new-era bar that cannot prove an
RTH close must stop the strategy, and every night order must be a bounded limit
order or nothing at all.
"""

from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import PriceData, Stock, SystemSettings
from trading.services.engine_v10 import V10Engine
from trading.services.market_calendar import get_market_close_minute, is_market_holiday
from trading.services.overnight_execution import (
    OvernightExecutionService,
    quote_from_broker_payload,
)
from trading.services.overnight_policy import (
    CODE_BRACKET,
    CODE_DISABLED,
    CODE_EXITS_ONLY,
    CODE_NO_QUOTE,
    CODE_OK,
    CODE_OUTSIDE_WINDOW,
    CODE_PRICE_OUTSIDE,
    CODE_STALE_QUOTE,
    CODE_THIN_BOOK,
    CODE_UNVERIFIED_CLOSE,
    CODE_WIDE_SPREAD,
    MODE_EXITS_ONLY,
    MODE_GUARDED,
    MODE_OFF,
    OVERNIGHT_ERA_START,
    OvernightConfig,
    OvernightQuote,
    assess_order,
    overnight_window_state,
    resolve_config,
    rth_close_problem,
    rth_close_is_proven,
)
from trading.services.order_router import RiskViolationError, get_order_router

EST = dt_timezone(timedelta(hours=-5))
EDT = dt_timezone(timedelta(hours=-4))


def _et(year, month, day, hour, minute=0, tz=EST):
    return datetime(year, month, day, hour, minute, tzinfo=tz)


class OvernightWindowTests(SimpleTestCase):
    """The guarded window is 20:00-20:30 ET before a business day."""

    def test_monday_evening_window(self):
        window = overnight_window_state(
            _et(2026, 12, 7, 20, 0), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertEqual(window.phase, "entry")
        self.assertTrue(window.entry_open)
        self.assertEqual(window.trading_day, date(2026, 12, 8))

    def test_window_is_half_open_at_2030(self):
        before = overnight_window_state(
            _et(2026, 12, 7, 20, 29), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        at_cutoff = overnight_window_state(
            _et(2026, 12, 7, 20, 30), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertTrue(before.entry_open)
        self.assertEqual(at_cutoff.phase, "after_entry")
        self.assertTrue(at_cutoff.cancel_open_orders)

    def test_before_the_window_is_pre_entry(self):
        window = overnight_window_state(
            _et(2026, 12, 7, 19, 59), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertEqual(window.phase, "pre_entry")
        self.assertFalse(window.entry_open)

    def test_friday_evening_is_closed(self):
        window = overnight_window_state(
            _et(2026, 12, 11, 20, 10), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertEqual(window.phase, "closed")

    def test_holiday_eve_is_closed(self):
        # 2026-12-24 is an early close and 2026-12-25 is a holiday: no night
        # session opens into Christmas Day.
        window = overnight_window_state(
            _et(2026, 12, 24, 20, 10), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertEqual(window.phase, "closed")

    def test_sunday_evening_opens_into_monday(self):
        window = overnight_window_state(
            _et(2026, 12, 13, 20, 10), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.assertEqual(window.phase, "entry")
        self.assertEqual(window.trading_day, date(2026, 12, 14))

    def test_mode_off_disables_the_window(self):
        window = overnight_window_state(
            _et(2026, 12, 7, 20, 10), settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_OFF
            )
        )
        self.assertEqual(window.phase, "closed")
        self.assertFalse(window.entry_open)

    def test_unknown_mode_resolves_off(self):
        cfg = resolve_config(SimpleNamespace(overnight_execution_mode="turbo"))
        self.assertEqual(cfg.mode, MODE_OFF)


class RthProvenanceTests(SimpleTestCase):
    """A daily close must be provably regular-session."""

    def test_legacy_rows_before_launch_stay_usable(self):
        self.assertTrue(rth_close_is_proven(date(2024, 6, 3), None, None))
        self.assertTrue(rth_close_is_proven(date(2024, 6, 3), "unknown", None))

    def test_era_row_without_provenance_is_refused(self):
        problem = rth_close_problem(date(2026, 12, 7), "unknown", None)
        self.assertIsNotNone(problem)
        self.assertIn("no explicit RTH provenance", problem)

    def test_a_weekend_can_never_be_a_daily_close(self):
        problem = rth_close_problem(date(2026, 12, 6), "rth", 16 * 60)
        self.assertIsNotNone(problem)
        self.assertIn("not an NYSE/Nasdaq trading day", problem)

    def test_era_rth_row_with_close_minute_is_proven(self):
        self.assertTrue(
            rth_close_is_proven(date(2026, 12, 7), "rth", 16 * 60)
        )

    def test_era_rth_row_without_close_minute_is_refused(self):
        self.assertIsNotNone(rth_close_problem(date(2026, 12, 7), "rth", None))

    def test_era_early_close_uses_1300(self):
        self.assertTrue(rth_close_is_proven(date(2026, 12, 24), "rth", 13 * 60))
        self.assertIsNotNone(rth_close_problem(date(2026, 12, 24), "rth", 16 * 60))

    def test_night_and_partial_bars_are_never_daily_closes(self):
        for kind in ("overnight", "extended", "partial"):
            problem = rth_close_problem(date(2026, 12, 7), kind, 16 * 60)
            self.assertIsNotNone(problem, kind)
            self.assertIn(kind, problem)

    def test_close_minute_mismatch_is_refused_before_the_era(self):
        # A legacy feed that recorded a 20:00 close is not an RTH close even
        # though the row predates the launch date.
        self.assertIsNotNone(rth_close_problem(date(2024, 6, 3), "rth", 20 * 60))


class AssessOrderTests(SimpleTestCase):
    """Every gate is fail-closed and every accepted order is limit-only."""

    def setUp(self):
        self.now = _et(2026, 12, 7, 20, 10)
        self.window = overnight_window_state(
            self.now, settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_GUARDED
            )
        )
        self.cfg = OvernightConfig(mode=MODE_GUARDED)
        self.close = Decimal("100.00")
        self.quote = OvernightQuote(
            bid=Decimal("99.98"),
            ask=Decimal("100.02"),
            bid_size=500,
            ask_size=500,
            as_of=self.now - timedelta(seconds=5),
        )

    def assess(self, **overrides):
        kwargs = dict(
            action="BUY",
            quantity=100,
            last_rth_close=self.close,
            quote=self.quote,
            now=self.now,
            config=self.cfg,
            window=self.window,
            close_proven=True,
        )
        kwargs.update(overrides)
        return assess_order(**kwargs)

    def test_guarded_buy_is_a_bounded_limit_day_order(self):
        decision = self.assess()
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, CODE_OK)
        self.assertEqual(decision.order_type, "LIMIT")
        self.assertEqual(decision.time_in_force, "DAY")
        self.assertTrue(decision.extended_hours)
        # 0.5 % above 100.00 = 100.50 cap; the ask at 100.02 is the limit.
        self.assertEqual(decision.limit_price, Decimal("100.02"))

    def test_buy_never_pays_more_than_the_entry_tolerance(self):
        quote = OvernightQuote(
            bid=Decimal("100.90"),
            ask=Decimal("101.00"),
            bid_size=500,
            ask_size=500,
            as_of=self.now,
        )
        decision = self.assess(quote=quote)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_wide_spread_is_refused(self):
        quote = OvernightQuote(
            bid=Decimal("99.00"),
            ask=Decimal("101.00"),
            bid_size=500,
            ask_size=500,
            as_of=self.now,
        )
        decision = self.assess(quote=quote)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_WIDE_SPREAD)

    def test_thin_top_of_book_is_refused(self):
        quote = OvernightQuote(
            bid=Decimal("99.99"),
            ask=Decimal("100.01"),
            bid_size=50,
            ask_size=10,
            as_of=self.now,
        )
        decision = self.assess(quote=quote)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_THIN_BOOK)

    def test_stale_quote_is_refused(self):
        quote = OvernightQuote(
            bid=Decimal("99.99"),
            ask=Decimal("100.01"),
            bid_size=500,
            ask_size=500,
            as_of=self.now - timedelta(minutes=5),
        )
        decision = self.assess(quote=quote)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_STALE_QUOTE)

    def test_missing_quote_is_refused(self):
        decision = self.assess(quote=None)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_NO_QUOTE)

    def test_unproven_close_is_refused(self):
        decision = self.assess(close_proven=False)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_UNVERIFIED_CLOSE)

    def test_outside_window_is_refused(self):
        decision = self.assess(
            window=overnight_window_state(
                _et(2026, 12, 7, 21, 0),
                settings_obj=SimpleNamespace(overnight_execution_mode=MODE_GUARDED),
            )
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_OUTSIDE_WINDOW)

    def test_exits_only_allows_sells_but_not_buys(self):
        cfg = OvernightConfig(mode=MODE_EXITS_ONLY)
        window = overnight_window_state(
            self.now, settings_obj=SimpleNamespace(
                overnight_execution_mode=MODE_EXITS_ONLY
            )
        )
        buy = self.assess(config=cfg, window=window)
        sell = self.assess(
            action="SELL", config=cfg, window=window, quantity=10
        )
        self.assertFalse(buy.allowed)
        self.assertEqual(buy.code, CODE_EXITS_ONLY)
        self.assertTrue(sell.allowed)
        self.assertEqual(sell.code, CODE_OK)

    def test_off_mode_refuses_everything(self):
        decision = self.assess(config=OvernightConfig(mode=MODE_OFF))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_DISABLED)

    def test_sell_floor_holds_for_a_normal_exit(self):
        quote = OvernightQuote(
            bid=Decimal("99.00"),
            ask=Decimal("99.50"),
            bid_size=500,
            ask_size=500,
            as_of=self.now,
        )
        decision = self.assess(action="SELL", quote=quote)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_risk_exit_has_a_wider_spread_and_price_budget(self):
        quote = OvernightQuote(
            bid=Decimal("98.50"),
            ask=Decimal("99.50"),
            bid_size=500,
            ask_size=500,
            as_of=self.now,
        )
        # 1 % spread: rejected for an entry, accepted for a risk exit with the
        # 2 % / 300 bps budgets.
        entry = self.assess(action="SELL", quote=quote)
        risk_exit = self.assess(action="SELL", quote=quote, is_risk_exit=True)
        self.assertFalse(entry.allowed)
        self.assertTrue(risk_exit.allowed)
        self.assertEqual(risk_exit.limit_price, Decimal("98.50"))

    def test_bracket_request_is_refused(self):
        decision = self.assess(wants_bracket=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_BRACKET)


class _SyntheticHistoryMixin:
    def _weekdays(self, count, start=date(2025, 11, 3)):
        days, cursor = [], start
        while len(days) < count:
            if cursor.weekday() < 5 and not is_market_holiday(cursor):
                days.append(cursor)
            cursor += timedelta(days=1)
        return days

    def _series(self, days, base, drift):
        return [
            base * ((1.0 + drift) ** index) * (1.0 + (0.0015 if index % 2 else -0.0015))
            for index in range(len(days))
        ]

    def write_ticker(self, ticker, days, prices, **bar_fields):
        stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=round(price, 4),
                    high=round(price * 1.01, 4),
                    low=round(price * 0.99, 4),
                    close=round(price, 4),
                    adjusted_close=round(price, 4),
                    volume=1_000_000,
                    **bar_fields,
                )
                for day, price in zip(days, prices)
            ]
        )
        return stock


class EngineProvenanceTests(_SyntheticHistoryMixin, TestCase):
    """The live host must never replay a 23/5 bar as a daily close."""

    def setUp(self):
        self.days = self._weekdays(345, start=date(2025, 9, 1))
        self.portfolio = Portfolio.objects.create(
            name="23/5 Engine Test",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )
        self.assertGreaterEqual(self.days[-1], OVERNIGHT_ERA_START)

    def write_universe(self, **bar_fields):
        self.write_ticker("QQQ", self.days, self._series(self.days, 300.0, 0.0008), **bar_fields)
        self.write_ticker("TQQQ", self.days, self._series(self.days, 50.0, 0.0024), **bar_fields)
        self.write_ticker("QLD", self.days, self._series(self.days, 70.0, 0.0016), **bar_fields)
        self.write_ticker("BIL", self.days, [100.0] * len(self.days), **bar_fields)
        self.write_ticker("SPY", self.days, self._series(self.days, 400.0, 0.0006), **bar_fields)

    def engine(self):
        return V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.days[-1],
        )

    def _write_proven_universe(self):
        """Legacy rows keep legacy semantics; era rows prove their own close."""
        self.write_universe()
        for day in self.days:
            if day < OVERNIGHT_ERA_START:
                continue
            PriceData.objects.filter(date=day).update(
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=get_market_close_minute(day, "regular"),
            )

    def test_unstamped_new_era_bars_fail_closed(self):
        self.write_universe()  # default provenance = unknown
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("no explicit RTH provenance", plan["message"])

    def test_explicit_rth_close_is_accepted(self):
        # Faithful feed: legacy rows carry no provenance, and every new-era
        # session records its own close minute (13:00 on early-close days).
        self._write_proven_universe()
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["bar_provenance"], "rth")

    def test_night_session_bar_on_the_decision_date_fails_closed(self):
        self._write_proven_universe()
        PriceData.objects.filter(
            stock__ticker="QQQ", date=self.days[-1]
        ).update(session_kind="overnight")
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])
        self.assertIn("QQQ", plan["message"])

    def test_night_session_bar_cannot_size_an_order(self):
        self._write_proven_universe()
        PriceData.objects.filter(
            stock__ticker="TQQQ", date=self.days[-1]
        ).update(session_kind="overnight")
        quotes = self.engine().latest_quotes()
        # The quote falls back to the previous verified session, and plan()
        # refuses because that quote is stale against the decision date.
        self.assertLess(quotes["TQQQ"][0], self.days[-1])
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])


class _FakeBrokerExecutor:
    """Records the exact extended-hours payload the router sends."""

    supports_extended_hours = True

    def __init__(self):
        self.calls = []
        self.cancelled = []

    def place_advanced_order(self, portfolio, stock, action, **kwargs):
        self.calls.append({"stock": stock.ticker, "action": action, **kwargs})
        return Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type=action,
            order_type=kwargs.get("order_type", "LIMIT"),
            quantity=kwargs.get("quantity") or 1,
            price=kwargs.get("price") or Decimal("100.00"),
            limit_price=kwargs.get("price") or Decimal("100.00"),
            time_in_force=kwargs.get("time_in_force", "DAY"),
            status="PENDING",
            is_settled=False,
            external_order_id=f"fake-{len(self.calls)}",
        )

    def cancel_order(self, order_id, portfolio=None):
        self.cancelled.append(order_id)
        return True

    def update_trade_status(self, trade):
        # The fake broker fills its accepted extended-hours limit orders; the
        # router's bounded confirmation then settles the ledger row.
        if trade.status not in ("REJECTED", "CANCELLED", "EXPIRED", "FILLED"):
            trade.status = "FILLED"
            trade.filled_quantity = trade.quantity
            trade.filled_price = trade.limit_price or trade.price
            trade.save(
                update_fields=["status", "filled_quantity", "filled_price"]
            )
        return True


class OvernightExecutionTests(TestCase):
    """End-to-end guarded legs against a fake broker and synthetic quotes."""

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.overnight_execution_mode = MODE_GUARDED
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="23/5 Execution Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.qqq = Stock.objects.create(ticker="QQQ", name="QQQ")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )
        self.now = _et(2026, 12, 7, 20, 10)
        self.as_of = date(2026, 12, 4)
        self.prices = {
            "TQQQ": (self.as_of, Decimal("50.00")),
            "QQQ": (self.as_of, Decimal("300.00")),
        }
        self.plan = {
            "ready": True,
            "as_of": self.as_of,
            "regime": "CALM",
            "allocations": {self.qqq: 30, self.tqqq: 0},
        }
        self.executor = _FakeBrokerExecutor()

    def quote(self, symbol, bid, ask, bid_size=500, ask_size=500):
        return {
            "symbol": symbol,
            "bid": Decimal(str(bid)),
            "ask": Decimal(str(ask)),
            "bid_size": bid_size,
            "ask_size": ask_size,
            "timestamp": (self.now - timedelta(seconds=2)).isoformat(),
        }

    def service(self, provider):
        return OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=self.now,
            quote_provider=provider,
        )

    def run_service(self, provider):
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=self.executor,
            ),
        ):
            return self.service(provider).execute(self.plan, prices=self.prices)

    def test_guarded_sell_and_buy_are_limit_only_and_bounded(self):
        quotes = {
            "TQQQ": self.quote("TQQQ", "50.00", "50.10"),
            "QQQ": self.quote("QQQ", "299.90", "300.10"),
        }
        result = self.run_service(lambda ticker: quotes[ticker])
        self.assertEqual(len(result["executed"]), 2, result)
        self.assertEqual(len(self.executor.calls), 2)

        sell, buy = self.executor.calls
        self.assertEqual(sell["action"], "SELL")
        self.assertEqual(buy["action"], "BUY")
        for call in (sell, buy):
            self.assertEqual(call["order_type"], "LIMIT")
            self.assertTrue(call["extended_hours"])
            self.assertEqual(call["time_in_force"], "DAY")
            self.assertIsNone(call.get("stop_loss_price"))
            self.assertIsNone(call.get("take_profit_price"))
            self.assertIsNone(call.get("trailing_stop_pct"))

        self.assertEqual(sell["price"], Decimal("50.00"))
        self.assertEqual(buy["price"], Decimal("300.10"))
        for trade in Trade.objects.filter(portfolio=self.portfolio):
            self.assertTrue(trade.is_overnight)
            self.assertEqual(trade.order_type, "LIMIT")

    def test_a_wide_buy_spread_skips_only_the_buy(self):
        quotes = {
            "TQQQ": self.quote("TQQQ", "50.00", "50.02"),
            "QQQ": self.quote("QQQ", "295.00", "305.00"),  # ~332 bps
        }
        result = self.run_service(lambda ticker: quotes[ticker])
        actions = [call["action"] for call in self.executor.calls]
        self.assertEqual(actions, ["SELL"], result)
        self.assertTrue(any(item["code"] == CODE_WIDE_SPREAD for item in result["skipped"]))

    def test_a_failed_exit_blocks_the_funding_buy(self):
        quotes = {
            "TQQQ": self.quote("TQQQ", "40.00", "40.10"),  # far below the close
            "QQQ": self.quote("QQQ", "299.90", "300.10"),
        }
        result = self.run_service(lambda ticker: quotes[ticker])
        self.assertEqual(self.executor.calls, [], result)
        codes = {item["code"] for item in result["skipped"]}
        self.assertIn(CODE_PRICE_OUTSIDE, codes)
        self.assertIn("SELL_LEG_FAILED", codes)

    def test_exits_only_never_buys(self):
        self.settings.overnight_execution_mode = MODE_EXITS_ONLY
        self.settings.save()
        quotes = {
            "TQQQ": self.quote("TQQQ", "49.99", "50.01"),
            "QQQ": self.quote("QQQ", "299.90", "300.10"),
        }
        result = self.run_service(lambda ticker: quotes[ticker])
        self.assertEqual([c["action"] for c in self.executor.calls], ["SELL"])
        self.assertTrue(any(item["code"] == CODE_EXITS_ONLY for item in result["skipped"]))

    def test_stale_quote_is_not_traded(self):
        stale = dict(self.quote("TQQQ", "49.99", "50.01"))
        stale["timestamp"] = (self.now - timedelta(minutes=10)).isoformat()
        quotes = {
            "TQQQ": stale,
            "QQQ": self.quote("QQQ", "299.90", "300.10"),
        }
        result = self.run_service(lambda ticker: quotes[ticker])
        self.assertEqual(self.executor.calls, [])
        codes = {item["code"] for item in result["skipped"]}
        self.assertIn(CODE_STALE_QUOTE, codes)

    def test_paper_mode_does_not_submit_night_orders(self):
        self.settings.execution_mode = "paper"
        self.settings.save()
        result = self.run_service(lambda ticker: None)
        self.assertEqual(self.executor.calls, [])
        self.assertEqual(result["code"], "DRY_RUN")

    def test_2030_cutoff_cancels_open_night_orders(self):
        stale_order = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("300.00"),
            limit_price=Decimal("300.00"),
            status="PENDING",
            is_settled=False,
            is_overnight=True,
        )
        after = OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=_et(2026, 12, 7, 20, 31),
            quote_provider=None,
            router=get_order_router(self.portfolio),
        )
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=self.executor,
            ),
        ):
            result = after.maintain()
        stale_order.refresh_from_db()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(stale_order.status, "CANCELLED")

    def test_maintain_does_nothing_inside_the_window(self):
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("300.00"),
            limit_price=Decimal("300.00"),
            status="PENDING",
            is_settled=False,
            is_overnight=True,
        )
        inside = OvernightExecutionService(
            self.portfolio,
            settings=self.settings,
            now=self.now,
            quote_provider=None,
            router=get_order_router(self.portfolio),
        )
        self.assertEqual(inside.maintain()["cancelled"], 0)

    def test_pending_evaluator_never_fills_a_night_order(self):
        """The local tick loop has no overnight quote, so it must stay out."""

        night = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("300.00"),
            limit_price=Decimal("300.00"),
            status="PENDING",
            is_settled=False,
            is_overnight=True,
        )
        day = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("300.00"),
            limit_price=Decimal("300.00"),
            status="PENDING",
            is_settled=False,
        )
        router = get_order_router(self.portfolio)
        # A regular-session print at 290 would fill the normal limit, and would
        # have invented a night fill for the night order.
        router.evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("290.00")}
        )
        night.refresh_from_db()
        day.refresh_from_db()
        self.assertEqual(night.status, "PENDING")
        self.assertEqual(day.status, "FILLED")


class AutoTraderOvernightGateTests(TestCase):
    def setUp(self):
        from trading.services.autotrader import AutoTraderService

        self.settings = SystemSettings.get_settings()
        self.settings.market_hours_only = True
        self.settings.auto_trading_enabled = True
        self.settings.overnight_execution_mode = MODE_GUARDED
        self.settings.last_autotrade_at = None
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="23/5 Gate Test",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.service = AutoTraderService(portfolio=self.portfolio)

    def test_guarded_window_wakes_the_daemon_outside_rth(self):
        from trading.services.overnight_policy import OvernightWindow

        entry = OvernightWindow(
            phase="entry",
            now_et=_et(2026, 12, 7, 20, 10),
            trading_day=date(2026, 12, 8),
            reason="test",
        )
        with (
            patch(
                "trading.services.autotrader.AutoTraderService.overnight_window",
                return_value=entry,
            ),
            patch(
                "trading.services.market_calendar.is_market_open",
                return_value=False,
            ),
        ):
            self.assertTrue(self.service.should_run())

    def test_mode_off_keeps_the_regular_hours_gate(self):
        self.settings.overnight_execution_mode = MODE_OFF
        self.settings.save()
        self.service.settings = self.settings
        with patch(
            "trading.services.market_calendar.is_market_open",
            return_value=False,
        ):
            self.assertFalse(self.service.should_run())


class OrderRouterExtendedHoursInterlockTests(TestCase):
    """The router itself refuses unsafe night payloads."""

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="23/5 Router Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")
        self.router = get_order_router(self.portfolio)

    def test_market_order_with_extended_hours_is_rejected(self):
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            with self.assertRaises(RiskViolationError) as ctx:
                self.router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=10,
                    price=Decimal("300.00"),
                    extended_hours=True,
                )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_LIMIT_ONLY")

    def test_bracket_with_extended_hours_is_rejected(self):
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ):
            with self.assertRaises(RiskViolationError) as ctx:
                self.router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="LIMIT",
                    quantity=10,
                    limit_price=Decimal("300.00"),
                    stop_loss_price=Decimal("290.00"),
                    extra_params={"order_class": "bracket"},
                    extended_hours=True,
                )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_BRACKET_PROHIBITED")

    def test_broker_without_extended_hours_support_fails_closed(self):
        class _NoNight:
            def place_advanced_order(self, **kwargs):  # pragma: no cover
                raise AssertionError("must not be called")

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=_NoNight(),
            ),
        ):
            with self.assertRaises(RiskViolationError) as ctx:
                self.router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="LIMIT",
                    quantity=10,
                    limit_price=Decimal("300.00"),
                    extended_hours=True,
                )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_BROKER_UNSUPPORTED")


class AlpacaExtendedHoursPayloadTests(TestCase):
    """The Alpaca adapter passes extended_hours and tags the ledger row."""

    def test_submit_order_receives_extended_hours(self):
        from trading.services.alpaca_client import AlpacaExecutionService

        captured = {}

        class _Client:
            def submit_order(self, **kwargs):
                captured.update(kwargs)
                return {
                    "id": "alp-night-1",
                    "status": "accepted",
                    "filled_qty": "0",
                }

        portfolio = Portfolio.objects.create(
            name="Alpaca Night",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
        )
        stock = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        executor = AlpacaExecutionService(client=_Client())
        trade = executor.place_advanced_order(
            portfolio=portfolio,
            stock=stock,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            time_in_force="DAY",
            extended_hours=True,
            night_book=True,
        )
        self.assertTrue(captured["extended_hours"])
        self.assertEqual(captured["type"], "limit")
        self.assertTrue(trade.is_overnight)

    def test_bracket_with_extended_hours_is_refused_locally(self):
        from trading.services.alpaca_client import AlpacaExecutionService

        portfolio = Portfolio.objects.create(
            name="Alpaca Night Bracket",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
        )
        stock = Stock.objects.create(ticker="QLD", name="QLD")
        executor = AlpacaExecutionService(client=object())
        with self.assertRaises(ValueError):
            executor.place_advanced_order(
                portfolio=portfolio,
                stock=stock,
                action="BUY",
                order_type="LIMIT",
                quantity=10,
                price=Decimal("70.00"),
                extra_params={"order_class": "bracket"},
                extended_hours=True,
            )


class BrokerQuotePayloadTests(SimpleTestCase):
    def test_alpaca_quote_payload_is_normalised(self):
        quote = quote_from_broker_payload(
            {
                "bp": 49.98,
                "ap": 50.02,
                "bs": 300,
                "as": 400,
                "t": "2026-12-08T01:09:58Z",
            }
        )
        self.assertIsNotNone(quote)
        self.assertEqual(quote.bid, Decimal("49.98"))
        self.assertEqual(quote.ask, Decimal("50.02"))
        self.assertEqual(quote.ask_size, 400)
        self.assertIsNotNone(quote.as_of.tzinfo)

    def test_incomplete_quote_is_rejected(self):
        self.assertIsNone(quote_from_broker_payload({"bp": 49.98}))
        self.assertIsNone(
            quote_from_broker_payload(
                {"bp": 49.98, "ap": 50.02, "bs": 1, "as": 1}  # no timestamp
            )
        )
