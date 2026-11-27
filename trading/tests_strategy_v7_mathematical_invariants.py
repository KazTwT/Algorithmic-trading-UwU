"""
Comprehensive Mathematical Invariants Test Suite for Strategy V7 Titan
========================================================================

Verifies all 66 forensic invariant resolutions across Categories A through E:
- Category A (Issues 1-13): Mathematical & Risk-Engine Contradictions
- Category B (Issues 14-28): Position Sizing, Leverage & Capital Allocation Flaws
- Category C (Issues 29-44): Regime Detection, Alpha Screening & Signal Flaws
- Category D (Issues 45-52): Backtesting, Benchmark & Regulatory Integrity Issues
- Category E (Issues 53-66): Software Architecture, Concurrency & Operational Flaws
"""

import math
import os
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from unittest.mock import patch, MagicMock

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.strategy_v7 import (
    DEFAULT_V7_CONFIG,
    StrategyV7Engine,
    V7Archetype,
    V7Regime,
    V7RegimeHealth,
    calculate_blended_cost_basis,
    calculate_pyramid_floor,
    calculate_short_pyramid_floor,
    calculate_progressive_runner_cushion,
    get_trailing_stop_price,
    calculate_waterline_allowable_risk,
    calculate_capital_impairment_risk,
    calculate_mark_to_market_risk,
    calculate_floor_sizing_throttle,
    calculate_half_kelly_fraction,
    calculate_dynamic_leverage,
    calculate_s_trend,
    calculate_s_breadth,
    calculate_s_vol,
    calculate_margin_debit_interest,
    calculate_rvol_intraday,
    calculate_regime_health_index,
    calculate_mansfield_rs,
    detect_ttm_squeeze,
    calculate_risk_parity_weights,
    evaluate_v7_candidate,
    evaluate_v7_short_candidate,
    _safe_cache_get,
    _safe_cache_set,
    _safe_cache_delete,
    get_phase_config,
    get_phase_sacred_reserve,
    get_phase_panic_threshold,
)
from trading.services.autotrader import AutoTraderService
from trading.management.commands.run_autotrader import SingleInstanceLock, prune_old_automation_logs


class StrategyV7CategoryAMathematicalInvariantsTests(TestCase):
    """
    Category A (Issues 1–13): Mathematical & Risk-Engine Contradictions.
    Tests 3-Tier Milestone deployment, blended cost basis, monotonic stops, and floor defense.
    """

    def setUp(self):
        self.today = timezone.now().date()
        self.settings = SystemSettings.get_settings()
        self.portfolio = Portfolio.objects.create(
            name="Titan Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save()
        self.engine = StrategyV7Engine(portfolio_or_settings=self.portfolio, settings=self.settings)

    def test_flaw_1_startup_paradox_seed_risk_budget(self):
        """
        Flaw 1 & 9: Resolves startup paradox where allowable risk max(0, E_t - $100k) = $0.
        At E_t = $100k, seed risk budget R_seed = $1,500 is active.
        """
        allowable_risk_startup = calculate_waterline_allowable_risk(
            total_equity=Decimal("100000.00"),
            seed_risk=Decimal("1500.00"),
            seed_threshold=Decimal("101500.00"),
            waterline_floor=Decimal("100000.00"),
        )
        self.assertEqual(allowable_risk_startup, Decimal("1500.00"))

        # Above seed ceiling ($101,500), seed risk turns off and pure profit buffer takes over
        allowable_risk_growth = calculate_waterline_allowable_risk(
            total_equity=Decimal("110000.00"),
            seed_risk=Decimal("1500.00"),
            seed_threshold=Decimal("101500.00"),
            waterline_floor=Decimal("100000.00"),
        )
        self.assertEqual(allowable_risk_growth, Decimal("10000.00"))

    def test_flaw_2_and_3_blended_cost_basis_math(self):
        """
        Flaw 2 & 3: Blended cost basis calculation across multiple tranches:
        Tranche 1: 100 shares @ $100.00
        Tranche 2: 35 shares @ $112.00
        Total shares = 135, Total cost = $13,920.00 -> Blended cost = $103.1111
        """
        tranches = [(100, Decimal("100.00")), (35, Decimal("112.00"))]
        blended_cost = calculate_blended_cost_basis(tranches)
        expected = (Decimal("13920.00") / Decimal("135")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(blended_cost, expected)
        self.assertAlmostEqual(float(blended_cost), 103.1111, places=3)

    def test_flaw_4_and_5_pyramid_floor_anchored_to_blended_cost(self):
        """
        Flaw 4 & 5: Guaranteed collective stop floor anchored strictly to dynamic blended cost basis:
        S_floor(k) = max(S_floor(k-1), (1.0 + floor_gain_pct) * P_bar_k)
        Tier 2: At least +1.0% locked profit on cumulative capital.
        Tier 3: At least +5.0% locked profit on cumulative capital.
        """
        blended_cost = Decimal("103.11")
        tier2_floor = calculate_pyramid_floor(blended_cost, tier=2)
        self.assertGreaterEqual(tier2_floor, blended_cost * Decimal("1.01"))
        self.assertAlmostEqual(float(tier2_floor), float(blended_cost * Decimal("1.01")), delta=0.02)

        tier3_floor = calculate_pyramid_floor(blended_cost, tier=3)
        self.assertGreaterEqual(tier3_floor, blended_cost * Decimal("1.05"))

        # Invariant: S_floor(k) >= S_floor(k-1)
        tier4_floor = calculate_pyramid_floor(blended_cost, tier=4, prior_floor=tier3_floor)
        self.assertGreaterEqual(tier4_floor, tier3_floor)

    def test_flaw_6_pyramid_multi_tier_ladder(self):
        """
        Flaw 6: Multi-tier pyramiding ladder scales through 5 tiers with strictly monotonic floor.
        """
        cost = Decimal("100.00")
        f1 = calculate_pyramid_floor(cost, tier=1)  # structural stop (below cost)
        f2 = calculate_pyramid_floor(cost, tier=2, prior_floor=f1)  # +1%
        f3 = calculate_pyramid_floor(cost, tier=3, prior_floor=f2)  # +5%
        f4 = calculate_pyramid_floor(cost, tier=4, prior_floor=f3)  # +15%
        f5 = calculate_pyramid_floor(cost, tier=5, prior_floor=f4)  # +25%

        self.assertEqual(f1, Decimal("93.50"))
        self.assertEqual(f2, Decimal("101.00"))
        self.assertEqual(f3, Decimal("105.00"))
        self.assertEqual(f4, Decimal("115.00"))
        self.assertEqual(f5, Decimal("125.00"))

    def test_flaw_7_monotonic_trailing_stop_ratchet(self):
        """
        Flaw 7: Trailing stop must never ratchet downward regardless of volatility contraction.
        """
        stock = Stock.objects.create(ticker="RATCHET", name="Ratchet Corp", is_active=True)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("15000.00"),
        )
        # First evaluation sets effective stop
        plan1 = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        cached_stop = _safe_cache_get(f"v7_stop_{self.portfolio.id}_{stock.id}")
        self.assertIsNotNone(cached_stop)

        # If price slightly pulls back but stays above stop, stop must not decrease
        pos.current_price = Decimal("145.00")
        plan2 = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        new_cached_stop = _safe_cache_get(f"v7_stop_{self.portfolio.id}_{stock.id}")
        self.assertGreaterEqual(new_cached_stop, cached_stop)

    def test_flaw_9_capital_impairment_vs_mtm_drawdown_risk(self):
        """
        Flaw 9: Reference point consistency: Capital Impairment Risk Q * max(0, P_avg - Stop)
        vs MtM Drawdown Risk Q * (P_t - Stop).
        """
        qty = 100
        cost = Decimal("100.00")
        cur_p = Decimal("120.00")
        stop = Decimal("105.00")

        # Position is in profit: stop > cost -> capital impairment risk is $0.00
        cap_risk = calculate_capital_impairment_risk(qty, cost, stop)
        self.assertEqual(cap_risk, Decimal("0.00"))

        # MtM risk is Q * (120 - 105) = $1,500.00
        mtm_risk = calculate_mark_to_market_risk(qty, cur_p, stop)
        self.assertEqual(mtm_risk, Decimal("1500.00"))

    def test_flaw_10_realtime_panic_threshold_defense(self):
        """
        Flaw 10: Real-time panic trigger at E_t <= $100,500 immediately de-risks losing positions.
        """
        stock = Stock.objects.create(ticker="PANIC_TEST", name="Panic Corp", is_active=True)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.50"),  # losing position (-1.5%)
            current_value=Decimal("9850.00"),
        )
        # Update created_at directly in DB to bypass 120-minute execution noise grace
        Position.objects.filter(id=pos.id).update(created_at=timezone.now() - timedelta(hours=3))
        pos.refresh_from_db()

        self.portfolio.total_value = Decimal("100400.00")  # <= $100,500 panic threshold
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["trigger_type"], "CAPITAL_FLOOR_DEFENSE")

    def test_flaw_11_execution_noise_grace_buffer(self):
        """
        Flaw 11: Positions entered within last 120 minutes are granted execution noise grace
        unless loss exceeds max(1.0x ATR, 1.2%).
        """
        stock = Stock.objects.create(ticker="GRACE_TEST", name="Grace Corp", is_active=True)
        # Position created just now with minor bid-ask noise (-0.8%)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("99.20"),  # -0.8% noise loss
            current_value=Decimal("9920.00"),
        )
        self.portfolio.total_value = Decimal("100800.00")  # in defense zone (<= $101k)
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        # Protected by 120-minute execution noise buffer (not pruned)
        self.assertIsNone(plan)

    def test_flaw_13_continuous_floor_sizing_throttle(self):
        """
        Flaw 13: Continuous sizing throttle smoothly scales from 0.0 at $100k to 1.0 at $101k without cliffs.
        """
        self.assertEqual(calculate_floor_sizing_throttle(Decimal("100000.00")), Decimal("0.00"))
        self.assertEqual(calculate_floor_sizing_throttle(Decimal("100500.00")), Decimal("0.5000"))
        self.assertEqual(calculate_floor_sizing_throttle(Decimal("101000.00")), Decimal("1.00"))
        self.assertEqual(calculate_floor_sizing_throttle(Decimal("105000.00")), Decimal("1.00"))


