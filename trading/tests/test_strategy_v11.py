"""Contract tests for Strategy V11's breadth engine and downside envelope.

V10.1 remains the live strategy and keeps its own tests.  These tests pin the
properties V11 must prove before it is even eligible for paper trading:
deterministic ranking, enforced sizing caps, a persisted drawdown breaker, a
stepped regime brake, corporate-action adjustment, point-in-time membership and
a walk-forward split that reports in-sample and out-of-sample separately.
"""

import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

from trading.services.execution_costs import CostModel
from trading.services.historical_simulator import (
    CorporateAction,
    Membership,
    V11Bar,
    V11Feed,
    V11SimConfig,
    V11Simulator,
    adjust_bars_for_corporate_actions,
    build_synthetic_snapshot,
    feed_from_snapshot,
    head_to_head,
    load_yahoo_csv,
    load_yahoo_snapshot,
    run_walk_forward,
)
from trading.services.strategy_v11 import (
    ACTION_EXIT,
    ACTION_PYRAMID,
    CASH,
    DEFENSIVE,
    DEFAULT_V11_CONFIG,
    EXTREME,
    HALTED,
    RiskLimitError,
    V11Candidate,
    V11Frame,
    V11State,
    V11Target,
    evaluate_position_risk,
    evaluate_regime_brake,
    generate_v11_decision,
    pyramid_add_fraction,
    score_candidates,
    select_positions,
    select_tactical,
    size_positions,
    size_tactical,
    tactical_candidates,
    update_drawdown_breaker,
    update_tactical_targets,
    validate_margin,
    validate_targets,
)


SECTORS = (
    "Technology",
    "Financials",
    "Healthcare",
    "Energy",
    "Industrials",
    "Utilities",
    "Consumer Defensive",
)


def candidate(ticker, sector="Technology", *, ret=0.10, vol=0.20, **overrides):
    payload = dict(
        ticker=ticker,
        sector=sector,
        close=120.0,
        sma200=100.0,
        sma50=110.0,
        ret_21=ret,
        ret_63=ret,
        ret_126=ret,
        ret_252=ret,
        vol_63=vol,
        atr_pct=0.02,
        dollar_volume=50_000_000.0,
        roe=0.15,
        debt_to_equity=0.40,
        gross_margin_stability=0.80,
        positive_earnings=True,
    )
    payload.update(overrides)
    return V11Candidate(**payload)


def candidate_set(count=30, *, same_sector=False, vol=0.20):
    rows = []
    for index in range(count):
        sector = SECTORS[0] if same_sector else SECTORS[index % len(SECTORS)]
        rows.append(
            candidate(
                f"T{index:02d}",
                sector,
                ret=0.08 + 0.001 * index,
                vol=vol + 0.001 * (index % 3),
            )
        )
    return rows


def frame(candidates, *, equity=100_000.0, close=105.0, sma=100.0, vol=0.18, as_of=None):
    return V11Frame(
        as_of=as_of or date(2022, 6, 1),
        market_close=close,
        market_sma200=sma,
        market_vol20=vol,
        candidates=tuple(candidates),
        equity=equity,
    )


