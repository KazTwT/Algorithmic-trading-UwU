"""Unit tests for Strategy V10: regime ladder, execution discipline, costs.

The performance numbers live in ``docs/strategy_v10_scorecard.md``; these tests
pin the properties that must never regress: no lookahead, no wash trades, no
debit balance, and the regime ladder mapping one state to one target.
"""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from trading.services.strategy_v10 import (
    CALM,
    CHOPPY,
    DEFAULT_V10_CONFIG,
    DIP,
    ELEVATED,
    RISK_OFF,
    V10Frame,
    V10State,
    V10Target,
    generate_v10_decision,
)
from trading.services.execution_costs import CostModel
from trading.services.v10_simulator import V10Feed, V10SimConfig, V10Simulator


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def frame(
    close=100.0,
    slow=90.0,
    fast=95.0,
    vol20=0.15,
    rsi=50.0,
    as_of=date(2021, 6, 1),
    ready=True,
):
    return V10Frame(
        as_of=as_of,
        qqq_close=close,
        qqq_sma_fast=fast,
        qqq_sma_slow=slow,
        qqq_vol20=vol20,
        qqq_vol60=vol20,
        qqq_rsi=rsi,
        qqq_ret20=0.02,
        qqq_dist_high=-0.01,
        ready=ready,
    )


def decide(f, state=None, **overrides):
    cfg = dict(DEFAULT_V10_CONFIG)
    cfg.update(overrides)
    # An established uptrend has already cleared the re-entry confirmation.
    return generate_v10_decision(
        f, state or V10State(below_count=0, above_count=10), cfg
    )


class _Bar:
    __slots__ = ("date", "open", "high", "low", "close", "volume")

    def __init__(self, day, open_, high, low, close, volume):
        self.date = day
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume


def _business_days(count, start=date(2021, 1, 4)):
    """``count`` sequential weekday sessions."""

    days = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() + 1)
    return days


def _rising_bars(price_start, step, days):
    bars = []
    for index, day in enumerate(days):
        close = price_start + step * index
        bars.append(
            _Bar(day, close, close * 1.01, close * 0.99, close, 5_000_000)
        )
    return bars


# ---------------------------------------------------------------------------
# regime ladder
# ---------------------------------------------------------------------------