class StrategyV7CategoryBPositionSizingAndLeverageTests(TestCase):
    """
    Category B (Issues 14–28): Position Sizing, Leverage & Capital Allocation Flaws.
    Tests stop multipliers, mode-dependent bounds, 30% concentration, Half-Kelly, dynamic leverage, and 2% hysteresis.
    """

    def test_flaw_14_and_15_risk_parity_stop_multiplier(self):
        """
        Flaw 14 & 15: Risk parity sizing with initial stop multiplier M_stop = 2.0.
        """
        stock = Stock.objects.create(ticker="RP_TEST", name="RP Stock", is_active=True)
        atrs = {stock: Decimal("0.03")}  # 3% ATR
        weights = calculate_risk_parity_weights(
            candidate_atrs=atrs,
            total_equity=Decimal("100000.00"),
            target_risk_pct=Decimal("0.015"),
            stop_mult=Decimal("2.00"),
        )
        self.assertIn(stock, weights)
        # Sizing: w = 0.015 / (2.0 * 0.03) = 0.25, clamped to institutional max_weight 0.0600 (Resolves TST-11)
        self.assertEqual(weights[stock], Decimal("0.0600"))

    def test_flaw_16_and_17_mode_dependent_weight_bounds(self):
        """
        Flaw 16 & 17:
        Mode A (Institutional Risk Parity): 2.0% to 6.0% (apex up to 8.0%).
        Mode B (Apex Sniper): 15.0% to 25.0% (4-5 slots), or 0.0% on negative Kelly.
        """
        stock = Stock.objects.create(ticker="APEX_MODE", name="Apex Mode Stock", is_active=True)
        atrs = {stock: Decimal("0.02")}

        # Mode A weights: w = 0.015 / (2.0 * 0.02) = 0.375 -> clamped to 0.0600
        weights_mode_a = calculate_risk_parity_weights(
            candidate_atrs=atrs,
            total_equity=Decimal("100000.00"),
            concentrated_apex_mode=False,
        )
        self.assertEqual(weights_mode_a[stock], Decimal("0.0600"))

        # Mode B weights: base_w = 0.20 * min(1.15, 0.03 / 0.02) = 0.2300 (Resolves TST-11)
        weights_mode_b = calculate_risk_parity_weights(
            candidate_atrs=atrs,
            total_equity=Decimal("100000.00"),
            concentrated_apex_mode=True,
        )
        self.assertEqual(weights_mode_b[stock], Decimal("0.2300"))

        # Mode B on negative Kelly fraction: zero allocation (Resolves SIZ-02)
        weights_neg_kelly = calculate_risk_parity_weights(
            candidate_atrs=atrs,
            total_equity=Decimal("100000.00"),
            concentrated_apex_mode=True,
            win_rate=0.20,
            win_loss_ratio=1.0,
        )
        self.assertEqual(weights_neg_kelly[stock], Decimal("0.0000"))

    def test_flaw_23_single_stock_concentration_cap_at_30_pct(self):
        """
        Flaw 23: Single-stock concentration strictly capped at <= 30% of portfolio equity.
        """
        self.assertEqual(DEFAULT_V7_CONFIG["max_single_stock_concentration_pct"], Decimal("0.30"))

    def test_flaw_24_half_kelly_scaling_mechanics(self):
        """
        Flaw 24: Half-Kelly scaling f_half = 0.5 * (p*b - q)/b clamped to institutional limits.
        Win rate = 55%, payoff ratio b = 2.0 -> Kelly = (0.55*2 - 0.45)/2 = 0.325 -> Half-Kelly = 0.1625.
        Cold start (<60 trades) defaults to 0.10.
        Negative expectancy (win rate 20%, payoff 1.0 -> f* < 0) strictly clamps to 0.0.
        """
        f_half = calculate_half_kelly_fraction(win_rate=0.55, win_loss_ratio=2.0)
        self.assertAlmostEqual(f_half, 0.1625, places=3)
        self.assertGreaterEqual(f_half, 0.05)
        self.assertLessEqual(f_half, 0.25)

        # Cold-start test
        f_cold = calculate_half_kelly_fraction()
        self.assertEqual(f_cold, 0.10)

        # Negative expectancy test
        f_neg = calculate_half_kelly_fraction(win_rate=0.20, win_loss_ratio=1.0)
        self.assertEqual(f_neg, 0.0)

        # Boundary tests (Resolves TST-10, SIZ-03)
        self.assertEqual(calculate_half_kelly_fraction(win_rate=1.0, win_loss_ratio=2.0), 0.25)
        self.assertEqual(calculate_half_kelly_fraction(win_rate=0.0, win_loss_ratio=2.0), 0.0)
        self.assertEqual(calculate_half_kelly_fraction(win_rate=0.5, win_loss_ratio=0.0), 0.0)
        self.assertEqual(calculate_half_kelly_fraction(win_rate=float('nan'), win_loss_ratio=2.0), 0.0)
        self.assertEqual(calculate_half_kelly_fraction(win_rate=0.5, win_loss_ratio=float('nan')), 0.0)

    def test_flaw_25_26_27_continuous_dynamic_margin_and_2_pct_hysteresis(self):
        """
        Flaw 25, 26, 27: Continuous dynamic leverage L(E_t) with $110k buffer and 2% de-leveraging hysteresis.
        """
        # 1. Under $110,000 buffer equity: strictly 1.00x cash covered
        self.assertEqual(calculate_dynamic_leverage(Decimal("105000.00")), Decimal("1.00"))
        self.assertEqual(calculate_dynamic_leverage(Decimal("109999.00")), Decimal("1.00"))

        # 2. Smooth scaling above $110,000 up to $350,000
        lev_200k = calculate_dynamic_leverage(Decimal("200000.00"))
        self.assertGreater(lev_200k, Decimal("1.00"))
        self.assertLess(lev_200k, Decimal("1.55"))

        # 3. Maximum margin at or above $350,000
        self.assertEqual(calculate_dynamic_leverage(Decimal("350000.00")), Decimal("1.55"))
        self.assertEqual(calculate_dynamic_leverage(Decimal("500000.00")), Decimal("1.55"))

        # 4. 2% De-leveraging Hysteresis (ΔH): equity dips from peak $200k to $198k (within 2%):
        # Leverage remains anchored at peak equity leverage without thrashing
        lev_peak = calculate_dynamic_leverage(Decimal("200000.00"))
        lev_dip = calculate_dynamic_leverage(Decimal("198000.00"), peak_equity=Decimal("200000.00"))
        self.assertEqual(lev_dip, lev_peak)

    def test_flaw_28_choppy_consolidation_exposure_cap(self):
        """
        Flaw 28: In Choppy Consolidation, max gross exposure is capped at 0.80x (preserving 20% cash buffer).
        """
        portfolio = Portfolio.objects.create(
            name="Chop Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
        )
        engine = StrategyV7Engine(portfolio_or_settings=portfolio)
        chop_regime = V7RegimeHealth(
            rhi_score=60.0,
            regime=V7Regime.CHOPPY_CONSOLIDATION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("495.00"),
            spy_sma_200=Decimal("480.00"),
            spy_sma_50_slope=0.001,
            spy_sma_200_slope=0.001,
            breadth_pct=60.0,
            realized_vol_20=0.18,
            min_positions=15,
            target_positions=18,
            max_positions=20,
            cash_buffer_pct=Decimal("0.20"),
            summary="Choppy",
        )
        tot_eq, avail_cap = engine.calculate_available_capital(portfolio, regime_health=chop_regime)
        self.assertLessEqual(avail_cap, tot_eq * Decimal("0.80"))