class V11RankingTests(SimpleTestCase):
    def test_ranking_is_deterministic_for_shuffled_input(self):
        rows = candidate_set(20)
        first = score_candidates(rows)
        second = score_candidates(list(reversed(rows)))
        self.assertEqual(
            [row.candidate.ticker for row in first],
            [row.candidate.ticker for row in second],
        )
        self.assertEqual([row.rank for row in first], list(range(20)))

    def test_exact_ties_break_alphabetically_by_ticker(self):
        rows = [
            candidate("ZZZ", ret=0.12, vol=0.20, roe=0.15),
            candidate("AAA", ret=0.12, vol=0.20, roe=0.15),
            candidate("MMM", ret=0.12, vol=0.20, roe=0.15),
        ]
        ranked = score_candidates(rows)
        self.assertEqual([row.candidate.ticker for row in ranked], ["AAA", "MMM", "ZZZ"])

    def test_weak_trend_and_low_quality_rank_below_strong_names(self):
        strong = candidate("STRONG", ret=0.25, vol=0.16, roe=0.25, debt_to_equity=0.10)
        weak = candidate(
            "WEAK",
            ret=-0.10,
            vol=0.45,
            roe=-0.05,
            debt_to_equity=2.0,
            positive_earnings=False,
            close=90.0,
            sma50=80.0,
        )
        ranked = score_candidates([weak, strong])
        self.assertEqual(ranked[0].candidate.ticker, "STRONG")
        self.assertGreater(ranked[0].composite, ranked[1].composite)

    def test_unclipped_momentum_keeps_strong_movers_ordered(self):
        rows = [
            candidate("AAA", ret=0.31),
            candidate("BBB", ret=0.60),
            candidate("CCC", ret=0.90),
        ]
        cfg = {
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
        }
        ranked = score_candidates(rows, cfg)
        self.assertEqual(
            [row.candidate.ticker for row in ranked], ["CCC", "BBB", "AAA"]
        )

    def test_momentum_acceleration_prefers_the_accelerating_name(self):
        # Same 63-session return; AAA's gain is more recent (lower ret_84) so
        # its 63-session momentum accelerated over the last 21 sessions.
        rows = [
            candidate("AAA", ret_21=0.10, ret_63=0.30, ret_84=0.30),
            candidate("BBB", ret_21=0.30, ret_63=0.30, ret_84=0.60),
        ]
        base = {
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_blend": {"63": 1.0},
            "momentum_clip": False,
        }
        flat = score_candidates(rows, base)
        self.assertEqual([row.candidate.ticker for row in flat], ["AAA", "BBB"])
        accelerating = score_candidates(
            rows, dict(base, momentum_acceleration_weight=1.0)
        )
        self.assertEqual(
            [row.candidate.ticker for row in accelerating], ["AAA", "BBB"]
        )
        self.assertGreater(
            accelerating[0].composite - accelerating[1].composite,
            flat[0].composite - flat[1].composite,
        )

    def test_rank_weighting_favours_the_top_ranked_name(self):
        rows = [
            candidate("AAA", ret=0.90),
            candidate("BBB", ret=0.60),
            candidate("CCC", ret=0.31),
            candidate("DDD", ret=0.10),
        ]
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "weighting": "rank",
            "max_sector_weight": 1.0,
            "max_position_weight": 0.50,
            "kelly_cap": 0.50,
            "vol_target": 1.0,
            "vol_cap": 1.0,
        }
        ranked = score_candidates(rows, cfg)
        targets = {target.ticker: target.weight for target in size_positions(ranked, 1.0, cfg)}
        self.assertGreater(targets["AAA"], targets["DDD"])

    def test_momentum_blend_and_skip_month_lookbacks(self):
        rows = [
            candidate("FAST", ret=0.10, ret_42=0.90, ret_12_1=0.05),
            candidate("SLOW", ret=0.20, ret_42=0.10, ret_12_1=0.50),
        ]
        cfg = {
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_blend": {"42": 1.0},
            "momentum_clip": False,
        }
        ranked = score_candidates(rows, cfg)
        self.assertEqual(ranked[0].candidate.ticker, "FAST")
        cfg["momentum_blend"] = {"12_1": 1.0}
        ranked = score_candidates(rows, cfg)
        self.assertEqual(ranked[0].candidate.ticker, "SLOW")

    def test_trend_gate_leaves_failed_names_in_cash(self):
        rows = [
            candidate("UP", ret=0.20, ret_126=0.10, close=120.0, sma200=100.0),
            candidate("BELOW", ret=0.40, ret_126=0.10, close=90.0, sma200=100.0),
            candidate("NEG", ret=0.50, ret_126=-0.05, close=120.0, sma200=100.0),
        ]
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "target_positions": 2,
            "min_positions": 1,
            "trend_gate": True,
            "trend_gate_return": "126",
        }
        selected = select_positions(score_candidates(rows, cfg), cfg)
        self.assertEqual([row.candidate.ticker for row in selected], ["UP"])

    def test_overnight_drift_gate_keeps_only_positive_overnight_names(self):
        rows = [
            candidate(
                "POS", ret=0.20, ret_126=0.10, overnight_drift_21=0.001
            ),
            candidate(
                "NEG", ret=0.30, ret_126=0.10, overnight_drift_21=-0.001
            ),
        ]
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "target_positions": 2,
            "min_positions": 1,
            "trend_gate": True,
            "trend_gate_return": "126",
            "overnight_drift_gate": True,
            "overnight_drift_window": 21,
        }
        selected = select_positions(score_candidates(rows, cfg), cfg)
        self.assertEqual([row.candidate.ticker for row in selected], ["POS"])

    def test_max_names_per_sector_limits_a_single_sector_book(self):
        rows = candidate_set(8, same_sector=True)
        cfg = {
            **DEFAULT_V11_CONFIG,
            "target_positions": 5,
            "min_positions": 3,
            "max_names_per_sector": 2,
        }
        selected = select_positions(score_candidates(rows), cfg)
        self.assertEqual(len(selected), 2)

    def test_volatility_aware_rank_prefers_the_calmer_name(self):
        rows = [
            candidate("HOT", ret=0.30, vol=0.60),
            candidate("CALM", ret=0.30, vol=0.20),
        ]
        cfg = {
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "rank_metric": "momentum_vol",
        }
        ranked = score_candidates(rows, cfg)
        self.assertEqual(ranked[0].candidate.ticker, "CALM")