class V10RegimeTests(SimpleTestCase):
    def test_calm_uptrend_holds_three_x(self):
        decision = decide(frame(close=100, slow=90, fast=95, vol20=0.15))
        self.assertEqual(decision.regime, CALM)
        self.assertEqual(
            [(t.ticker, round(t.weight, 4)) for t in decision.targets],
            [("TQQQ", 1.0)],
        )

    def test_elevated_vol_steps_down_to_two_x(self):
        decision = decide(frame(vol20=0.26))
        self.assertEqual(decision.regime, ELEVATED)
        self.assertEqual(decision.targets[0].ticker, "QLD")

    def test_high_vol_steps_down_to_one_x(self):
        decision = decide(frame(vol20=0.40))
        self.assertEqual(decision.regime, CHOPPY)
        self.assertEqual(decision.targets[0].ticker, "QQQ")

    def test_below_slow_sma_goes_to_cash(self):
        decision = decide(frame(close=85, slow=90, fast=88, vol20=0.25))
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertEqual(decision.targets[0].ticker, DEFAULT_V10_CONFIG["cash_asset"])

    def test_dead_cross_blocks_risk_even_above_slow_sma(self):
        # Price above the SMA200 but the 50-day is below it: no risk.
        decision = decide(frame(close=100, slow=90, fast=85, vol20=0.15))
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertIn("dual_sma", decision.notes)

    def test_panic_vol_exits_regardless_of_trend(self):
        decision = decide(frame(vol20=0.80))
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertIn("panic_vol", decision.notes)

    def test_reentry_confirmation_delays_new_risk(self):
        fresh = V10State(below_count=0, above_count=1)
        decision = decide(frame(), fresh)
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertIn("reentry_confirm", decision.notes)
        confirmed = V10State(below_count=0, above_count=3)
        self.assertEqual(decide(frame(), confirmed).regime, CALM)

    def test_below_count_accumulates_and_resets(self):
        state = V10State(below_count=0, above_count=10)
        low = frame(close=80, slow=90, fast=95, vol20=0.20)
        # dual_sma is satisfied (fast > slow) but price is under the slow SMA.
        first = decide(low, state, use_dual_sma=False, confirm_sessions=3)
        self.assertEqual(first.state.below_count, 1)
        self.assertEqual(first.regime, RISK_OFF)  # under slow SMA = no risk
        second = decide(low, first.state, use_dual_sma=False, confirm_sessions=3)
        self.assertEqual(second.state.below_count, 2)
        good = decide(frame(), second.state)
        self.assertEqual(good.state.below_count, 0)

    def test_dip_reentry_is_off_by_default_and_optional(self):
        # Established downtrend (already risk-off) with a washed-out bounce.
        deep = V10State(below_count=6, above_count=0)
        washout = frame(close=86.0, slow=90.0, fast=95.0, rsi=5.0, vol20=0.30)
        self.assertEqual(decide(washout, deep).regime, RISK_OFF)
        with_dip = decide(washout, deep, dip_enabled=True)
        self.assertEqual(with_dip.regime, DIP)
        self.assertEqual(with_dip.targets[0].ticker, "QLD")
        self.assertAlmostEqual(with_dip.targets[0].weight, 0.5)
        self.assertEqual(with_dip.targets[1].ticker, "BIL")
        self.assertAlmostEqual(with_dip.targets[1].weight, 0.5)

    def test_dip_will_not_catch_a_falling_knife(self):
        deep = V10State(below_count=8, above_count=0)
        knife = frame(close=80.0, slow=90.0, fast=95.0, rsi=3.0, vol20=0.35)
        self.assertEqual(decide(knife, deep, dip_enabled=True).regime, RISK_OFF)

    def test_not_ready_frame_stays_in_cash(self):
        decision = decide(frame(ready=False))
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertEqual(decision.targets[0].ticker, "BIL")

    def test_calm_blend_normalises_weights(self):
        decision = decide(frame(), calm_blend={"TQQQ": 0.6, "UPRO": 0.4})
        weights = {t.ticker: t.weight for t in decision.targets}
        self.assertAlmostEqual(sum(weights.values()), 1.0)
        self.assertAlmostEqual(weights["TQQQ"], 0.6)


# ---------------------------------------------------------------------------
# execution discipline
# ---------------------------------------------------------------------------