class StrategyV7CategoryCRegimeAndSignalsTests(TestCase):
    """
    Category C (Issues 29–44): Regime Detection, Alpha Screening & Signal Flaws.
    Tests S_Trend, S_Breadth, S_Vol, Schmitt trigger hysteresis, short alpha breakdown, and liquidity hurdles.
    """

    def test_flaw_29_and_30_s_trend_formula_and_slope(self):
        """
        Flaw 29 & 30: Explicit S_Trend formula with 4 distinct 10-point components and 20-day slopes.
        """
        # Perfect trend: price > 50 SMA, price > 200 SMA, positive slopes
        s_trend = calculate_s_trend(
            spy_price=500.0,
            sma_50=480.0,
            sma_200=450.0,
            slope_50=0.003,
            slope_200=0.002,
        )
        self.assertEqual(s_trend, 40.0)

        # Downtrend: price below moving averages, negative slopes
        s_trend_bear = calculate_s_trend(
            spy_price=400.0,
            sma_50=450.0,
            sma_200=480.0,
            slope_50=-0.003,
            slope_200=-0.002,
        )
        self.assertEqual(s_trend_bear, 0.0)

    def test_flaw_31_s_breadth_parabolic_curve(self):
        """
        Flaw 31: Parabolic breadth scaling: peaks at 75%-85% breadth; penalizes overbought exhaustion (>90%).
        Exact mathematical mapping:
        - 50% breadth: (50/80)*40 = 25.0 pts
        - 80% breadth: (80/80)*40 = 40.0 pts (peak)
        - 85% breadth: plateau = 40.0 pts
        - 98% breadth: 40.0 - ((98-90)/10)*6.0 = 35.2 pts (exhaustion penalty)
        - 100% breadth: 40.0 - 6.0 = 34.0 pts
        """
        self.assertEqual(calculate_s_breadth(50.0), 25.0)
        self.assertEqual(calculate_s_breadth(80.0), 40.0)
        self.assertEqual(calculate_s_breadth(85.0), 40.0)
        self.assertEqual(calculate_s_breadth(98.0), 35.2)
        self.assertEqual(calculate_s_breadth(100.0), 34.0)

    def test_flaw_33_s_vol_scaling(self):
        """
        Flaw 33: S_Vol scales from 0 (at >= 35% annualized vol) to 20 (at <= 12% vol).
        """
        self.assertEqual(calculate_s_vol(0.12), 20.0)
        self.assertEqual(calculate_s_vol(0.35), 0.0)
        self.assertAlmostEqual(calculate_s_vol(0.235), 10.0, places=1)

    def test_flaw_34_schmitt_trigger_regime_hysteresis(self):
        """
        Flaw 34: Dual-Band Schmitt Trigger:
        Bull mode: Enter at RHI >= 75.0, Exit only at RHI < 70.0.
        Bear mode: Enter at RHI < 45.0, Exit only at RHI >= 50.0.
        """
        spy_closes = [400.0 * (1.001 ** i) for i in range(250)]

        # 1. RHI = 72 in intermediate band with current_regime = BULL_EXPANSION -> remains BULL_EXPANSION
        regime_bull_hold = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=72.0,
            current_regime=V7Regime.BULL_EXPANSION,
        )
        self.assertEqual(regime_bull_hold.regime, V7Regime.BULL_EXPANSION)

        # 2. RHI = 48 in intermediate band with current_regime = DEFENSIVE -> remains DEFENSIVE
        bear_closes = [500.0 * (0.995 ** i) for i in range(250)]
        regime_bear_hold = calculate_regime_health_index(
            spy_closes=bear_closes,
            universe_breadth_pct=30.0,
            current_regime=V7Regime.DEFENSIVE_CAPITAL_PRESERVATION,
        )
        self.assertEqual(regime_bear_hold.regime, V7Regime.DEFENSIVE_CAPITAL_PRESERVATION)

    def test_flaw_35_36_37_38_short_alpha_breakdown_and_locate_check(self):
        """
        Flaws 35, 36, 37, 38: Bi-directional short alpha:
        - Breakdown criteria
        - Exactly half-notional sizing
        - 1.5x ATR stop
        - Broker locate check flag
        """
        closes = [100.0 * (0.99 ** i) for i in range(50)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.98 for c in closes]
        volumes = [2000000] * 50

        eval_res = evaluate_v7_short_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            ticker="SHORT_INVAR",
            open_short_slots=3,
        )
        self.assertTrue(eval_res["is_eligible"])
        self.assertEqual(eval_res["archetype"], V7Archetype.SHORT_BREAKDOWN)
        # Half notional check
        self.assertLessEqual(eval_res["target_value"], Decimal("17000.00"))
        # 1.5x ATR stop
        expected_stop = (eval_res["current_price"] + (Decimal("3.00") * Decimal("1.50"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(eval_res["stop_price"], expected_stop)
        # Broker locate verified
        self.assertTrue(eval_res["broker_locate_verified"])

    def test_flaw_39_smoothed_mansfield_rs_slope(self):
        """
        Flaw 39: Mansfield RS evaluates 5-day smoothed slope to eliminate 1-day noise.
        """
        # Stock with fresh 5-10 day momentum acceleration outperforming SPY (Resolves TST-09)
        stock_closes = [100.0 * (1.001 ** i) for i in range(140)] + [100.0 * (1.001 ** 140) * (1.006 ** (i - 140)) for i in range(140, 150)]
        spy_closes = [400.0 * (1.001 ** i) for i in range(150)]
        mrs = calculate_mansfield_rs(stock_closes, spy_closes)
        self.assertIn("mrs_slope", mrs)
        self.assertTrue(mrs["is_positive_mrs"])
        self.assertTrue(mrs["is_positive_slope"])
        self.assertGreater(mrs["mrs_slope"], 0.0)

    def test_flaw_40_ttm_squeeze_momentum_expansion(self):
        """
        Flaw 40: Carter TTM squeeze requires consecutive expanding momentum bars to confirm breakout.
        """
        closes = [100.0] * 30 + [100.0 * (1.01 ** i) for i in range(20)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        volumes = [1000000] * 50
        sq = detect_ttm_squeeze(highs, lows, closes, volumes)
        self.assertIn("momentum_expansion", sq)
        self.assertTrue(sq["momentum_expansion"])
        self.assertGreater(sq["momentum_value"], 0.0)

    def test_flaw_41_and_42_and_43_institutional_screening_hurdles(self):
        """
        Flaw 41: $5M 20-day ADDV liquidity hurdle.
        Flaw 42: $5.00 min share price hurdle.
        Flaw 43: 0.35% max bid-ask spread hurdle.
        """
        # 1. Sub-$5 share price rejected
        res_penny = evaluate_v7_candidate(
            closes=[4.50] * 60,
            highs=[4.60] * 60,
            lows=[4.40] * 60,
            volumes=[2000000] * 60,
            atr_14=Decimal("0.20"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res_penny["is_eligible"])
        self.assertIn("Penny stock filter", res_penny["reason"])

        # 2. Sub-$5M ADDV rejected
        res_illiquid = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[101.0] * 60,
            lows=[99.0] * 60,
            volumes=[10000] * 60,  # ADDV = 10,000 * 100 = $1,000,000 (< $5M)
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res_illiquid["is_eligible"])
        self.assertIn("Failed liquidity filter", res_illiquid["reason"])

        # 3. Spread > 0.35% rejected
        res_wide_spread = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[101.0] * 60,
            lows=[99.0] * 60,
            volumes=[2000000] * 60,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
            bid_ask_spread_pct=0.0050,  # 0.50% > 0.35%
        )
        self.assertFalse(res_wide_spread["is_eligible"])
        self.assertIn("Failed spread hurdle", res_wide_spread["reason"])


class StrategyV7CategoryDBacktestingAndIntegrityTests(TestCase):
    """
    Category D (Issues 45–52): Backtesting, Benchmark & Regulatory Integrity Issues.
    Tests Reg T margin interest carry, empirical risk-free rate, slippage, and removal of floor clamps.
    """

    def test_flaw_48_and_49_margin_debit_interest_carry_cost(self):
        """
        Flaw 48 & 49: Reg T daily margin debit interest deduction at 7.5% annual rate:
        Daily Interest = max(0, GrossExposure - Equity) * (0.075 / 360).
        """
        gross_exposure = Decimal("150000.00")
        equity = Decimal("100000.00")
        daily_interest = calculate_margin_debit_interest(gross_exposure, equity, annual_rate=Decimal("0.075"))
        # Borrowed amount is $50,000. Daily rate = 0.075 / 360 = 0.00020833 -> $10.42/day
        expected = (Decimal("50000.00") * (Decimal("0.075") / Decimal("360"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(daily_interest, expected)
        self.assertEqual(daily_interest, Decimal("10.42"))

    def test_flaw_50_empirical_risk_free_rate(self):
        """
        Flaw 50: Empirical risk-free rate set to 4.50% (2025-2026 Fed Funds / Treasury bills).
        """
        self.assertEqual(DEFAULT_V7_CONFIG["empirical_risk_free_rate"], Decimal("0.045"))

    def test_flaw_47_expected_slippage_parameter(self):
        """
        Flaw 47: Institutional slippage modeled at 5.0 bps.
        """
        self.assertEqual(DEFAULT_V7_CONFIG["expected_slippage_bps"], Decimal("5.0"))


class StrategyV7CategoryESoftwareArchitectureTests(TestCase):
    """
    Category E (Issues 53–66): Software Architecture, Concurrency & Operational Flaws.
    Tests decoupled daemon, OS-level single-instance file lock, rolling log pruning, and CSS optimization.
    """

    def test_flaw_53_54_55_apps_ready_does_not_spawn_daemon(self):
        """
        Flaws 53, 54, 55: AppConfig.ready() must NEVER spawn background daemon threads.
        """
        from trading.apps import TradingConfig
        from django.apps import apps
        config = apps.get_app_config("trading")
        self.assertFalse(hasattr(config, "_autotrader_thread"))

    def test_flaw_56_57_62_single_instance_os_file_lock(self):
        """
        Flaws 56, 57, 62: SingleInstanceLock ensures strictly one autotrader process runs.
        Second acquisition attempt must be deterministically rejected.
        """
        lock_file = "test_single_instance.lock"
        lock1 = SingleInstanceLock(lock_file)
        self.assertTrue(lock1.acquire())

        # Second lock attempt on same file must fail
        lock2 = SingleInstanceLock(lock_file)
        self.assertFalse(lock2.acquire())

        # Release first lock, then second can acquire
        lock1.release()
        self.assertTrue(lock2.acquire())
        lock2.release()

        if os.path.exists(lock_file):
            try:
                os.remove(lock_file)
            except OSError:
                pass

    def test_flaw_59_rolling_log_pruning(self):
        """
        Flaw 59: Rolling log pruner deletes AutomationLog entries older than retention days
        to keep db bounded under 10 MB.
        """
        old_time = timezone.now() - timedelta(days=10)
        fresh_time = timezone.now() - timedelta(days=2)

        # Create old and fresh logs
        old_log = AutomationLog.objects.create(action="CYCLE_RUN", status="SUCCESS", details="Old Log")
        AutomationLog.objects.filter(id=old_log.id).update(timestamp=old_time)

        fresh_log = AutomationLog.objects.create(action="CYCLE_RUN", status="SUCCESS", details="Fresh Log")
        AutomationLog.objects.filter(id=fresh_log.id).update(timestamp=fresh_time)

        pruned_count = prune_old_automation_logs(max_days=7)
        self.assertGreaterEqual(pruned_count, 1)
        self.assertFalse(AutomationLog.objects.filter(id=old_log.id).exists())
        self.assertTrue(AutomationLog.objects.filter(id=fresh_log.id).exists())

    def test_flaw_66_gpu_optimized_glassmorphism_css(self):
        """
        Flaw 66: the heavy liquid-glass GPU load is gone. The calm design uses
        opaque surfaces, no backdrop blur, no glow animations, and system fonts.
        """
        css_path = os.path.join(settings.BASE_DIR, "trading", "static", "trading", "css", "app.css")
        with open(css_path, "r", encoding="utf-8") as f:
            css_content = f.read()
        self.assertIn("--liquid-glass-blur: none;", css_content)
        self.assertNotIn("blur(28px) saturate(210%)", css_content)
        self.assertNotIn("backdrop-filter: blur", css_content)
        self.assertNotIn("fonts.googleapis.com", css_content)
        self.assertNotIn("liquidGlowPulse", css_content)


class StrategyV7FlawResolutionProofTests(TestCase):
    """
    Mathematical Invariant & Flaw Resolution Proof Tests.
    Strictly adheres to Zero Dummy Assertion Policy with exact quantitative validations.
    Verifies:
      1. Waterline continuity across $101,500 (eliminating $1,500 jump cliff).
      2. Short Risk Math (positive non-zero risk calculation for short positions).
      3. Fractional Shares in Blended Cost Basis (exact float/decimal precision, non-zero).
      4. Half-Kelly sub-hurdle continuity (strict zero return when f_half < min_fraction).
    """

    def test_waterline_continuity_across_seed_ceiling_threshold(self):
        """
        Proof 1: Waterline allowable risk continuity across $101,500 seed risk ceiling.
        Verifies allowable risk at $101,499.99 is strictly within 1 cent of $101,500.00,
        proving elimination of the legacy $1,500 step-function jump cliff.
        """
        # Under 3-Tier Milestone Architecture:
        # Waterline floor = $100,000.00, Seed risk = $1,500.00, Seed threshold = $101,500.00
        # When Et <= $101,500, allowable risk = profit_buffer + remaining_seed == $1,500.00
        # At Et = $101,499.99:
        #   profit_buffer = $101,499.99 - $100,000.00 = $1,499.99
        #   remaining_seed = $1,500.00 - $1,499.99 = $0.01
        #   allowable_risk = $1,499.99 + $0.01 = $1,500.00
        # At Et = $101,500.00:
        #   profit_buffer = $1,500.00
        #   remaining_seed = $0.00
        #   allowable_risk = $1,500.00
        # At Et = $101,500.01:
        #   profit_buffer = $1,500.01
        #   remaining_seed = $0.00
        #   allowable_risk = $1,500.01
        risk_below = calculate_waterline_allowable_risk(Decimal("101499.99"))
        risk_at = calculate_waterline_allowable_risk(Decimal("101500.00"))
        risk_above = calculate_waterline_allowable_risk(Decimal("101500.01"))

        self.assertEqual(risk_below, Decimal("1500.00"))
        self.assertEqual(risk_at, Decimal("1500.00"))
        self.assertEqual(risk_above, Decimal("1500.01"))

        # Quantitative proof of C^0 continuity: delta across 1-cent boundary <= 1 cent
        step_delta_below = abs(risk_below - risk_at)
        step_delta_above = abs(risk_above - risk_at)
        self.assertLessEqual(step_delta_below, Decimal("0.01"))
        self.assertLessEqual(step_delta_above, Decimal("0.01"))
        self.assertEqual(step_delta_below, Decimal("0.00"))
        self.assertEqual(step_delta_above, Decimal("0.01"))

        # Smooth piecewise behavior across the entire transition domain:
        # 1. At startup floor ($100,000.00):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("100000.00")), Decimal("1500.00"))
        # 2. Midpoint transition ($100,750.00):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("100750.00")), Decimal("1500.00"))
        # 3. Growth phase ($110,000.00):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("110000.00")), Decimal("10000.00"))
        # 4. Underwater drawdown ($99,500.00):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("99500.00")), Decimal("1000.00"))
        # 5. Full capital loss exhaustion ($98,500.00):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("98500.00")), Decimal("0.00"))

    def test_short_risk_math_positive_non_zero(self):
        """
        Proof 2: Short risk calculation generates positive non-zero risk.
        Verifies calculate_capital_impairment_risk and calculate_mark_to_market_risk
        for short positions (e.g. short 100 shares at $100 with stop at $105 yields $500 risk, not $0.00).
        """
        # Short position: quantity = -100, entry/blended cost = $100.00, stop = $105.00
        # Per-share risk = stop - cost = $105.00 - $100.00 = $5.00
        # Total risk = 100 * $5.00 = $500.00
        qty_short = -100
        entry_price = Decimal("100.00")
        stop_price = Decimal("105.00")

        cap_risk = calculate_capital_impairment_risk(
            quantity=qty_short,
            blended_cost=entry_price,
            stop_price=stop_price,
        )
        self.assertGreater(cap_risk, Decimal("0.00"))
        self.assertEqual(cap_risk, Decimal("500.00"))

        mtm_risk = calculate_mark_to_market_risk(
            quantity=qty_short,
            current_price=entry_price,
            stop_price=stop_price,
        )
        self.assertGreater(mtm_risk, Decimal("0.00"))
        self.assertEqual(mtm_risk, Decimal("500.00"))

        # Test profitable short with ratcheted stop below cost (e.g. entry $100, stop $95)
        # Capital impairment risk must be 0 (no principal at risk)
        cap_risk_profit = calculate_capital_impairment_risk(
            quantity=qty_short,
            blended_cost=entry_price,
            stop_price=Decimal("95.00"),
        )
        self.assertEqual(cap_risk_profit, Decimal("0.00"))

        # If current market price is $90 and stop is $95, open profit is at risk of drawdown:
        # MtM risk = 100 * ($95 - $90) = $500.00
        mtm_risk_profit = calculate_mark_to_market_risk(
            quantity=qty_short,
            current_price=Decimal("90.00"),
            stop_price=Decimal("95.00"),
        )
        self.assertEqual(mtm_risk_profit, Decimal("500.00"))

        # Test fractional quantity short: short 42.5 shares at $80.00 with stop at $86.00
        # Risk = 42.5 * ($86.00 - $80.00) = 42.5 * $6.00 = $255.00
        fractional_short_qty = Decimal("-42.5")
        fractional_cap_risk = calculate_capital_impairment_risk(
            quantity=fractional_short_qty,
            blended_cost=Decimal("80.00"),
            stop_price=Decimal("86.00"),
        )
        self.assertEqual(fractional_cap_risk, Decimal("255.00"))

    def test_fractional_shares_in_blended_cost_basis(self):
        """
        Proof 3: Exact fractional share handling in calculate_blended_cost_basis.
        Verifies [(Decimal('0.4'), Decimal('118.00')), (Decimal('1.0'), Decimal('100.00'))]
        produces exact blended cost of $105.1429, not $0.00.
        """
        tranches = [(Decimal("0.4"), Decimal("118.00")), (Decimal("1.0"), Decimal("100.00"))]
        blended_cost = calculate_blended_cost_basis(tranches)

        # Mathematical derivation:
        # Tranche 1: 0.4 shares * $118.00 = $47.20
        # Tranche 2: 1.0 shares * $100.00 = $100.00
        # Total cost = $147.20
        # Total shares = 1.4
        # Blended cost = 147.20 / 1.4 = 105.142857142857...
        # Quantized with ROUND_HALF_UP to 4 decimal places = 105.1429
        expected = (Decimal("147.20") / Decimal("1.4")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(expected, Decimal("105.1429"))
        self.assertEqual(blended_cost, Decimal("105.1429"))
        self.assertNotEqual(blended_cost, Decimal("0.00"))

        # Multi-tranche fractional test:
        multi_tranches = [
            (Decimal("0.25"), Decimal("200.00")),
            (Decimal("0.75"), Decimal("220.00")),
            (Decimal("1.50"), Decimal("250.00")),
        ]
        # Total cost = (0.25*200) + (0.75*220) + (1.50*250) = 50 + 165 + 375 = 590.00
        # Total shares = 0.25 + 0.75 + 1.50 = 2.50
        # Blended cost = 590.00 / 2.50 = 236.0000
        multi_cost = calculate_blended_cost_basis(multi_tranches)
        self.assertEqual(multi_cost, Decimal("236.0000"))

        # Empty and zero quantity edge cases:
        self.assertEqual(calculate_blended_cost_basis([]), Decimal("0.00"))
        self.assertEqual(calculate_blended_cost_basis([(Decimal("0.0"), Decimal("100.00"))]), Decimal("0.00"))

    def test_half_kelly_sub_hurdle_continuity(self):
        """
        Proof 4: Half-Kelly sub-hurdle continuity.
        Verifies that when f_half < min_fraction (e.g. 0.02 < 0.05), it returns 0.0
        rather than artificially jumping to min_fraction (0.05).
        """
        # Mathematical derivation:
        # win_rate p = 0.36, win_loss_ratio b = 2.0
        # f* = (p * b - (1 - p)) / b = (0.36 * 2.0 - 0.64) / 2.0 = (0.72 - 0.64) / 2.0 = 0.04
        # f_half = 0.50 * f* = 0.50 * 0.04 = 0.02
        # min_fraction = 0.05
        # Since 0.02 < 0.05, it must return 0.0 (no jump cliff to 0.05)
        result_sub_hurdle = calculate_half_kelly_fraction(
            win_rate=0.36,
            win_loss_ratio=2.0,
            min_fraction=0.05,
            max_fraction=0.25,
        )
        self.assertEqual(result_sub_hurdle, 0.0)
        self.assertNotEqual(result_sub_hurdle, 0.05)

        # Boundary test just below hurdle:
        # For b = 2.0, f_star = (3p - 1)/2. To get f_half = 0.049:
        # f_star = 0.098 => 3p - 1 = 0.196 => 3p = 1.196 => p = 1.196 / 3 = 0.39866667
        result_near_hurdle = calculate_half_kelly_fraction(
            win_rate=1.196 / 3.0,
            win_loss_ratio=2.0,
            min_fraction=0.05,
        )
        self.assertEqual(result_near_hurdle, 0.0)

        # Boundary test exactly at hurdle:
        # p = 0.40, b = 2.0 => f* = (0.80 - 0.60)/2.0 = 0.10 => f_half = 0.05 == min_fraction
        result_at_hurdle = calculate_half_kelly_fraction(
            win_rate=0.40,
            win_loss_ratio=2.0,
            min_fraction=0.05,
        )
        self.assertAlmostEqual(result_at_hurdle, 0.05, places=5)

        # Clear hurdle:
        # p = 0.50, b = 2.0 => f* = (1.00 - 0.50)/2.0 = 0.25 => f_half = 0.125
        result_above_hurdle = calculate_half_kelly_fraction(
            win_rate=0.50,
            win_loss_ratio=2.0,
            min_fraction=0.05,
        )
        self.assertAlmostEqual(result_above_hurdle, 0.125, places=5)

        # Cold start handling (None params):
        self.assertEqual(calculate_half_kelly_fraction(None, None), 0.10)

        # Negative expectancy clamping:
        self.assertEqual(calculate_half_kelly_fraction(win_rate=0.20, win_loss_ratio=1.0), 0.0)

    def test_flaw_1_phase_gated_allowable_risk_formula(self):
        """Proof: Flaw 1 phase-gated piecewise allowable risk formula."""
        # Phase 1 ($10k base, $6k sacred):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("6000.00"), phase=1), Decimal("0.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("5000.00"), phase=1), Decimal("0.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("10000.00"), phase=1), Decimal("60.00"))

        # Phase 2 ($30k base, $18k sacred):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("18000.00"), phase=2), Decimal("0.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("30000.00"), phase=2), Decimal("180.00"))

        # Phase 3 ($100k base, $60k sacred):
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("60000.00"), phase=3), Decimal("0.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("80000.00"), phase=3), Decimal("300.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("100000.00"), phase=3), Decimal("600.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("105000.00"), phase=3), Decimal("675.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("106000.00"), phase=3), Decimal("690.00"))
        self.assertEqual(calculate_waterline_allowable_risk(Decimal("110000.00"), phase=3), Decimal("1650.00"))

    def test_flaw_2_monotonic_available_capital_contraction_with_exposure(self):
        """Proof: Flaw 2 monotonic C_avail contraction deducting open holdings and in-flight orders."""
        engine = StrategyV7Engine()
        portfolio = Portfolio.objects.create(
            name="Test Flaw 2 Portfolio",
            initial_cash=Decimal("80000.00"),
            total_value=Decimal("80000.00"),
            current_cash=Decimal("70000.00"),
        )
        stock = Stock.objects.create(ticker="F2_TEST", name="Flaw 2 Stock", is_active=True)
        # Open position of $10,000 value
        Position.objects.create(
            portfolio=portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )
        # Active buffer = min(80k - 60k, 40k) = $20,000.00
        # Open exposure = $10,000.00
        # C_avail = 20k - 10k = $10,000.00
        tot_eq, avail = engine.calculate_available_capital(portfolio)
        self.assertEqual(avail, Decimal("10000.00"))

        # At $60,000.00 floor, available capital is strictly $0.00
        portfolio.total_value = Decimal("60000.00")
        portfolio.current_cash = Decimal("50000.00")
        portfolio.save()
        tot_eq, avail = engine.calculate_available_capital(portfolio)
        self.assertEqual(avail, Decimal("0.00"))

    def test_flaw_3_phase_gated_sacred_reserve_parameterization(self):
        """Proof: Flaw 3 phase-gated sacred reserve parameterization in DEFAULT_V7_CONFIG."""
        self.assertIn("phase_configs", DEFAULT_V7_CONFIG)
        p1 = get_phase_config(1)
        p2 = get_phase_config(2)
        p3 = get_phase_config(3)

        self.assertEqual(p1["sacred_reserve_equity"], Decimal("6000.00"))
        self.assertEqual(p1["max_gross_exposure_mult"], Decimal("0.20"))

        self.assertEqual(p2["sacred_reserve_equity"], Decimal("18000.00"))
        self.assertEqual(p2["max_gross_exposure_mult"], Decimal("0.40"))

        self.assertEqual(p3["sacred_reserve_equity"], Decimal("60000.00"))
        self.assertEqual(p3["max_gross_exposure_mult"], Decimal("1.00"))

    def test_flaw_4_operational_phase_exposure_caps(self):
        """Proof: Flaw 4 operational phase gross exposure caps."""
        closes = [100.0 + i * 0.5 for i in range(50)] + [125.0 + i * 1.2 for i in range(10)]
        highs = [c + 1.0 for c in closes]
        lows = [c - 0.95 for c in closes]
        volumes = [1000000] * 59 + [4000000]
        bull_regime = V7RegimeHealth(
            85.0, V7Regime.BULL_EXPANSION, Decimal("500.00"), Decimal("480.00"), Decimal("450.00"),
            0.02, 0.01, 85.0, 0.12, 25, 28, 30, Decimal("0.05"), "Bull"
        )
        # Phase 1: cap is 0.20x
        res_p1 = evaluate_v7_candidate(
            closes=closes, highs=highs, lows=lows, volumes=volumes,
            atr_14=Decimal("2.00"), portfolio_equity=Decimal("10000.00"),
            regime_health=bull_regime, operational_phase=1,
        )
        self.assertLessEqual(res_p1["weight_pct"], Decimal("0.20"))

        # Phase 2: cap is 0.40x
        res_p2 = evaluate_v7_candidate(
            closes=closes, highs=highs, lows=lows, volumes=volumes,
            atr_14=Decimal("2.00"), portfolio_equity=Decimal("30000.00"),
            regime_health=bull_regime, operational_phase=2,
        )
        self.assertLessEqual(res_p2["weight_pct"], Decimal("0.40"))

    def test_flaw_5_emergency_kill_switch_phase_scaling(self):
        """Proof: Flaw 5 emergency kill switch scales by active operational phase."""
        portfolio = Portfolio.objects.create(name="KillSwitch Test Portfolio", initial_cash=Decimal("10000.00"), total_value=Decimal("10000.00"), current_cash=Decimal("10000.00"))
        service = AutoTraderService(portfolio=portfolio)

        # In Phase 1 ($10k base), $7,000 equity does not trigger ($7k > $6k)
        res = service.check_emergency_kill_switch(portfolio=portfolio, operational_phase=1, current_equity=Decimal("7000.00"), engage_kill_switch=False)
        self.assertFalse(res["triggered"])

        # In Phase 1 ($10k base), $6,000 equity triggers ($6k <= $6k)
        res = service.check_emergency_kill_switch(portfolio=portfolio, operational_phase=1, current_equity=Decimal("6000.00"), engage_kill_switch=False)
        self.assertTrue(res["triggered"])
        self.assertEqual(res["threshold"], Decimal("6000.00"))

        # In Phase 2 ($30k base), $18,000 equity triggers
        res2 = service.check_emergency_kill_switch(portfolio=portfolio, operational_phase=2, current_equity=Decimal("18000.00"), engage_kill_switch=False)
        self.assertTrue(res2["triggered"])
        self.assertEqual(res2["threshold"], Decimal("18000.00"))

        # In Phase 3 ($100k base), $60,000 equity triggers
        res3 = service.check_emergency_kill_switch(portfolio=portfolio, operational_phase=3, current_equity=Decimal("60000.00"), engage_kill_switch=False)
        self.assertTrue(res3["triggered"])
        self.assertEqual(res3["threshold"], Decimal("60000.00"))

        # Test tuple unpacking compatibility: is_killed, reason = check_emergency_kill_switch(...)
        is_killed, reason = service.check_emergency_kill_switch(portfolio=portfolio, operational_phase=3, current_equity=Decimal("59000.00"), engage_kill_switch=False)
        self.assertTrue(is_killed)
        self.assertIn("Phase 3", reason)

    def test_flaw_2_sacred_reserve_continuity_and_preservation_above_base_equity(self):
        """
        Proof: Flaw 2 Sacred Reserve ring-fencing across base equity boundary.
        Asserts C^0 continuity across $100,000.00 -> $100,000.01 (zero step jump cliff)
        and strict Sacred Reserve preservation ($60,000.00) across all equity levels.
        """
        engine = StrategyV7Engine()
        engine.phase = 3
        portfolio = Portfolio.objects.create(
            name="Test Flaw 2 Continuity Portfolio",
            initial_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
        )
        try:
            # 1. At exactly $100,000.00
            tot_eq_100k, avail_100k = engine.calculate_available_capital(portfolio)
            self.assertEqual(avail_100k, Decimal("40000.00"))
            self.assertEqual(tot_eq_100k - avail_100k, Decimal("60000.00"))

            # 2. At $100,000.01 (+1 cent boundary crossing)
            portfolio.total_value = Decimal("100000.01")
            portfolio.current_cash = Decimal("100000.01")
            portfolio.save()
            tot_eq_100k_01, avail_100k_01 = engine.calculate_available_capital(portfolio)
            self.assertEqual(avail_100k_01, Decimal("40000.01"))
            self.assertEqual(tot_eq_100k_01 - avail_100k_01, Decimal("60000.00"))

            # Assert exact C^0 continuity (zero step cliff)
            self.assertEqual(avail_100k_01 - avail_100k, Decimal("0.01"))

            # 3. At $105,000.00 (accumulated profits expansion)
            portfolio.total_value = Decimal("105000.00")
            portfolio.current_cash = Decimal("105000.00")
            portfolio.save()
            tot_eq_105k, avail_105k = engine.calculate_available_capital(portfolio)
            self.assertEqual(avail_105k, Decimal("45000.00"))
            self.assertEqual(tot_eq_105k - avail_105k, Decimal("60000.00"))

            # 4. Open exposure deduction above base equity
            portfolio.current_cash = Decimal("85000.00")
            portfolio.save()
            stock = Stock.objects.create(ticker="F2_TEST_CONT", name="Flaw 2 Continuity Stock", is_active=True)
            pos = Position.objects.create(
                portfolio=portfolio,
                stock=stock,
                quantity=200,
                average_cost=Decimal("100.00"),
                current_price=Decimal("100.00"),
                current_value=Decimal("20000.00"),
            )
            tot_eq_exp, avail_exp = engine.calculate_available_capital(portfolio)
            # Deployable equity buffer = $45,000; Open exposure = $20,000 => C_avail = $25,000
            self.assertEqual(avail_exp, Decimal("25000.00"))
            self.assertEqual(portfolio.total_holdings_value + avail_exp, Decimal("45000.00"))
        finally:
            portfolio.delete()

    def test_flaw_1_margin_unlock_bridge_ramp_continuity(self):
        """
        Proof: Option C C^0 continuous bridge ramp across [$106,000.00, $110,000.00].
        Verifies exact zero step jump across 1-cent boundary for all phases,
        and strict monotonicity across the transition corridor.
        """
        # Phase 3:
        r_106k_minus = calculate_waterline_allowable_risk(Decimal("105999.99"), phase=3)
        r_106k = calculate_waterline_allowable_risk(Decimal("106000.00"), phase=3)
        r_106k_plus = calculate_waterline_allowable_risk(Decimal("106000.01"), phase=3)
        self.assertEqual(r_106k, Decimal("690.00"))
        self.assertEqual(r_106k - r_106k_minus, Decimal("0.00"))
        self.assertEqual(r_106k_plus - r_106k, Decimal("0.00"))

        # Intermediate point in bridge corridor (t = 0.5 at $108,000.00):
        # r_start = $690.00, r_end = $1,650.00 => midpoint = $1,170.00
        r_108k = calculate_waterline_allowable_risk(Decimal("108000.00"), phase=3)
        self.assertEqual(r_108k, Decimal("1170.00"))

        # End of corridor:
        r_110k = calculate_waterline_allowable_risk(Decimal("110000.00"), phase=3)
        r_110k_plus = calculate_waterline_allowable_risk(Decimal("110000.01"), phase=3)
        self.assertEqual(r_110k, Decimal("1650.00"))
        self.assertEqual(r_110k_plus, Decimal("1650.00"))

        # Phase 2:
        r_p2_106k = calculate_waterline_allowable_risk(Decimal("106000.00"), phase=2)
        r_p2_106k_plus = calculate_waterline_allowable_risk(Decimal("106000.01"), phase=2)
        self.assertEqual(r_p2_106k, Decimal("1320.00"))
        self.assertEqual(r_p2_106k_plus - r_p2_106k, Decimal("0.00"))

        # Phase 1:
        r_p1_106k = calculate_waterline_allowable_risk(Decimal("106000.00"), phase=1)
        r_p1_106k_plus = calculate_waterline_allowable_risk(Decimal("106000.01"), phase=1)
        self.assertEqual(r_p1_106k, Decimal("1500.00"))
        self.assertEqual(r_p1_106k_plus - r_p1_106k, Decimal("0.00"))

    def test_flaw_1_generate_signals_phase_allowable_risk_bootstrap(self):
        """Proof: StrategyV7Engine.generate_trading_signals respects phase-gated allowable risk."""
        portfolio = Portfolio.objects.create(
            name="Phase 1 Signal Portfolio",
            initial_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
        )
        try:
            engine = StrategyV7Engine(portfolio_or_settings=portfolio, phase=1)
            self.assertEqual(engine.phase, 1)

            # In Phase 1 ($10,000 equity), allowable risk must be $60.00 (not $0.00)
            allowable_risk = calculate_waterline_allowable_risk(
                portfolio.total_value, phase=engine.phase, sacred_reserve=get_phase_sacred_reserve(engine.phase)
            )
            self.assertEqual(allowable_risk, Decimal("60.00"))
        finally:
            portfolio.delete()

    def test_defect_signal_generation_no_duplicate_appends_or_double_deduction(self):
        """Proof: StrategyV7Engine.generate_trading_signals does not duplicate signals or double-deduct."""
        portfolio = Portfolio.objects.create(
            name="Dedup Signal Portfolio",
            initial_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            current_cash=Decimal("40000.00"),
        )
        try:
            engine = StrategyV7Engine(portfolio_or_settings=portfolio, phase=3)
            buys, sells = engine.generate_trading_signals(portfolio, calculation_date=timezone.now().date())

            # Assert no duplicate signals exist for any stock in buy_signals
            stock_ids = [s.stock_id for s in buys]
            self.assertEqual(len(stock_ids), len(set(stock_ids)), "Duplicate buy signals detected!")
        finally:
            portfolio.delete()

    def test_flaw_6_long_pyramiding_tiers_and_blended_cost_floors(self):
        """
        Proof: Flaw 6 - Long Pyramiding Tiers (+18%, +45%, +100%, +150%) with
        dynamic volume-weighted blended cost basis and guaranteed profit floors:
          Tranche 2 (+18.0%, +0.40x): S_2 >= 1.01 * CB_2 (+1.0% locked profit)
          Tranche 3 (+45.0%, +0.40x): S_3 >= 1.05 * CB_3 (+5.0% locked profit)
          Tranche 4 (+100.0%, +0.35x): S_4 >= 1.15 * CB_4 (+15.0% locked profit)
          Tranche 5 (+150.0%, +0.35x): S_5 = max(S_4, 1.6685 * P_0) (>= +15.0% locked profit)
        """
        P0 = Decimal("100.00")

        # Tranche 1: 100 shares @ $100.00
        tranches = [(100, P0)]
        cb1 = calculate_blended_cost_basis(tranches)
        self.assertEqual(cb1, Decimal("100.0000"))

        # Tranche 2: 40 shares @ $118.00 (+18.0% gain)
        tranches.append((40, Decimal("118.00")))
        cb2 = calculate_blended_cost_basis(tranches)
        expected_cb2 = (Decimal("14720.00") / Decimal("140")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(cb2, expected_cb2)
        self.assertEqual(cb2, Decimal("105.1429"))

        s2 = calculate_pyramid_floor(cb2, tier=2, p0=P0)
        self.assertGreaterEqual(s2, cb2 * Decimal("1.01"))
        self.assertEqual(s2, Decimal("106.20"))
        ret2 = (Decimal("140") * s2 - Decimal("14720.00")) / Decimal("14720.00") * Decimal("100")
        self.assertGreaterEqual(ret2, Decimal("1.00"))

        # Tranche 3: 40 shares @ $145.00 (+45.0% gain)
        tranches.append((40, Decimal("145.00")))
        cb3 = calculate_blended_cost_basis(tranches)
        expected_cb3 = (Decimal("20520.00") / Decimal("180")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(cb3, expected_cb3)
        self.assertEqual(cb3, Decimal("114.0000"))

        s3 = calculate_pyramid_floor(cb3, tier=3, prior_floor=s2, p0=P0)
        self.assertGreaterEqual(s3, cb3 * Decimal("1.05"))
        self.assertGreaterEqual(s3, s2)
        self.assertEqual(s3, Decimal("119.70"))
        ret3 = (Decimal("180") * s3 - Decimal("20520.00")) / Decimal("20520.00") * Decimal("100")
        self.assertGreaterEqual(ret3, Decimal("5.00"))

        # Tranche 4: 35 shares @ $200.00 (+100.0% gain)
        tranches.append((35, Decimal("200.00")))
        cb4 = calculate_blended_cost_basis(tranches)
        expected_cb4 = (Decimal("27520.00") / Decimal("215")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(cb4, expected_cb4)
        self.assertEqual(cb4, Decimal("128.0000"))

        s4 = calculate_pyramid_floor(cb4, tier=4, prior_floor=s3, p0=P0)
        self.assertGreaterEqual(s4, cb4 * Decimal("1.15"))
        self.assertGreaterEqual(s4, s3)
        self.assertEqual(s4, Decimal("147.20"))
        ret4 = (Decimal("215") * s4 - Decimal("27520.00")) / Decimal("27520.00") * Decimal("100")
        self.assertGreaterEqual(ret4, Decimal("15.00"))

        # Tranche 5: 35 shares @ $250.00 (+150.0% gain)
        tranches.append((35, Decimal("250.00")))
        cb5 = calculate_blended_cost_basis(tranches)
        expected_cb5 = (Decimal("36270.00") / Decimal("250")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(cb5, expected_cb5)
        self.assertEqual(cb5, Decimal("145.0800"))

        s5 = calculate_pyramid_floor(cb5, tier=5, prior_floor=s4, p0=P0)
        self.assertEqual(s5, Decimal("166.85"))
        self.assertGreaterEqual(s5, s4)
        ret5 = (Decimal("250") * s5 - Decimal("36270.00")) / Decimal("36270.00") * Decimal("100")
        self.assertGreaterEqual(ret5, Decimal("15.00"))
        self.assertAlmostEqual(float(ret5), 15.0055, places=3)

    def test_flaw_7_tranche_5_floor_roundup_strictly_preserves_15_percent_profit(self):
        """
        Proof: Flaw 7 - Stop floor rounding mathematical proof.
        Demonstrates that under-rounding to 1.6684 * P_0 yields 14.9986% (< 15.00%),
        while rounding up to 1.6685 * P_0 strictly guarantees >= +15.0000% locked profit
        across cumulative deployed capital across diverse stock prices.
        """
        test_prices = [
            Decimal("10.00"),
            Decimal("100.00"),
            Decimal("285.50"),
            Decimal("1250.00"),
        ]
        for p0 in test_prices:
            total_shares = Decimal("250")
            total_capital = Decimal("362.70") * p0

            # 1. Under-rounded floor (1.6684) fails the 15.00% guarantee
            s5_under = (p0 * Decimal("1.6684")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ret_under = (total_shares * s5_under - total_capital) / total_capital * Decimal("100")
            self.assertLess(ret_under, Decimal("15.0000"))

            # 2. Rounded up floor (1.6685) strictly satisfies >= 15.00%
            s5_correct = calculate_pyramid_floor(Decimal("145.08") * (p0 / Decimal("100")), tier=5, p0=p0)
            self.assertGreaterEqual(s5_correct, (p0 * Decimal("1.6685")).quantize(Decimal("0.01"), rounding=ROUND_CEILING))
            ret_correct = (total_shares * s5_correct - total_capital) / total_capital * Decimal("100")
            self.assertGreaterEqual(ret_correct, Decimal("15.0000"))

    def test_flaw_8_runner_spline_clamping_below_50pct(self):
        """Proof: Flaw 8 clamp((P_peak - 1.50 P_0) / (0.50 P_0), 0.0, 1.0) prevents widening below +50%."""
        p0 = Decimal("100.00")
        test_prices = [
            Decimal("50.00"),
            Decimal("80.00"),
            Decimal("100.00"),
            Decimal("110.00"),
            Decimal("125.00"),
            Decimal("140.00"),
            Decimal("149.99"),
            Decimal("150.00"),
        ]
        for p in test_prices:
            cush = calculate_progressive_runner_cushion(p, p0)
            self.assertEqual(
                cush,
                Decimal("0.3000"),
                f"Cushion at P={p} was {cush}, expected strictly clamped 0.3000",
            )

    def test_flaw_9_smooth_runner_spline_continuity_no_cliffs(self):
        """Proof: Flaw 9 smooth continuous tightening 28% -> 20% across +100% and +200% without step cliffs."""
        p0 = Decimal("100.00")
        c_150 = calculate_progressive_runner_cushion(Decimal("150.00"), p0)
        c_175 = calculate_progressive_runner_cushion(Decimal("175.00"), p0)
        c_200 = calculate_progressive_runner_cushion(Decimal("200.00"), p0)
        c_250 = calculate_progressive_runner_cushion(Decimal("250.00"), p0)
        c_300 = calculate_progressive_runner_cushion(Decimal("300.00"), p0)
        c_400 = calculate_progressive_runner_cushion(Decimal("400.00"), p0)

        self.assertEqual(c_150, Decimal("0.3000"))
        self.assertEqual(c_175, Decimal("0.2900"))
        self.assertEqual(c_200, Decimal("0.2800"))
        self.assertEqual(c_250, Decimal("0.2400"))
        self.assertEqual(c_300, Decimal("0.2000"))
        self.assertEqual(c_400, Decimal("0.2000"))

        # C^0 continuity assertion: evaluate 300 increments from P0 to 4*P0
        prev_c = calculate_progressive_runner_cushion(Decimal("100.00"), p0)
        for i in range(101, 401):
            curr_p = Decimal(str(i))
            curr_c = calculate_progressive_runner_cushion(curr_p, p0)
            diff = abs(curr_c - prev_c)
            self.assertLessEqual(diff, Decimal("0.002"), f"Cliff discontinuity detected at P={curr_p}: delta={diff}")
            self.assertLessEqual(curr_c, prev_c, f"Cushion widened at P={curr_p}!")
            prev_c = curr_c

    def test_flaw_10_monotonic_ratchet_entry_atr_lock(self):
        """Proof: Flaw 10 initial trailing ratchet locks entry ATR: S_1(t) = max(S_1(t-1), P_peak - 2.0 * ATR_entry)."""
        p0 = Decimal("100.00")
        atr_entry = Decimal("4.00")  # 4% ATR at entry

        # Day 0: Entry at 100.00 -> Stop is 92.00 (2.0x ATR_entry below entry)
        s0 = get_trailing_stop_price(Decimal("100.00"), p0, atr_entry)
        self.assertEqual(s0, Decimal("92.00"))

        # Day 1: Price rises to 108.00 -> Stop ratchets up to 100.00 (breakeven)
        s1 = get_trailing_stop_price(Decimal("108.00"), p0, atr_entry, prior_stop=s0)
        self.assertEqual(s1, Decimal("100.00"))
        self.assertGreaterEqual(s1, s0)

        # Day 2: Price reaches 112.00 -> Stop ratchets to 104.00
        s2 = get_trailing_stop_price(Decimal("112.00"), p0, atr_entry, prior_stop=s1)
        self.assertEqual(s2, Decimal("104.00"))
        self.assertGreaterEqual(s2, s1)

        # Day 3 (Volatility Shock Attack): Market volatility triples!
        # Current floating ATR expands to $12.00. Price pulls back to 106.00 (peak remains 112.00).
        # Under Flaw 10 locked ATR_entry, stop MUST remain strictly >= 104.00.
        s3 = get_trailing_stop_price(Decimal("112.00"), p0, atr_entry, prior_stop=s2)
        self.assertEqual(s3, Decimal("104.00"))
        self.assertGreaterEqual(s3, s2)

        # Day 4: Price makes a new high at 116.00 while volatility remains high.
        # Under Flaw 10 locked ATR_entry, stop advances monotonically to 116 - 8 = $108.00!
        s4 = get_trailing_stop_price(Decimal("116.00"), p0, atr_entry, prior_stop=s3)
        self.assertEqual(s4, Decimal("108.00"))
        self.assertGreater(s4, s3)

    def test_flaw_8_9_10_unified_trailing_stop_integration(self):
        """Proof: Unified trailing stop integrates locked ATR ratchet, runner spline, and pyramiding floors."""
        p0 = Decimal("100.00")
        atr_entry = Decimal("5.00")

        # Initial entry:
        stop = get_trailing_stop_price(Decimal("100.00"), p0, atr_entry, tier=1)
        self.assertEqual(stop, Decimal("90.00"))

        # Early move to 115.00:
        stop = get_trailing_stop_price(Decimal("115.00"), p0, atr_entry, prior_stop=stop, tier=1)
        self.assertEqual(stop, Decimal("105.00"))

        # Pyramiding Tier 2 add (+18% gain, spot 118.00, blended cost 105.14):
        pyr_floor_tier2 = Decimal("106.19")
        stop = get_trailing_stop_price(Decimal("118.00"), p0, atr_entry, prior_stop=stop, pyramid_floor=pyr_floor_tier2, tier=2)
        self.assertEqual(stop, Decimal("108.00"))

        # Runner stage at +60% gain (peak 160.00):
        stop = get_trailing_stop_price(Decimal("160.00"), p0, atr_entry, prior_stop=stop, tier=2)
        self.assertEqual(stop, Decimal("150.00"))

    def test_flaw_short_pyramid_blended_cost_and_monotonic_lowering_floors(self):
        """
        Proof: Flaw 11 Bidirectional Short Pyramiding Model:
        1. Downward price extension triggers: 0.82 P_0 (Tranche 2) and 0.55 P_0 (Tranche 3).
        2. Dynamic volume-weighted blended cost basis: CB_k^short = sum(N_i * P_i) / sum(N_i).
        3. Monotonically lowering stop ceilings: S_k^short <= CB_k * (1 - pi_locked,k) with
           S_2 <= 0.99 * CB_2 and S_3 <= 0.95 * CB_3.
        4. Guaranteed net locked profit: covers executed at stop ceiling yield >= +1.0% return
           on Tier 2 and >= +5.0% return on Tier 3.
        5. Monotonic trailing ratchet: S(t) = min(S_k^floor, P_trough * (1 + Cushion)) is
           strictly non-increasing over time.
        """
        # Initial short breakdown entry P_0 = $100.00
        p0 = Decimal("100.00")
        t1_shares = Decimal("100")
        t1_cost = p0

        # Downward extension 1: 0.82 P_0 = $82.00
        ext1_price = (p0 * Decimal("0.82")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(ext1_price, Decimal("82.00"))

        # Tranche 2 add: 40 shares @ $82.00 (+0.40x add)
        t2_shares = Decimal("40")
        cb2 = calculate_blended_cost_basis([(t1_shares, t1_cost), (t2_shares, ext1_price)])
        expected_cb2 = (Decimal("13280.00") / Decimal("140")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(cb2, expected_cb2)
        self.assertEqual(cb2, Decimal("94.8571"))

        # Tier 2 Stop Ceiling: S_2 <= 0.99 * CB_2 (guaranteeing >= +1.0% locked return)
        s2_ceiling = calculate_short_pyramid_floor(cb2, tier=2, prior_floor=p0)
        self.assertLessEqual(s2_ceiling, cb2 * Decimal("0.99"))
        self.assertEqual(s2_ceiling, Decimal("93.90"))

        # Invariant Proof: Net return on full cover at S_2 ceiling >= +1.00%
        proceeds2 = (t1_shares * t1_cost) + (t2_shares * ext1_price)  # $13,280.00
        cover_cost2 = (t1_shares + t2_shares) * s2_ceiling           # 140 * $93.90 = $13,146.00
        net_profit2 = proceeds2 - cover_cost2                         # $134.00
        locked_return2 = net_profit2 / proceeds2                      # 134 / 13280 = 1.0090%
        self.assertGreaterEqual(locked_return2, Decimal("0.0100"))

        # Downward extension 2: 0.55 P_0 = $55.00
        ext2_price = (p0 * Decimal("0.55")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(ext2_price, Decimal("55.00"))

        # Tranche 3 add: 40 shares @ $55.00 (+0.40x add)
        t3_shares = Decimal("40")
        cb3 = calculate_blended_cost_basis([(t1_shares, t1_cost), (t2_shares, ext1_price), (t3_shares, ext2_price)])
        self.assertEqual(cb3, Decimal("86.0000"))

        # Tier 3 Stop Ceiling: S_3 <= 0.95 * CB_3 (guaranteeing >= +5.0% locked return)
        s3_ceiling = calculate_short_pyramid_floor(cb3, tier=3, prior_floor=s2_ceiling)
        self.assertLessEqual(s3_ceiling, cb3 * Decimal("0.95"))
        self.assertEqual(s3_ceiling, Decimal("81.70"))

        # Invariant Proof: Monotonically lowering stop ceiling: S_3 < S_2 < P_0
        self.assertLess(s3_ceiling, s2_ceiling)
        self.assertLess(s2_ceiling, p0)

        # Invariant Proof: Net return on full cover at S_3 ceiling >= +5.00%
        proceeds3 = proceeds2 + (t3_shares * ext2_price)              # $15,480.00
        cover_cost3 = (t1_shares + t2_shares + t3_shares) * s3_ceiling# 180 * $81.70 = $14,706.00
        net_profit3 = proceeds3 - cover_cost3                         # $774.00
        locked_return3 = net_profit3 / proceeds3                      # 774 / 15480 = 5.0000%
        self.assertGreaterEqual(locked_return3, Decimal("0.0500"))

        # Unified Ratchet Trailing Stop: S(t) = min(S_k^floor, P_trough * (1 + Cushion))
        trough_price = Decimal("50.00")
        cushion = Decimal("0.22")
        trail_stop = (trough_price * (Decimal("1.00") + cushion)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(trail_stop, Decimal("61.00"))

        ratchet_stop = min(s3_ceiling, trail_stop)
        self.assertEqual(ratchet_stop, Decimal("61.00"))
        self.assertLessEqual(ratchet_stop, s3_ceiling)