class V11SizingTests(SimpleTestCase):
    def test_gross_never_exceeds_cash_only_cap(self):
        cfg = {**DEFAULT_V11_CONFIG, "cash_only": True}
        ranked = score_candidates(candidate_set(25))
        targets = size_positions(ranked, 1.00, cfg)
        self.assertLessEqual(sum(target.weight for target in targets), 1.0 + 1e-9)
        for target in targets:
            self.assertLessEqual(target.weight, DEFAULT_V11_CONFIG["max_position_weight"] + 1e-9)

    def test_inverse_vol_sizing_gives_high_vol_names_smaller_weights(self):
        ranked = score_candidates(
            [
                candidate("LOWVOL", "Technology", vol=0.12),
                candidate("HIGHVOL", "Financials", vol=0.55),
            ]
        )
        targets = {target.ticker: target.weight for target in size_positions(ranked, 0.10)}
        self.assertGreater(targets["LOWVOL"], targets["HIGHVOL"])

    def test_kelly_cap_binds_a_high_volatility_name(self):
        ranked = score_candidates([candidate("HOT", "Technology", ret=1.0, vol=0.80)])
        targets = size_positions(ranked, 1.0)
        self.assertTrue(targets)
        self.assertLessEqual(
            targets[0].weight, DEFAULT_V11_CONFIG["kelly_cap"] + 1e-9
        )

    def test_sector_cap_binds_when_every_name_is_one_bet(self):
        ranked = score_candidates(candidate_set(25, same_sector=True))
        targets = size_positions(ranked, 1.25)
        sector_weight = sum(target.weight for target in targets)
        self.assertLessEqual(
            sector_weight, DEFAULT_V11_CONFIG["max_sector_weight"] + 1e-9
        )

    def test_one_point_two_five_hard_cap_rejects_a_breach(self):
        ranked = score_candidates(candidate_set(30))
        with self.assertRaises(RiskLimitError):
            size_positions(ranked, 1.30)
        with self.assertRaises(RiskLimitError):
            validate_targets(
                [V11Target("A", "Technology", 1.30)],
                {"A": "Technology"},
            )

    def test_cash_only_mode_rejects_margin(self):
        cfg = {**DEFAULT_V11_CONFIG, "cash_only": True}
        with self.assertRaises(RiskLimitError):
            validate_margin(1.10, cfg)
        self.assertEqual(validate_margin(1.0, cfg), 1.0)

    def test_margin_limit_allows_but_caps_leverage(self):
        cfg = {**DEFAULT_V11_CONFIG, "max_gross": 1.25, "margin_limit": 0.25}
        self.assertEqual(validate_margin(1.25, cfg), 1.25)
        with self.assertRaises(RiskLimitError):
            validate_margin(1.26, cfg)

    def test_sector_breach_is_rejected_not_clamped(self):
        targets = [
            V11Target("A", "Technology", 0.20),
            V11Target("B", "Technology", 0.20),
        ]
        with self.assertRaises(RiskLimitError):
            validate_targets(targets, {"A": "Technology", "B": "Technology"})

    def test_defensive_sleeve_parks_unused_weight_in_tlt(self):
        rows = [
            candidate("AAA", ret=0.20, ret_126=0.20),
            candidate("BBB", "Financials", ret=0.15, ret_126=0.15),
            candidate("TLT", "US Treasuries", ret=0.02, ret_126=0.02),
        ]
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "cash_only": True,
            "max_gross": 1.0,
            "target_positions": 3,
            "min_positions": 1,
            "max_position_weight": 0.40,
            "kelly_cap": 0.40,
            "vol_target": 1.0,
            "vol_cap": 1.0,
            "trend_gate": True,
            "trend_gate_return": "126",
            "defensive_ticker": "TLT",
        }
        decision = generate_v11_decision(frame(rows), V11State(), cfg)
        sleeves = [target for target in decision.targets if target.ticker == "TLT"]
        self.assertEqual(len(sleeves), 1)
        self.assertEqual(sleeves[0].reason, "defensive_sleeve")