class V10ExecutionTests(SimpleTestCase):
    def _feed(self, days, prices=None):
        days = list(days)
        bars = {
            "QQQ": _rising_bars(300.0, 1.0, days),
            "TQQQ": _rising_bars(50.0, 0.5, days),
            "QLD": _rising_bars(60.0, 0.4, days),
            "BIL": _rising_bars(80.0, 0.0, days),
        }
        config = dict(DEFAULT_V10_CONFIG)
        config.update({"min_history": 5})
        return V10Feed(bars, config), bars

    def test_fills_happen_at_the_next_open_never_the_signal_close(self):
        days = _business_days(12)
        feed, bars = self._feed(days)
        # Force a single entry on the first decision, then hold TQQQ.
        calls = {"n": 0}

        def decision_fn(frame_, state):
            calls["n"] += 1
            if calls["n"] == 1:
                return generate_v10_decision(
                    frame_, state, {**DEFAULT_V10_CONFIG, "vol_calm": 9.9}
                )
            return generate_v10_decision(
                frame_, state, {**DEFAULT_V10_CONFIG, "vol_calm": 9.9}
            )

        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config=feed.config,
            ),
            decision_fn=decision_fn,
        )
        result = sim.run(days[0], days[-1])
        self.assertTrue(result.trades)
        first = result.trades[0]
        series = bars[first["ticker"]]
        # The decision is taken on days[0]'s close, so the fill can only be
        # days[1]'s open -- and the price must be that open, nudged by costs.
        self.assertEqual(first["date"], days[1])
        self.assertNotEqual(first["date"], days[0])
        self.assertAlmostEqual(first["reference_price"], series[1].open, places=6)
        self.assertGreaterEqual(first["price"], first["reference_price"])

    def test_no_wash_trades_while_the_target_is_unchanged(self):
        days = _business_days(12)
        feed, _ = self._feed(days)
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config=feed.config,
            ),
        )
        result = sim.run(days[0], days[-1])
        # Rises slowly, so once TQQQ is held the drift band must block churn.
        self.assertLessEqual(len(result.trades), 3)

    def test_never_runs_a_debit_balance_and_never_exceeds_one_x(self):
        days = _business_days(40)
        feed, _ = self._feed(days)
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config=feed.config,
            ),
        )
        result = sim.run(days[0], days[-1])
        self.assertGreaterEqual(min(row["cash"] for row in result.equity_curve), 0.0)
        self.assertLessEqual(
            max(row["gross_leverage"] for row in result.equity_curve), 1.0001
        )
        self.assertEqual(result.costs["margin_interest"], 0.0)
        self.assertLessEqual(result.diagnostics["max_gross_leverage_seen"], 1.0001)

    def test_doubling_costs_never_improves_the_result(self):
        days = _business_days(40)
        feed, _ = self._feed(days)
        base = CostModel()
        twice = CostModel(
            half_spread_bps=base.half_spread_bps * 2,
            max_half_spread_bps=base.max_half_spread_bps * 2,
            impact_coefficient_bps=base.impact_coefficient_bps * 2,
        )
        results = []
        for costs in (base, twice):
            sim = V10Simulator(
                feed,
                V10SimConfig(
                    initial_capital=Decimal("100000"),
                    start=days[0],
                    end=days[-1],
                    costs=costs,
                    strategy_config=feed.config,
                ),
            )
            results.append(sim.run(days[0], days[-1]))
        self.assertLessEqual(
            float(results[1].final_equity), float(results[0].final_equity)
        )

    def test_simulator_rejects_a_missing_benchmark(self):
        days = _business_days(10)
        feed, _ = self._feed(days)
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config=feed.config,
                benchmarks={"NOPE": "NOPE"},
            ),
        )
        result = sim.run(days[0], days[-1])
        self.assertEqual(result.benchmark, {})


