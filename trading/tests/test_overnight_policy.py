"""Synthetic 23/5 fixtures for the guarded overnight policy.

There is no historical overnight data yet, so these tests construct the
session/quote states directly.  They pin the fail-closed rules from issue #38:
RTH-close provenance, the 20:00-20:30 ET window, limit-only orders, the
price/spread/top-of-book gates, and the 20:30 cancel / 09:30 re-arm boundary.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from django.test import SimpleTestCase

from trading.services.overnight_policy import (
    CODE_BAD_QUOTE,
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
    OvernightConfig,
    OvernightQuote,
    assess_order,
    overnight_window_state,
    resolve_config,
    rth_close_is_proven,
    rth_close_problem,
)

ET = timezone(timedelta(hours=-5))


def et(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET)


def quote(
    *,
    bid="100.00",
    ask="100.10",
    bid_size=1000,
    ask_size=1000,
    as_of=None,
) -> OvernightQuote:
    return OvernightQuote(
        bid=Decimal(str(bid)),
        ask=Decimal(str(ask)),
        bid_size=int(bid_size),
        ask_size=int(ask_size),
        as_of=as_of,
    )


GUARDED = OvernightConfig(mode=MODE_GUARDED)
EXITS_ONLY = OvernightConfig(mode=MODE_EXITS_ONLY)
MONDAY = date(2026, 12, 7)


class OvernightWindowTests(SimpleTestCase):
    def test_entry_window_is_exactly_2000_to_2030_et(self):
        self.assertEqual(
            overnight_window_state(et(MONDAY, 19, 59), config=GUARDED).phase,
            "pre_entry",
        )
        self.assertEqual(
            overnight_window_state(et(MONDAY, 20, 0), config=GUARDED).phase,
            "entry",
        )
        self.assertEqual(
            overnight_window_state(et(MONDAY, 20, 29), config=GUARDED).phase,
            "entry",
        )
        after = overnight_window_state(et(MONDAY, 20, 30), config=GUARDED)
        self.assertEqual(after.phase, "after_entry")
        self.assertTrue(after.cancel_open_orders)
        self.assertTrue(after.maintenance_due)

    def test_maintenance_wakeup_ends_at_2100(self):
        self.assertTrue(
            overnight_window_state(et(MONDAY, 20, 45), config=GUARDED).maintenance_due
        )
        self.assertFalse(
            overnight_window_state(et(MONDAY, 21, 0), config=GUARDED).maintenance_due
        )
        # Still past the entry cutoff, so no order may be submitted.
        self.assertEqual(
            overnight_window_state(et(MONDAY, 21, 0), config=GUARDED).phase,
            "after_entry",
        )

    def test_friday_evening_and_holiday_eve_have_no_night_session(self):
        friday = date(2026, 12, 11)
        self.assertEqual(
            overnight_window_state(et(friday, 20, 5), config=GUARDED).phase,
            "closed",
        )
        # 2026-12-25 is the observed Christmas holiday, so the Thursday
        # evening session before it does not run.
        christmas_eve = date(2026, 12, 24)
        self.assertEqual(
            overnight_window_state(et(christmas_eve, 20, 5), config=GUARDED).phase,
            "closed",
        )

    def test_sunday_evening_opens_into_monday(self):
        sunday = date(2026, 12, 6)
        state = overnight_window_state(et(sunday, 20, 5), config=GUARDED)
        self.assertEqual(state.phase, "entry")
        self.assertEqual(state.trading_day, date(2026, 12, 7))

    def test_off_mode_is_closed_and_unknown_mode_resolves_off(self):
        self.assertEqual(
            overnight_window_state(et(MONDAY, 20, 5), config=OvernightConfig()).phase,
            "closed",
        )

        class FakeSettings:
            overnight_execution_mode = "YOLO"
            overnight_entry_tolerance_pct = "-1"
            overnight_exit_tolerance_pct = "not-a-number"
            overnight_max_spread_bps = -1
            overnight_exit_max_spread_bps = None

        cfg = resolve_config(FakeSettings())
        self.assertEqual(cfg.mode, MODE_OFF)
        self.assertEqual(cfg.entry_tolerance_pct, Decimal("0.50"))
        self.assertEqual(cfg.exit_tolerance_pct, Decimal("2.00"))


class RthCloseProvenanceTests(SimpleTestCase):
    def test_pre_launch_legacy_daily_bar_is_accepted(self):
        self.assertTrue(rth_close_is_proven(date(2026, 12, 4), "unknown", None))
        self.assertIsNone(rth_close_problem(date(2026, 12, 4), "", None))

    def test_post_launch_bar_without_provenance_is_refused(self):
        problem = rth_close_problem(MONDAY, "unknown", None)
        self.assertIsNotNone(problem)
        self.assertIn("unverified", problem)
        self.assertFalse(rth_close_is_proven(MONDAY, "", None))

    def test_post_launch_rth_bar_with_matching_close_is_accepted(self):
        self.assertTrue(rth_close_is_proven(MONDAY, "rth", 16 * 60))

    def test_post_launch_bar_closing_at_2000_is_refused(self):
        problem = rth_close_problem(MONDAY, "rth", 20 * 60)
        self.assertIn("regular session closes", problem)

    def test_overnight_and_partial_kinds_are_refused(self):
        for kind in ("overnight", "extended", "partial"):
            problem = rth_close_problem(MONDAY, kind, 16 * 60)
            self.assertIsNotNone(problem)
            self.assertIn("not a regular-session close", problem)

    def test_early_close_bar_must_use_1300(self):
        # 2026-12-24 is a scheduled 13:00 ET early close after the launch.
        early = date(2026, 12, 24)
        self.assertTrue(rth_close_is_proven(early, "rth", 13 * 60))
        self.assertIsNotNone(rth_close_problem(early, "rth", 16 * 60))

    def test_weekend_and_holiday_bars_are_refused(self):
        self.assertIsNotNone(rth_close_problem(date(2026, 12, 6), "rth", 16 * 60))
        self.assertIsNotNone(rth_close_problem(date(2026, 12, 25), "rth", 16 * 60))


class OvernightOrderGateTests(SimpleTestCase):
    def setUp(self):
        self.now = et(MONDAY, 20, 5)
        self.window = overnight_window_state(self.now, config=GUARDED)

    def assess(self, **overrides):
        params = dict(
            action="BUY",
            quantity=100,
            last_rth_close=Decimal("100.00"),
            quote=quote(as_of=self.now - timedelta(seconds=5)),
            now=self.now,
            config=GUARDED,
            window=self.window,
            close_proven=True,
        )
        params.update(overrides)
        return assess_order(**params)

    def test_off_and_exits_only_fail_closed(self):
        disabled = self.assess(config=OvernightConfig(mode=MODE_OFF))
        self.assertFalse(disabled.allowed)
        self.assertEqual(disabled.code, CODE_DISABLED)

        no_entry = self.assess(config=EXITS_ONLY)
        self.assertFalse(no_entry.allowed)
        self.assertEqual(no_entry.code, CODE_EXITS_ONLY)

        exit_ok = self.assess(
            action="SELL",
            config=EXITS_ONLY,
            quote=quote(as_of=self.now - timedelta(seconds=5)),
        )
        self.assertTrue(exit_ok.allowed)

    def test_outside_window_and_unverified_close_are_refused(self):
        late = self.assess(
            now=et(MONDAY, 20, 30),
            window=overnight_window_state(et(MONDAY, 20, 30), config=GUARDED),
        )
        self.assertEqual(late.code, CODE_OUTSIDE_WINDOW)

        unproven = self.assess(close_proven=False)
        self.assertEqual(unproven.code, CODE_UNVERIFIED_CLOSE)

    def test_guarded_buy_is_a_limit_inside_the_rth_close_tolerance(self):
        decision = self.assess(quote=quote(ask="100.20", as_of=self.now))
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, CODE_OK)
        self.assertEqual(decision.order_type, "LIMIT")
        self.assertTrue(decision.extended_hours)
        self.assertLessEqual(decision.limit_price, Decimal("100.50"))

    def test_chasing_a_gap_is_refused(self):
        decision = self.assess(
            quote=quote(bid="100.90", ask="101.00", as_of=self.now)
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_sell_below_the_rth_close_tolerance_is_refused(self):
        decision = self.assess(
            action="SELL",
            quote=quote(bid="99.00", ask="99.10", as_of=self.now),
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_PRICE_OUTSIDE)

    def test_risk_exit_gets_wider_price_and_spread_caps(self):
        # 1.5 % below the RTH close: outside the 0.5 % normal sell band but
        # inside the 2.0 % risk-exit band.
        tight_spread = quote(bid="98.50", ask="98.60", as_of=self.now)
        normal = self.assess(action="SELL", quote=tight_spread)
        self.assertFalse(normal.allowed)
        self.assertEqual(normal.code, CODE_PRICE_OUTSIDE)

        risk_exit = self.assess(action="SELL", quote=tight_spread, is_risk_exit=True)
        self.assertTrue(risk_exit.allowed)

        # A 100 bps spread is too wide for an entry/normal exit but permitted
        # for a risk exit (300 bps cap).
        wide = quote(bid="100.00", ask="101.00", as_of=self.now)
        self.assertEqual(self.assess(action="SELL", quote=wide).code, CODE_WIDE_SPREAD)
        self.assertTrue(
            self.assess(action="SELL", quote=wide, is_risk_exit=True).allowed
        )

    def test_quote_quality_gates(self):
        self.assertEqual(self.assess(quote=None).code, CODE_NO_QUOTE)
        self.assertEqual(
            self.assess(
                quote=quote(as_of=self.now - timedelta(seconds=61))
            ).code,
            CODE_STALE_QUOTE,
        )
        self.assertEqual(
            self.assess(
                quote=quote(as_of=self.now + timedelta(seconds=10))
            ).code,
            CODE_STALE_QUOTE,
        )
        self.assertEqual(
            self.assess(quote=quote(bid="100.10", ask="100.00", as_of=self.now)).code,
            CODE_BAD_QUOTE,
        )
        self.assertEqual(
            self.assess(
                quote=quote(as_of=datetime(2026, 12, 7, 20, 4))
            ).code,
            CODE_BAD_QUOTE,
        )
        self.assertEqual(
            self.assess(
                quote=quote(bid="100.00", ask="100.10", ask_size=50, as_of=self.now)
            ).code,
            CODE_THIN_BOOK,
        )

    def test_non_finite_values_are_refused_without_raising(self):
        """#300: NaN/Infinity must fail closed, not raise InvalidOperation."""
        for bad in ("NaN", "sNaN", "Infinity", "-Infinity"):
            for field in ("bid", "ask"):
                values = {"bid": "100.00", "ask": "100.10"}
                values[field] = bad
                bad_quote = OvernightQuote(
                    bid=Decimal(values["bid"]),
                    ask=Decimal(values["ask"]),
                    bid_size=1000,
                    ask_size=1000,
                    as_of=self.now - timedelta(seconds=5),
                )
                with self.subTest(field=field, value=bad):
                    decision = self.assess(quote=bad_quote)
                    self.assertFalse(decision.allowed)
                    self.assertEqual(decision.code, CODE_BAD_QUOTE)

            for field in ("bid_size", "ask_size"):
                values = {"bid_size": 1000, "ask_size": 1000}
                values[field] = Decimal(bad)
                bad_quote = OvernightQuote(
                    bid=Decimal("100.00"),
                    ask=Decimal("100.10"),
                    bid_size=values["bid_size"],
                    ask_size=values["ask_size"],
                    as_of=self.now - timedelta(seconds=5),
                )
                with self.subTest(field=field, value=bad):
                    decision = self.assess(quote=bad_quote)
                    self.assertFalse(decision.allowed)
                    self.assertEqual(decision.code, CODE_BAD_QUOTE)

        with self.subTest(field="last_rth_close"):
            decision = self.assess(last_rth_close=Decimal("NaN"))
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.code, CODE_BAD_QUOTE)

    def test_broker_payload_drops_non_finite_quotes(self):
        from trading.services.overnight_execution import quote_from_broker_payload

        base = {
            "bid": 100.0,
            "ask": 100.1,
            "bid_size": 1000,
            "ask_size": 1000,
            "timestamp": self.now.isoformat(),
        }
        self.assertIsNotNone(quote_from_broker_payload(base))
        for field in ("bid", "ask"):
            payload = dict(base)
            payload[field] = float("nan")
            with self.subTest(field=field):
                self.assertIsNone(quote_from_broker_payload(payload))
        for field in ("bid_size", "ask_size"):
            payload = dict(base)
            payload[field] = float("inf")
            with self.subTest(field=field):
                self.assertIsNone(quote_from_broker_payload(payload))

    def test_broker_payload_drops_string_and_overflow_non_finite_values(self):
        from trading.services.overnight_execution import quote_from_broker_payload

        base = {
            "bid": 100.0,
            "ask": 100.1,
            "bid_size": 1000,
            "ask_size": 1000,
            "timestamp": self.now.isoformat(),
        }
        for field in ("bid", "ask"):
            for bad in ("NaN", "Infinity", "-Infinity"):
                payload = dict(base)
                payload[field] = bad
                with self.subTest(field=field, value=bad):
                    self.assertIsNone(quote_from_broker_payload(payload))
        for field in ("bid_size", "ask_size"):
            payload = dict(base)
            payload[field] = "1e1000000"
            with self.subTest(field=field):
                self.assertIsNone(quote_from_broker_payload(payload))

    def test_bracket_is_never_allowed_overnight(self):
        decision = self.assess(wants_bracket=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, CODE_BRACKET)

    def test_policy_can_never_emit_a_market_order(self):
        decision = self.assess(quote=quote(as_of=self.now))
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.order_type, "LIMIT")
        self.assertEqual(decision.time_in_force, "DAY")
        self.assertTrue(decision.extended_hours)