class V11BreakerTests(SimpleTestCase):
    def test_missing_baseline_is_initialised_without_tripping(self):
        state = V11State()
        decision = update_drawdown_breaker(state, 100_000.0)
        self.assertEqual(decision.baseline, 100_000.0)
        self.assertFalse(decision.tripped)
        self.assertFalse(decision.halted)
        self.assertEqual(state.breaker_baseline, 100_000.0)

    def test_drawdown_trips_and_halts_new_entries(self):
        state = V11State(breaker_baseline=100_000.0)
        decision = update_drawdown_breaker(state, 85_000.0)
        self.assertTrue(decision.tripped)
        self.assertTrue(decision.halted)
        self.assertEqual(decision.gross_multiplier, 0.50)
        self.assertAlmostEqual(decision.drawdown, 0.15)

    def test_halted_book_does_not_open_new_names(self):
        state = V11State(
            breaker_baseline=100_000.0,
            breaker_tripped=True,
            halt_new_entries=True,
        )
        decision = generate_v11_decision(
            frame(candidate_set(20), equity=80_000.0), state, held=set()
        )
        self.assertEqual(decision.targets, ())
        self.assertEqual(decision.regime, HALTED)
        self.assertIn("entries_halted", decision.notes)

    def test_recovery_releases_the_breaker(self):
        state = V11State(
            breaker_baseline=100_000.0,
            breaker_tripped=True,
            halt_new_entries=True,
        )
        decision = update_drawdown_breaker(state, 96_000.0)
        self.assertTrue(decision.recovered)
        self.assertFalse(decision.tripped)
        self.assertFalse(decision.halted)
        self.assertEqual(decision.gross_multiplier, 1.0)

    def test_new_high_resets_the_baseline(self):
        state = V11State(breaker_baseline=100_000.0)
        decision = update_drawdown_breaker(state, 120_000.0)
        self.assertEqual(decision.baseline, 120_000.0)
        self.assertFalse(decision.tripped)

    def test_review_resets_a_stuck_halt_after_the_cooloff(self):
        cfg = {**DEFAULT_V11_CONFIG, "breaker_review_sessions": 3}
        state = V11State(breaker_baseline=100_000.0)
        update_drawdown_breaker(state, 80_000.0, cfg)
        update_drawdown_breaker(state, 80_000.0, cfg)
        decision = update_drawdown_breaker(state, 80_000.0, cfg)
        self.assertTrue(decision.recovered)
        self.assertFalse(decision.halted)
        self.assertEqual(decision.baseline, 80_000.0)
        self.assertIn("breaker_review_reset", decision.notes)


class V11RegimeBrakeTests(SimpleTestCase):
    def test_above_sma200_is_full_exposure(self):
        brake = evaluate_regime_brake(110.0, 100.0, 0.15)
        self.assertEqual(brake.step, 4)
        self.assertEqual(brake.multiplier, 1.0)
        self.assertFalse(brake.extreme)

    def test_steps_down_instead_of_jumping_to_cash(self):
        shallow = evaluate_regime_brake(99.0, 100.0, 0.18)
        middle = evaluate_regime_brake(96.0, 100.0, 0.18)
        deep = evaluate_regime_brake(92.0, 100.0, 0.18)
        very_deep = evaluate_regime_brake(85.0, 100.0, 0.18)
        self.assertEqual(shallow.multiplier, 0.75)
        self.assertEqual(middle.multiplier, 0.50)
        self.assertEqual(deep.multiplier, 0.25)
        self.assertEqual(very_deep.multiplier, 0.25)
        for brake in (shallow, middle, deep, very_deep):
            self.assertGreater(brake.multiplier, 0.0)
            self.assertFalse(brake.extreme)

    def test_extreme_branch_can_force_cash(self):
        panic_vol = evaluate_regime_brake(99.0, 100.0, 0.70)
        crash_trend = evaluate_regime_brake(70.0, 100.0, 0.20)
        self.assertTrue(panic_vol.extreme)
        self.assertTrue(crash_trend.extreme)
        self.assertEqual(panic_vol.multiplier, 0.0)
        self.assertEqual(crash_trend.multiplier, 0.0)

    def test_generator_holds_a_partial_book_below_the_trend(self):
        decision = generate_v11_decision(
            frame(candidate_set(20), close=96.0, sma=100.0, vol=0.18),
            V11State(breaker_baseline=100_000.0),
        )
        self.assertEqual(decision.regime, DEFENSIVE)
        self.assertGreater(decision.gross_target, 0.0)
        self.assertLessEqual(decision.gross_target, 1.25 * 0.50 + 1e-9)

    def test_generator_goes_to_cash_on_extreme(self):
        decision = generate_v11_decision(
            frame(candidate_set(20), close=99.0, sma=100.0, vol=0.80),
            V11State(breaker_baseline=100_000.0),
        )
        self.assertEqual(decision.regime, EXTREME)
        self.assertEqual(decision.targets, ())