class V10AccountingPrecisionTests(SimpleTestCase):
    """Regressions for the 16-year audit: marks, sizing, ticks, cash."""

    def _long(self, count=230, tqqq_start=50.0, tqqq_step=0.5, bil=80.0, qqq=300.0):
        """Enough sessions for the 200-day SMA to exist (slow_sma is fixed)."""
        days = _business_days(count)
        bars = {
            "QQQ": _rising_bars(qqq, 1.0, days),
            "TQQQ": _rising_bars(tqqq_start, tqqq_step, days),
            "BIL": _rising_bars(bil, 0.0, days),
        }
        return bars, days

    def _run(self, bars, days, costs=None, capital="100000", **overrides):
        config = dict(DEFAULT_V10_CONFIG)
        config.update({"min_history": 5})
        config.update(overrides)
        feed = V10Feed(bars, config)
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal(capital),
                start=days[0],
                end=days[-1],
                strategy_config=feed.config,
                costs=costs or CostModel(),
            ),
        )
        return sim.run(days[0], days[-1])

    def test_trim_uses_the_open_mark_not_the_execution_close(self):
        """A trim sized at the N+1 open must not read N+1's close."""
        base, days = self._long()
        signal = days[210]  # the close that asks for the 50/50 book
        execution = days[211]  # the open that must execute it

        def spiked_feed():
            bars = {ticker: list(rows) for ticker, rows in base.items()}
            bar = bars["TQQQ"][211]
            # Same open, 60% higher close on the session the trim executes in.
            bars["TQQQ"][211] = _Bar(
                bar.date, bar.open, bar.close * 1.6, bar.open * 0.99,
                bar.close * 1.6, bar.volume,
            )
            return bars

        def decision_fn(frame_, state):
            cfg = dict(DEFAULT_V10_CONFIG)
            cfg.update({"min_history": 5, "reentry_confirm": 0, "vol_calm": 9.9})
            if frame_ is not None and frame_.as_of >= signal:
                cfg["calm_blend"] = {"TQQQ": 0.5, "BIL": 0.5}
            return generate_v10_decision(frame_, state, cfg)

        def trims(bars):
            feed_cfg = dict(DEFAULT_V10_CONFIG)
            feed_cfg["min_history"] = 5
            feed = V10Feed(bars, feed_cfg)
            sim = V10Simulator(
                feed,
                V10SimConfig(
                    initial_capital=Decimal("100000"),
                    start=days[0],
                    end=days[-1],
                    strategy_config=feed_cfg,
                ),
                decision_fn=decision_fn,
            )
            sim.run(days[0], days[-1])
            return [
                t
                for t in sim.trades
                if t["ticker"] == "TQQQ"
                and t["side"] == "SELL"
                and t["date"] == execution
            ]

        quiet = trims(base)
        noisy = trims(spiked_feed())
        self.assertTrue(quiet, "the trim to 50% never happened")
        self.assertEqual(len(noisy), len(quiet))
        self.assertEqual(quiet[0]["quantity"], noisy[0]["quantity"])
        self.assertEqual(quiet[0]["price"], noisy[0]["price"])

    def test_cash_stays_positive_on_a_sub_dollar_quote_with_a_cent_tick(self):
        bars, days = self._long(tqqq_start=0.3669, tqqq_step=0.0004, qqq=3.0)
        # The default (cent) tick is deliberately harsh on a cheap quote: it
        # must still never push the account into debit or above 1.0x gross.
        result = self._run(bars, days, costs=CostModel(), capital="250000")
        self.assertGreaterEqual(min(row["cash"] for row in result.equity_curve), 0.0)
        self.assertLessEqual(
            max(row["gross_leverage"] for row in result.equity_curve), 1.0001
        )
        self.assertEqual(result.costs["margin_interest"], 0.0)

    def test_adjusted_marks_keep_sub_cent_precision(self):
        bars, days = self._long(tqqq_start=0.3669, tqqq_step=0.0, qqq=3.0)
        result = self._run(bars, days)
        held = result.diagnostics["final_positions"]["TQQQ"]
        self.assertAlmostEqual(held["last_price"], 0.3669, places=6)
        last = result.equity_curve[-1]
        self.assertAlmostEqual(
            last["long_value"], held["quantity"] * 0.3669, places=2
        )

    def test_price_tick_controls_fill_rounding(self):
        reference = Decimal("0.3669")
        adv = Decimal("50000000")
        cent = CostModel().execution_price(
            reference, is_buy=True, shares=1000, adv_usd=adv
        )
        fine = CostModel(price_tick=Decimal("0.000001")).execution_price(
            reference, is_buy=True, shares=1000, adv_usd=adv
        )
        # A cent tick turns 5 bps of modelled spread into ~85 bps of rounding.
        self.assertEqual(cent, Decimal("0.37"))
        self.assertLess(abs(fine - reference), Decimal("0.0002"))
        self.assertGreaterEqual(fine, reference)

    def test_buy_fill_never_exceeds_the_cash_on_hand(self):
        bars, days = self._long(tqqq_start=0.3669, tqqq_step=0.0004, qqq=3.0)
        result = self._run(bars, days, capital="10000")
        for trade in result.trades:
            if trade["side"] == "BUY":
                self.assertGreater(trade["notional"], 0)
        self.assertGreaterEqual(min(row["cash"] for row in result.equity_curve), 0.0)

    def test_a_prefix_run_is_identical_to_the_full_run(self):
        """Walk-forward invariant: stopping early cannot change earlier equity.

        A run over [start, mid] must reproduce the full run's curve through
        ``mid`` exactly.  If any indicator, size or fill read a bar after the
        run's end, the two curves would diverge.
        """

        bars, days = self._long(230)
        mid = days[210]
        full = self._run(bars, days)
        prefix = self._run(bars, days[:211])
        head = [row for row in full.equity_curve if row["date"] <= mid]
        self.assertEqual(len(head), len(prefix.equity_curve))
        for full_row, prefix_row in zip(head, prefix.equity_curve):
            self.assertEqual(full_row["date"], prefix_row["date"])
            self.assertAlmostEqual(full_row["equity"], prefix_row["equity"], places=6)
            self.assertAlmostEqual(full_row["cash"], prefix_row["cash"], places=6)
            self.assertEqual(full_row["regime"], prefix_row["regime"])


