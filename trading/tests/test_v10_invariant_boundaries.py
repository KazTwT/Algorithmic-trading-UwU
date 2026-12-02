"""#190/#189: exact V10.1 boundaries for ladder, confirmation, re-entry, warm-up."""

import math
from datetime import date, timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase

from trading.services.strategy_v10 import (
    CALM,
    CHOPPY,
    DEFAULT_V10_CONFIG,
    ELEVATED,
    RISK_OFF,
    V10Frame,
    V10State,
    generate_v10_decision,
)
from trading.services.v10_simulator import V10Feed


def frame(close=100.0, slow=90.0, fast=95.0, vol20=0.15, ready=True):
    return V10Frame(
        as_of=date(2021, 6, 1),
        qqq_close=close,
        qqq_sma_fast=fast,
        qqq_sma_slow=slow,
        qqq_vol20=vol20,
        qqq_vol60=vol20,
        qqq_rsi=50.0,
        qqq_ret20=0.02,
        qqq_dist_high=-0.01,
        ready=ready,
    )


def decide(f, state, **overrides):
    cfg = dict(DEFAULT_V10_CONFIG)
    cfg.update(overrides)
    return generate_v10_decision(f, state, cfg)


def _bars(count):
    rows = []
    day = date(2021, 1, 4)
    index = 0
    while len(rows) < count:
        if day.weekday() < 5:
            price = 100.0 + index * 0.1
            rows.append(
                SimpleNamespace(
                    date=day,
                    open=price,
                    high=price + 0.5,
                    low=price - 0.5,
                    close=price,
                    volume=1_000_000,
                )
            )
            index += 1
        day += timedelta(days=1)
    return rows


class V10LadderBoundaryTests(SimpleTestCase):
    def test_exact_vol_ladder_thresholds(self):
        cases = (
            (0.15, 0, CALM, "TQQQ"),
            (0.20, 0, CALM, "TQQQ"),          # <= calm is still full 3x
            (0.200001, 1, ELEVATED, "QLD"),
            (0.32, 1, ELEVATED, "QLD"),       # <= high is still 2x
            (0.320001, 2, CHOPPY, "QQQ"),
            (0.599999, 2, CHOPPY, "QQQ"),
            (0.60, 2, RISK_OFF, "BIL"),       # >= panic is instantaneous cash
        )
        for vol20, ladder, regime, ticker in cases:
            with self.subTest(vol20=vol20):
                decision = decide(
                    frame(vol20=vol20),
                    V10State(below_count=0, above_count=10, regime=CALM),
                )
                self.assertEqual(decision.regime, regime)
                self.assertEqual(decision.targets[0].ticker, ticker)
                self.assertEqual(decision.state.ladder, ladder)


class V10ConfirmationBoundaryTests(SimpleTestCase):
    def test_four_below_does_not_exit_but_five_does(self):
        below = frame(close=100.0, slow=100.0, fast=100.0, vol20=0.15)
        state = V10State(below_count=0, above_count=10, regime=CALM)

        regimes = []
        for _ in range(4):
            decision = decide(below, state)
            regimes.append(decision.regime)
            state = decision.state
        self.assertEqual(regimes, [CALM, CALM, CALM, CALM])

        decision = decide(below, state)
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertEqual(decision.state.below_count, 5)

    def test_a_close_inside_the_reentry_band_resets_the_sequence(self):
        # 100.50 is above the SMA but inside the 1.25 % reclaim band, so it is
        # neither "below" nor "above": four prior below-closes cannot finish a
        # five-session confirmation on a non-consecutive session.
        inside = frame(close=100.50, slow=100.0, fast=101.0, vol20=0.15)
        state = V10State(below_count=4, above_count=0, regime=CALM)

        decision = decide(inside, state)

        self.assertEqual(decision.regime, CALM)
        self.assertEqual(decision.state.below_count, 0)
        self.assertEqual(decision.state.above_count, 0)


class V10ReentryBoundaryTests(SimpleTestCase):
    def test_exact_125_percent_reclaim_needs_three_sessions(self):
        # 80 * 1.0125 == 81.0 exactly in binary, so this is the boundary.
        reclaim = frame(close=81.0, slow=80.0, fast=82.0, vol20=0.15)
        state = V10State(below_count=0, above_count=0, regime=RISK_OFF)

        outcomes = []
        for _ in range(3):
            decision = decide(reclaim, state)
            outcomes.append(
                (decision.regime, decision.targets[0].ticker)
            )
            state = decision.state

        self.assertEqual(
            outcomes,
            [
                (RISK_OFF, "BIL"),
                (RISK_OFF, "BIL"),
                (CALM, "TQQQ"),
            ],
        )
        self.assertEqual(state.above_count, 3)

    def test_a_reclaim_one_cent_short_never_reenters(self):
        short = frame(close=80.99, slow=80.0, fast=82.0, vol20=0.15)
        state = V10State(below_count=0, above_count=0, regime=RISK_OFF)

        for _ in range(5):
            decision = decide(short, state)
            self.assertEqual(decision.regime, RISK_OFF)
            self.assertEqual(decision.targets[0].ticker, "BIL")
            self.assertEqual(decision.state.above_count, 0)
            state = decision.state


class V10WarmupBoundaryTests(SimpleTestCase):
    def test_exactly_200_sessions_is_a_ready_frame(self):
        rows = _bars(200)
        feed = V10Feed({"QQQ": rows}, dict(DEFAULT_V10_CONFIG))
        series = feed.series["QQQ"]

        # The 200th bar has a finite SMA200 and a positive vol20; refusing it
        # meant a fresh deployment waited for a 201st session.
        self.assertTrue(math.isfinite(series.sma_slow[199]))
        self.assertGreater(series.vol20[199], 0)

        result = feed.frame(rows[199].date)
        self.assertIsNotNone(result)
        self.assertTrue(result.ready)

    def test_199_sessions_is_still_warmup(self):
        rows = _bars(199)
        feed = V10Feed({"QQQ": rows}, dict(DEFAULT_V10_CONFIG))

        self.assertIsNone(feed.frame(rows[198].date))

    def test_201_sessions_stays_ready(self):
        rows = _bars(201)
        feed = V10Feed({"QQQ": rows}, dict(DEFAULT_V10_CONFIG))

        result = feed.frame(rows[200].date)
        self.assertIsNotNone(result)
        self.assertTrue(result.ready)