class V11PositionRiskTests(SimpleTestCase):
    def test_atr_stop_fires(self):
        risk = evaluate_position_risk(100.0, 85.0, 5.0, 105.0, 10)
        self.assertEqual(risk.action, ACTION_EXIT)
        self.assertIn(risk.reason, {"atr_stop", "trailing_stop", "max_loss"})

    def test_winner_pyramids_after_threshold(self):
        risk = evaluate_position_risk(100.0, 125.0, 3.0, 126.0, 30)
        self.assertEqual(risk.action, ACTION_PYRAMID)
        self.assertGreater(risk.add_fraction, 0.0)
        self.assertGreater(pyramid_add_fraction(100.0, 125.0), 0.0)

    def test_loser_is_held_until_the_stop(self):
        risk = evaluate_position_risk(100.0, 97.0, 3.0, 102.0, 5)
        self.assertEqual(risk.action, "HOLD")


class V11CorporateActionTests(SimpleTestCase):
    def test_split_adjusts_the_past_so_returns_have_no_cliff(self):
        bars = [
            V11Bar(date(2014, 6, 5), 700, 710, 690, 700, 1_000),
            V11Bar(date(2014, 6, 6), 700, 720, 695, 710, 1_000),
            V11Bar(date(2014, 6, 9), 101, 102, 99, 100, 7_000),
        ]
        adjusted = adjust_bars_for_corporate_actions(
            bars, [CorporateAction(date(2014, 6, 9), "split", ratio=7.0)]
        )
        self.assertAlmostEqual(adjusted[0].close, 100.0)
        self.assertAlmostEqual(adjusted[1].close, 710.0 / 7.0)
        self.assertAlmostEqual(adjusted[2].close, 100.0)
        self.assertGreater(adjusted[0].volume, bars[0].volume)

    def test_dividend_adjustment_removes_the_ex_date_drop(self):
        bars = [
            V11Bar(date(2022, 1, 3), 100, 101, 99, 100, 1_000),
            V11Bar(date(2022, 1, 4), 99, 100, 98, 99, 1_000),
        ]
        adjusted = adjust_bars_for_corporate_actions(
            bars, [CorporateAction(date(2022, 1, 4), "dividend", cash=1.0)]
        )
        self.assertAlmostEqual(adjusted[0].close, 99.0)


class V11SurvivorshipTests(SimpleTestCase):
    def _feed(self):
        days = [date(2020, 1, 1) + timedelta(days=index) for index in range(300)]
        bars = {
            "SPY": [V11Bar(day, 100, 101, 99, 100, 1_000_000) for day in days],
            "LIVE": [V11Bar(day, 50, 51, 49, 50, 100_000) for day in days],
            "DEAD": [V11Bar(day, 40, 41, 39, 40, 100_000) for day in days],
        }
        membership = {
            "SPY": Membership("SPY", days[0], days[-1]),
            "LIVE": Membership("LIVE", days[0], days[-1]),
            "DEAD": Membership("DEAD", days[0], days[4]),
        }
        return V11Feed(
            bars,
            {"LIVE": "Technology", "DEAD": "Industrials", "SPY": "ETF"},
            membership,
            config={**DEFAULT_V11_CONFIG, "min_history": 2},
            regime_ticker="SPY",
        )

    def test_delisted_name_leaves_the_universe_on_its_end_date(self):
        feed = self._feed()
        before = feed.active_tickers(date(2020, 1, 5))
        after = feed.active_tickers(date(2020, 1, 6))
        self.assertIn("DEAD", before)
        self.assertNotIn("DEAD", after)
        self.assertIn("LIVE", after)

    def test_delisted_name_cannot_be_a_later_candidate(self):
        feed = self._feed()
        later = date(2020, 9, 1)
        self.assertIsNone(feed._candidate("DEAD", later))
        self.assertIsNotNone(feed._candidate("LIVE", later))