class V101UpgradeTests(SimpleTestCase):
    """V10.1: the re-entry clearance band plus the three inert switches."""

    def test_locked_config_has_the_clearance_and_inert_switches(self):
        cfg = DEFAULT_V10_CONFIG
        self.assertAlmostEqual(cfg["reentry_buffer"], 0.0125)
        self.assertEqual(cfg["exit_buffer"], 0.0)
        self.assertEqual(cfg["vol_band"], 0.0)
        self.assertEqual(cfg["risk_off_asset"], "BIL")
        self.assertFalse(cfg["risk_off_trend"])

    def test_reentry_clearance_filters_a_marginal_reclaim(self):
        state = V10State(below_count=0, above_count=5)
        marginal = frame(close=90.4, slow=90.0, fast=95.0, vol20=0.15)
        decision = decide(marginal, state)
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertIn("reentry_confirm", decision.notes)
        clear = frame(close=92.0, slow=90.0, fast=95.0, vol20=0.15)
        self.assertEqual(decide(clear, state).regime, CALM)
        # With the band off the marginal reclaim is good enough: the switch is
        # what changes the behaviour, not the state.
        self.assertEqual(decide(marginal, state, reentry_buffer=0.0).regime, CALM)

    def test_inside_clearance_band_does_not_exit_an_existing_calm_book(self):
        # #101: 401 vs SMA200 400 is inside the 1.25 % band, but it is still
        # *above* the SMA200 and no session ever closed below it.  A CALM book
        # must not be forced to cash by the re-entry confirmation gate.
        calm = V10State(regime=CALM, below_count=0, above_count=10)
        marginal = frame(close=401.0, slow=400.0, fast=405.0, vol20=0.15)
        decision = decide(marginal, calm)
        self.assertEqual(decision.regime, CALM)
        self.assertEqual(decision.targets[0].ticker, "TQQQ")
        self.assertEqual(decision.state.above_count, 0)
        self.assertEqual(decision.state.below_count, 0)
        self.assertNotIn("reentry_confirm", decision.notes)

    def test_five_consecutive_closes_below_sma_are_required_to_exit(self):
        # #101: the documented 5-session confirmation must actually run.  Each
        # close is only 0.25 % under the SMA200 but the counters accumulate.
        state = V10State(regime=CALM, below_count=0, above_count=10)
        low = frame(close=399.0, slow=400.0, fast=405.0, vol20=0.15)
        for expected in range(1, 5):
            decision = decide(low, state, use_dual_sma=False)
            self.assertEqual(decision.regime, CALM, decision.notes)
            self.assertEqual(decision.state.below_count, expected)
            state = decision.state
        final = decide(low, state, use_dual_sma=False)
        self.assertEqual(final.regime, RISK_OFF)
        self.assertIn("below_slow", final.notes)
        self.assertEqual(final.targets[0].ticker, "BIL")

    def test_reentry_after_a_confirmed_exit_still_needs_three_clear_closes(self):
        state = V10State(regime=RISK_OFF, below_count=5, above_count=0)
        inside = frame(close=401.0, slow=400.0, fast=405.0, vol20=0.15)
        decision = decide(inside, state)
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertIn("reentry_confirm", decision.notes)
        self.assertEqual(decision.state.above_count, 0)

        clear = frame(close=406.0, slow=400.0, fast=405.0, vol20=0.15)
        for expected in range(1, 3):
            decision = decide(clear, decision.state)
            self.assertEqual(decision.regime, RISK_OFF)
            self.assertEqual(decision.state.above_count, expected)
        decision = decide(clear, decision.state)
        self.assertEqual(decision.regime, CALM)

    def test_exit_buffer_delays_the_risk_off_counter(self):
        state = V10State(below_count=0, above_count=5)
        shallow = frame(close=89.5, slow=90.0, fast=95.0, vol20=0.15)
        self.assertEqual(decide(shallow, state, use_dual_sma=False).state.below_count, 1)
        buffered = decide(shallow, state, use_dual_sma=False, exit_buffer=0.02)
        self.assertEqual(buffered.state.below_count, 0)

    def test_exit_buffer_does_not_loosen_the_reentry_bar(self):
        state = V10State(below_count=0, above_count=5)
        # 1 % under the SMA200: outside a 2 % exit buffer, so not "below", but
        # still no reclaim -- the re-entry counter must reset, not increment.
        inside = frame(close=89.1, slow=90.0, fast=95.0, vol20=0.15)
        decision = decide(inside, state, exit_buffer=0.02)
        self.assertEqual(decision.regime, RISK_OFF)
        self.assertEqual(decision.state.above_count, 0)
        self.assertEqual(decision.state.below_count, 0)

    def test_vol_band_holds_the_rung_until_the_band_is_cleared(self):
        calm = V10State(below_count=0, above_count=5, ladder=0)
        self.assertEqual(decide(frame(vol20=0.21), calm, vol_band=0.02).regime, CALM)
        self.assertEqual(
            decide(frame(vol20=0.225), calm, vol_band=0.02).regime, ELEVATED
        )
        self.assertEqual(decide(frame(vol20=0.21), calm, vol_band=0.02).state.ladder, 0)
        elevated = V10State(below_count=0, above_count=5, ladder=1)
        self.assertEqual(
            decide(frame(vol20=0.19), elevated, vol_band=0.02).regime, ELEVATED
        )
        self.assertEqual(
            decide(frame(vol20=0.175), elevated, vol_band=0.02).regime, CALM
        )
        # Band off is the plain threshold ladder.
        self.assertEqual(decide(frame(vol20=0.21), calm).regime, ELEVATED)

    def test_defensive_sleeve_needs_its_own_uptrend(self):
        deep = V10State(below_count=8, above_count=0)
        washout = frame(close=80.0, slow=90.0, fast=85.0, vol20=0.30)
        up = replace(washout, def_ticker="GLD", def_above_slow=True)
        down = replace(washout, def_ticker="GLD", def_above_slow=False)
        self.assertEqual(
            decide(up, deep, risk_off_asset="GLD", risk_off_trend=True).targets[0].ticker,
            "GLD",
        )
        self.assertEqual(
            decide(down, deep, risk_off_asset="GLD", risk_off_trend=True).targets[0].ticker,
            "BIL",
        )
        off = decide(up, deep, risk_off_asset="GLD", risk_off_trend=False)
        self.assertEqual(off.targets[0].ticker, "BIL")


class V10DataGapTests(SimpleTestCase):
    """An unevaluable session must break the consecutive-session counters."""

    def test_missing_frame_resets_both_counters(self):
        state = V10State(below_count=4, above_count=2)
        gap = generate_v10_decision(None, state, dict(DEFAULT_V10_CONFIG))
        self.assertEqual(gap.regime, RISK_OFF)
        self.assertEqual(gap.state.above_count, 0)
        self.assertEqual(gap.state.below_count, 0)

    def test_not_ready_frame_resets_both_counters(self):
        state = V10State(below_count=4, above_count=2)
        gap = decide(frame(ready=False), state)
        self.assertEqual(gap.regime, RISK_OFF)
        self.assertEqual(gap.state.above_count, 0)
        self.assertEqual(gap.state.below_count, 0)

    def test_one_reclaim_after_a_gap_does_not_re_enter(self):
        # Before the reset this re-entered at 3x: the two pre-gap reclaims plus
        # the fresh one completed ``reentry_confirm`` on stale evidence.
        stale = V10State(below_count=0, above_count=2)
        gap = generate_v10_decision(None, stale, dict(DEFAULT_V10_CONFIG))
        reclaim = decide(frame(close=95.0, slow=90.0), gap.state)
        self.assertEqual(reclaim.regime, RISK_OFF)
        self.assertIn("reentry_confirm", reclaim.notes)
        self.assertEqual(reclaim.state.above_count, 1)

    def test_three_reclaims_after_a_gap_still_re_enter(self):
        state = generate_v10_decision(None, V10State(), dict(DEFAULT_V10_CONFIG)).state
        clear = frame(close=95.0, slow=90.0, vol20=0.15)
        for _ in range(2):
            state = decide(clear, state).state
        self.assertEqual(decide(clear, state).regime, CALM)