class V11TacticalSleeveTests(SimpleTestCase):
    def _scored(self, rows, rule):
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "tactical_enabled": True,
            "tactical_rule": rule,
        }
        return score_candidates(rows, cfg), cfg

    def test_tactical_rules_rank_as_documented(self):
        rows = [
            candidate(
                "TOP",
                close=125.0,
                sma50=110.0,
                sma200=100.0,
                ret_10=0.30,
                ret_5=-0.02,
                high_20=120.0,
            ),
            candidate(
                "MID",
                close=120.0,
                sma50=110.0,
                sma200=100.0,
                ret_10=0.15,
                ret_5=-0.08,
                high_20=125.0,
            ),
            candidate(
                "WEAK",
                close=90.0,
                sma50=110.0,
                sma200=100.0,
                ret_10=0.40,
                ret_5=-0.20,
                high_20=95.0,
            ),
        ]
        scored, cfg = self._scored(rows, "momentum10")
        self.assertEqual(
            [row.candidate.ticker for row in tactical_candidates(scored, cfg)],
            ["TOP", "MID"],
        )
        cfg["tactical_rule"] = "reversal"
        self.assertEqual(
            [row.candidate.ticker for row in tactical_candidates(scored, cfg)][
                :2
            ],
            ["MID", "TOP"],
        )
        cfg["tactical_rule"] = "breakout"
        self.assertEqual(
            [row.candidate.ticker for row in tactical_candidates(scored, cfg)],
            ["TOP"],
        )
        cfg["tactical_rule"] = "earnings_drift"
        self.assertEqual(
            [row.candidate.ticker for row in tactical_candidates(scored, cfg)],
            ["TOP"],
        )

    def test_tactical_sizing_respects_the_fixed_sleeve_budget(self):
        scored, cfg = self._scored(candidate_set(8), "momentum10")
        chosen = select_tactical(scored, cfg, limit=5)
        targets = size_tactical(
            chosen, 0.40, {**cfg, "max_position_weight": 0.50}
        )
        self.assertEqual(len(targets), 5)
        self.assertAlmostEqual(sum(target.weight for target in targets), 0.40, places=9)
        self.assertTrue(all(target.reason == "tactical" for target in targets))
        self.assertTrue(
            all(target.weight <= float(cfg["max_position_weight"]) for target in targets)
        )

    def _momentum_rows(self, values):
        return [
            candidate(
                f"T{index:02d}",
                SECTORS[index % len(SECTORS)],
                close=120.0,
                sma50=110.0,
                sma200=100.0,
                ret_10=value,
                high_20=110.0,
            )
            for index, value in enumerate(values)
        ]

    def test_tactical_hold_countdown_and_stop_drop_the_name(self):
        rows = self._momentum_rows([0.10 + index * 0.001 for index in range(8)])
        scored, cfg = self._scored(rows, "momentum10")
        cfg.update(
            {
                "tactical_positions": 3,
                "tactical_hold_sessions": 2,
                "tactical_rebalance_sessions": 1,
                "tactical_stop_pct": 0.05,
            }
        )
        state = V11State()
        first = update_tactical_targets(scored, state, cfg, gross_target=0.30)
        self.assertEqual(len(first), 3)
        self.assertEqual(set(state.tactical_remaining.values()), {2})
        second = update_tactical_targets(scored, state, cfg, gross_target=0.30)
        self.assertEqual(len(second), 3)
        self.assertEqual(set(state.tactical_remaining.values()), {1})
        held = tuple(state.tactical_tickers)
        state.tactical_entry_price[held[0]] = 1000.0
        third = update_tactical_targets(scored, state, cfg, gross_target=0.30)
        self.assertNotIn(held[0], {target.ticker for target in third})

    def test_tactical_cadence_waits_before_adding_a_new_name(self):
        rows = self._momentum_rows([0.01 * index for index in range(8)])
        scored, cfg = self._scored(rows, "momentum10")
        cfg.update(
            {
                "tactical_positions": 1,
                "tactical_hold_sessions": 10,
                "tactical_rebalance_sessions": 2,
            }
        )
        state = V11State()
        update_tactical_targets(scored, state, cfg, gross_target=0.20)
        self.assertEqual(state.tactical_tickers, ("T07",))
        faster = self._momentum_rows(
            [1.0 if index == 0 else 0.01 * index for index in range(8)]
        )
        scored_fast = score_candidates(
            faster, {**cfg, "tactical_rule": "momentum10"}
        )
        update_tactical_targets(
            scored_fast, state, cfg, gross_target=0.20, exclude={"T07"}
        )
        self.assertEqual(state.tactical_tickers, ())
        update_tactical_targets(scored_fast, state, cfg, gross_target=0.20)
        self.assertEqual(state.tactical_tickers, ("T00",))

    def test_barbell_generator_splits_gross_and_stays_cash_only(self):
        rows = self._momentum_rows(
            [0.05 + 0.001 * index for index in range(30)]
        )
        cfg = {
            **DEFAULT_V11_CONFIG,
            "factor_weights": {"trend": 0.0, "momentum": 1.0, "quality": 0.0},
            "momentum_weights": (0.0, 1.0, 0.0, 0.0),
            "momentum_clip": False,
            "weighting": "rank",
            "cash_only": True,
            "max_gross": 1.0,
            "min_positions": 5,
            "target_positions": 5,
            "max_positions": 8,
            "max_position_weight": 0.50,
            "max_sector_weight": 0.50,
            "kelly_cap": 0.50,
            "vol_target": 0.40,
            "vol_cap": 0.60,
            "selection_rebalance_sessions": 21,
            "tactical_enabled": True,
            "tactical_weight": 0.40,
            "tactical_rule": "momentum10",
            "tactical_positions": 5,
        }
        decision = generate_v11_decision(
            frame(rows, close=105.0, sma=100.0, vol=0.18), V11State(), cfg
        )
        core = [t for t in decision.targets if t.reason != "tactical"]
        tactical = [t for t in decision.targets if t.reason == "tactical"]
        self.assertEqual(len(core), 5)
        self.assertGreaterEqual(len(tactical), 3)
        self.assertLessEqual(sum(t.weight for t in decision.targets), 1.0 + 1e-9)
        self.assertAlmostEqual(sum(t.weight for t in tactical), 0.40, places=6)
        self.assertLessEqual(decision.state.last_gross, 1.0 + 1e-9)
        payload = decision.state.to_dict()
        round_trip = V11State.from_dict(payload)
        self.assertEqual(round_trip.tactical_tickers, decision.state.tactical_tickers)
        self.assertEqual(
            round_trip.tactical_remaining, decision.state.tactical_remaining
        )