class V10FeedVolumeTests(SimpleTestCase):
    def test_volume_before_uses_the_prior_session_not_the_current_bar(self):
        # The fill cap is evaluated at the open; using the execution session's
        # full volume would be a look-ahead. The prior bar is the only volume
        # known at that point.
        from trading.services.v10_simulator import V10Feed

        days = _business_days(5)
        bars = {
            "QQQ": [
                _Bar(day, 1.0, 1.0, 1.0, 1.0, 1000 + index * 1000)
                for index, day in enumerate(days)
            ]
        }
        feed = V10Feed(bars)
        self.assertEqual(feed.volume_before("QQQ", days[0]), 0.0)
        self.assertEqual(feed.volume_before("QQQ", days[1]), 1000.0)
        self.assertEqual(feed.volume_before("QQQ", days[2]), 2000.0)


class V10SlotCadenceTests(SimpleTestCase):
    def test_slot_mode_is_single_by_default(self):
        decision = decide(frame())
        self.assertEqual([(t.ticker, t.weight) for t in decision.targets], [("TQQQ", 1.0)])

    def test_core_active_slot_split_is_opt_in(self):
        decision = decide(
            frame(),
            slot_mode="core_active",
            slot_core_asset="TQQQ",
            slot_active_asset="QQQ",
            slot_core_weight=0.60,
        )
        weights = {t.ticker: round(t.weight, 4) for t in decision.targets}
        self.assertEqual(weights, {"TQQQ": 0.6, "QQQ": 0.4})
        self.assertAlmostEqual(sum(weights.values()), 1.0)

    def test_core_active_slot_never_splits_cash(self):
        decision = decide(
            frame(close=80.0, slow=90.0, fast=85.0, vol20=0.30),
            slot_mode="core_active",
            slot_core_asset="TQQQ",
            slot_active_asset="QQQ",
        )
        self.assertEqual([(t.ticker, t.weight) for t in decision.targets], [("BIL", 1.0)])


class V10TargetTests(SimpleTestCase):
    def test_target_weights_are_fully_invested_and_single_position(self):
        for vol in (0.10, 0.26, 0.45):
            decision = decide(frame(vol20=vol))
            self.assertAlmostEqual(sum(t.weight for t in decision.targets), 1.0)
            self.assertEqual(len(decision.targets), 1)

    def test_cash_target_is_the_configured_proxy(self):
        decision = decide(frame(close=50, slow=90, fast=80, vol20=0.5))
        self.assertEqual(decision.targets, (V10Target("BIL", 1.0),))


class V10PartialConfigTests(SimpleTestCase):
    """An override mapping must merge over the locked defaults, not replace them."""

    def test_partial_override_keeps_every_other_threshold(self):
        # Before the merge this raised KeyError on the first missing key.
        decision = generate_v10_decision(
            frame(),
            V10State(below_count=0, above_count=10),
            {"reentry_buffer": 0.0},
        )
        self.assertEqual(decision.regime, CALM)
        self.assertEqual(decision.targets[0].ticker, "TQQQ")

    def test_feed_accepts_a_partial_config(self):
        days = _business_days(5)
        bars = {
            "QQQ": _rising_bars(300.0, 1.0, days),
            "TQQQ": _rising_bars(50.0, 0.5, days),
            "BIL": _rising_bars(80.0, 0.0, days),
        }
        feed = V10Feed(bars, {"min_history": 2})
        self.assertEqual(feed.config["min_history"], 2)
        self.assertEqual(feed.config["reentry_buffer"], 0.0125)
        self.assertEqual(feed.config["cash_asset"], "BIL")

    def test_simulator_default_config_is_not_shared_or_mutated(self):
        first = V10SimConfig()
        second = V10SimConfig()
        self.assertIsNot(first.strategy_config, second.strategy_config)
        self.assertIsNot(first.strategy_config, DEFAULT_V10_CONFIG)


class V10SessionClockTests(SimpleTestCase):
    """A date only one fund traded is not a V10 session."""

    @staticmethod
    def _flat(days, price=100.0, volume=1_000_000):
        return [
            _Bar(day, price, price * 1.01, price * 0.99, price, volume)
            for day in days
        ]

    def _feed(self):
        days = _business_days(10)
        stray = days[-1] + timedelta(days=3)  # a later weekday, QQQ absent
        while stray.weekday() >= 5:
            stray += timedelta(days=1)
        bars = {
            "QQQ": self._flat(days),
            "TQQQ": self._flat(days, 50.0),
            "BIL": self._flat(days + [stray], 80.0),
        }
        return bars, days, stray

    def test_sessions_between_defaults_to_the_regime_calendar(self):
        bars, days, stray = self._feed()
        feed = V10Feed(bars, {"min_history": 2})
        self.assertEqual(feed.sessions_between(days[0], stray), list(days))
        self.assertEqual(
            feed.sessions_between(days[0], stray, calendar="union"),
            sorted(days + [stray]),
        )
        with self.assertRaises(ValueError):
            feed.sessions_between(days[0], stray, calendar="nonsense")

    def test_simulator_does_not_run_a_stray_non_regime_session(self):
        bars, days, stray = self._feed()
        # min_history 0 keeps every session framed (no warm-up hole), so the
        # only possible decision error is the stray date itself.
        feed = V10Feed(bars, {"min_history": 0})
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=stray,
                strategy_config={"min_history": 0},
            ),
        )
        result = sim.run(days[0], stray)
        self.assertEqual(result.sessions, len(days))
        # The union clock used to add one session with no QQQ frame, which the
        # replay recorded as a decision error and a spurious cash day.
        self.assertEqual(result.diagnostics["decision_errors"], 0)


class V10ExecutionVolumeTests(SimpleTestCase):
    """A fill with no prior-session volume is refused, never sized off today."""

    def test_order_refused_when_the_prior_session_is_missing(self):
        days = _business_days(6)
        bars = {
            "QQQ": _rising_bars(300.0, 1.0, days),
            # TQQQ's first bar is days[2], so days[2] has no prior volume.
            "TQQQ": _rising_bars(50.0, 0.5, days[2:]),
            "BIL": _rising_bars(80.0, 0.0, days),
        }
        feed = V10Feed(bars, {"min_history": 2})
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config={"min_history": 2},
            ),
        )
        self.assertEqual(feed.volume_before("TQQQ", days[2]), 0.0)
        refused = sim._execute(
            "BUY", "TQQQ", days[2], 1, Decimal("50.0"), "TEST"
        )
        self.assertEqual(refused, 0)
        self.assertEqual(sim.trades, [])
        # One session later the prior volume is known and the same order fills.
        filled = sim._execute(
            "BUY", "TQQQ", days[3], 1, Decimal("50.0"), "TEST"
        )
        self.assertEqual(filled, 1)

    def test_simulator_default_fill_tick_is_micro_cent(self):
        # The simulator always reads an adjusted series; a one-cent default
        # would reintroduce the fake rounding slippage fixed in scorecard §14.
        self.assertEqual(V10SimConfig().costs.price_tick, Decimal("0.000001"))


class V10WarmupDiagnosticsTests(SimpleTestCase):
    def test_warmup_is_not_a_decision_error(self):
        days = _business_days(30)
        bars = {
            "QQQ": _rising_bars(300.0, 1.0, days),
            "TQQQ": _rising_bars(50.0, 0.5, days),
            "BIL": _rising_bars(80.0, 0.0, days),
        }
        feed = V10Feed(bars, {"min_history": 10})
        sim = V10Simulator(
            feed,
            V10SimConfig(
                initial_capital=Decimal("100000"),
                start=days[0],
                end=days[-1],
                strategy_config={"min_history": 10},
            ),
        )
        result = sim.run(days[0], days[-1])
        # The first 9 sessions have no frame by design (min_history=10 means
        # ten stored rows are required, so row 10 is the first evaluable one).
        # That is warm-up, not a data defect; counting it as an error made a
        # normal Time Machine run from the first stored bar report ~200
        # "decision errors".
        self.assertEqual(result.diagnostics["decision_errors"], 0)
        self.assertEqual(result.equity_curve[0]["regime"], RISK_OFF)