class V11WalkForwardTests(SimpleTestCase):
    def test_in_sample_and_out_of_sample_are_reported_separately(self):
        snapshot = build_synthetic_snapshot(date(2010, 1, 1), date(2011, 12, 31))
        feed = feed_from_snapshot(snapshot)
        split = date(2011, 1, 3)
        result = run_walk_forward(
            feed,
            split,
            V11SimConfig(
                initial_capital=Decimal("250000"),
                start=date(2010, 1, 4),
                end=date(2011, 12, 30),
                strategy_config=feed.config,
            ),
            start=date(2010, 1, 4),
            end=date(2011, 12, 30),
        )
        self.assertLess(result.in_sample.end, split)
        self.assertGreaterEqual(result.out_of_sample.start, split)
        self.assertIn("cagr_pct", result.in_sample.metrics)
        self.assertIn("cagr_pct", result.out_of_sample.metrics)
        payload = result.to_dict()
        self.assertIn("in_sample", payload)
        self.assertIn("out_of_sample", payload)
        self.assertNotEqual(payload["in_sample"], payload["out_of_sample"])

    def test_head_to_head_requires_cagr_sharpe_and_drawdown(self):
        class Result:
            def __init__(self, cagr, sharpe, dd):
                self.metrics = {
                    "cagr_pct": cagr,
                    "sharpe": sharpe,
                    "max_drawdown_pct": dd,
                }

        passing = head_to_head(
            Result(18.0, 1.2, 22.0), Result(12.0, 0.9, 30.0), max_drawdown_limit=0.30
        )
        self.assertTrue(passing.eligible)
        failing = head_to_head(
            Result(18.0, 1.2, 34.0), Result(12.0, 0.9, 30.0), max_drawdown_limit=0.30
        )
        self.assertFalse(failing.eligible)
        self.assertIn("max_drawdown_above_limit", failing.reasons)


class V11SimulatorTests(SimpleTestCase):
    def test_simulator_models_costs_and_never_breaches_gross_cap(self):
        snapshot = build_synthetic_snapshot(date(2010, 1, 1), date(2011, 6, 30))
        feed = feed_from_snapshot(snapshot)
        config = V11SimConfig(
            initial_capital=Decimal("250000"),
            start=date(2010, 1, 4),
            end=date(2011, 6, 30),
            strategy_config=feed.config,
            costs=CostModel(
                commission_per_share=Decimal("0.005"),
                min_commission=Decimal("1.00"),
                price_tick=Decimal("0.000001"),
            ),
        )
        result = V11Simulator(feed, config).run()
        self.assertGreater(result.costs["commission"], 0.0)
        self.assertGreater(result.costs["slippage"], 0.0)
        self.assertLessEqual(
            result.metrics["max_gross_leverage"], 1.25 + 1e-9
        )
        self.assertIn("margin_interest", result.costs)
        self.assertIn("borrow", result.costs)
        self.assertGreater(result.metrics["sessions"], 200)
        self.assertTrue(result.equity_curve)


class V11YahooLoaderTests(SimpleTestCase):
    def _write(self, root, ticker, rows, header):
        path = root / f"{ticker}.csv"
        lines = [",".join(header)]
        for row in rows:
            lines.append(",".join(str(value) for value in row))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_loader_uses_adjusted_close_and_keeps_real_inception(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._write(
                root,
                "AAA",
                [
                    ("2020-01-02", 100, 110, 90, 100, 50, 1000),
                    ("2020-01-03", 102, 112, 92, 102, 51, 2000),
                ],
                ("date", "open", "high", "low", "close", "adjclose", "volume"),
            )
            self._write(
                root,
                "SPY",
                [
                    ("2019-01-02", 200, 210, 190, 200, 100, 3000),
                    ("2020-01-02", 210, 220, 200, 210, 105, 4000),
                ],
                ("date", "open", "high", "low", "close", "adjclose", "volume"),
            )
            snapshot = load_yahoo_snapshot(root, tickers=("AAA", "SPY"))
        first = snapshot.bars["AAA"][0]
        self.assertAlmostEqual(first.close, 50.0)
        self.assertAlmostEqual(first.open, 50.0)
        self.assertAlmostEqual(first.high, 55.0)
        self.assertAlmostEqual(first.low, 45.0)
        self.assertEqual(first.volume, 1000)
        self.assertEqual(snapshot.membership["AAA"].start, date(2020, 1, 2))
        self.assertEqual(snapshot.membership["SPY"].start, date(2019, 1, 2))
        self.assertNotIn(date(2019, 1, 2), [bar.date for bar in snapshot.bars["AAA"]])

    def test_loader_repairs_a_swapped_adjclose_volume_header(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = self._write(
                root,
                "SWAP",
                [
                    ("2020-01-02", 100, 110, 90, 100, 1000, 50),
                    ("2020-01-03", 102, 112, 92, 102, 2000, 51),
                ],
                ("date", "open", "high", "low", "close", "adjclose", "volume"),
            )
            bars = load_yahoo_csv(path)
        self.assertAlmostEqual(bars[0].close, 50.0)
        self.assertEqual(bars[0].volume, 1000)
        self.assertAlmostEqual(bars[1].close, 51.0)
        self.assertEqual(bars[1].volume, 2000)


class V11NoLookaheadTests(SimpleTestCase):
    def _frame(self, *, mutate_future):
        days = [date(2020, 1, 1) + timedelta(days=index) for index in range(280)]
        spy = [100.0 * (1.0 + 0.001 * index) for index in range(280)]
        stock = [50.0 * (1.0 + 0.002 * index) for index in range(280)]
        if mutate_future:
            spy = [
                value * (8.0 if index >= 256 else 1.0)
                for index, value in enumerate(spy)
            ]
            stock = [
                value * (8.0 if index >= 256 else 1.0)
                for index, value in enumerate(stock)
            ]
        bars = {
            "SPY": [
                V11Bar(day, value, value * 1.01, value * 0.99, value, 1_000_000)
                for day, value in zip(days, spy)
            ],
            "AAA": [
                V11Bar(day, value, value * 1.01, value * 0.99, value, 500_000)
                for day, value in zip(days, stock)
            ],
        }
        feed = V11Feed(
            bars,
            {"SPY": "ETF", "AAA": "Technology"},
            config={**DEFAULT_V11_CONFIG, "min_history": 252},
        )
        return feed.frame(days[255])

    def test_future_bars_do_not_change_the_decision_session_frame(self):
        first = self._frame(mutate_future=False)
        second = self._frame(mutate_future=True)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
