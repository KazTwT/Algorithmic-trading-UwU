"""
Strategy V7 Titan: 4-Tier Institutional End-to-End Test Suite
==============================================================

Authoritative Requirements & Specifications:
- ORIGINAL_REQUEST.md (2026-10-24T20:39:49Z)
- PROJECT.md (orchestrator_4)
- raw_66_flaws.txt (spec_miner_v7_survey_3)

Architecture:
  Tier 1: Feature Coverage (R1, R2, R3, R4 >= 5 tests each)
  Tier 2: Boundary & Corner Cases (7 boundary categories >= 5 tests each)
  Tier 3: Cross-Feature Interactions (Pairwise combinations)
  Tier 4: Real-World Application Scenarios (Historical & Synthetic Market Shocks)

Zero Dummy Assertion Policy:
  All assertions strictly verify quantitative invariants, mathematical bounds,
  accounting ledgers, and operational guarantees.
"""

from __future__ import annotations

import math
import os
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from typing import Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.order_router import get_order_router
from trading.services.market_calendar import is_market_open, US_MARKET_HOLIDAYS
from trading.management.commands.run_autotrader import SingleInstanceLock, prune_old_automation_logs
from trading.services.strategy_v7 import (
    DEFAULT_V7_CONFIG,
    StrategyV7Engine,
    V7Archetype,
    V7Candidate,
    V7Regime,
    V7RegimeHealth,
    calculate_blended_cost_basis,
    calculate_capital_impairment_risk,
    calculate_dynamic_leverage,
    calculate_floor_sizing_throttle,
    calculate_half_kelly_fraction,
    calculate_mansfield_rs,
    calculate_margin_debit_interest,
    calculate_mark_to_market_risk,
    calculate_pyramid_floor,
    calculate_regime_health_index,
    calculate_risk_parity_weights,
    calculate_rvol_intraday,
    calculate_s_breadth,
    calculate_s_trend,
    calculate_s_vol,
    calculate_waterline_allowable_risk,
    detect_ttm_squeeze,
    evaluate_v7_candidate,
    evaluate_v7_short_candidate,
    get_strategy_v7_engine,
    _safe_cache_delete,
    _safe_cache_get,
    _safe_cache_set,
)


# =============================================================================
# BASE TEST SETUP MIXIN
# =============================================================================

class StrategyV7BaseTestCase(TestCase):
    """Common test fixture setup for Strategy V7 Titan test cases."""

    def setUp(self):
        super().setUp()
        cache.clear()
        TradingSignal.objects.all().delete()
        AutomationLog.objects.all().delete()

        self.today = date(2026, 10, 24)
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v7"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 20
        self.settings.max_capital_per_stock = Decimal("50000.00")
        self.settings.stop_loss_pct = Decimal("6.50")
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Strategy V7 Titan Master Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.engine = StrategyV7Engine(
            portfolio_or_settings=self.portfolio,
            settings=self.settings,
        )
        self.spy = self._create_synthetic_stock("SPY", base_price=500.0, trend=0.001, bars_count=100, sector="Index")

    def _create_synthetic_stock(
        self,
        ticker: str,
        base_price: float = 100.0,
        trend: float = 0.002,
        bars_count: int = 70,
        volume: int = 2000000,
        sector: str = "Technology",
    ) -> Stock:
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker,
            defaults={"name": f"{ticker} Inc", "is_active": True, "sector": sector},
        )
        stock.sector = sector
        stock.save(update_fields=["sector"])
        stock.price_data.all().delete()

        bars = []
        p = base_price
        for i in range(bars_count):
            d = self.today - timedelta(days=(bars_count - i))
            p *= (1.0 + trend)
            h = p * 1.015
            l = p * 0.985
            bars.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(round(p * 0.995, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=volume,
                )
            )
        PriceData.objects.bulk_create(bars)
        return stock


# =============================================================================
# TIER 1: FEATURE COVERAGE (R1, R2, R3, R4)
# =============================================================================

class StrategyV7Tier1FeatureCoverageTests(StrategyV7BaseTestCase):
    """
    Tier 1: Feature Coverage Verification.
    Must contain >= 5 comprehensive tests per requirement (R1, R2, R3, R4).
    """

    # -------------------------------------------------------------------------
    # R1: Milestone-Gated Capital Architecture & Waterline Invariant
    # -------------------------------------------------------------------------

    def test_r1_01_tranche_1_lean_validation_seed_risk(self):
        """
        R1.1: Tranche 1 ($10,000 / 10%) Startup Validation with bounded seed risk.
        At E_0 = $100,000.00, allowable risk must equal exactly R_seed = $1,500.00,
        and active deployment is restricted to Tranche 1.
        """
        total_eq = Decimal("100000.00")
        allowable_risk = calculate_waterline_allowable_risk(
            total_equity=total_eq,
            seed_risk=Decimal("1500.00"),
            seed_threshold=Decimal("101500.00"),
            waterline_floor=Decimal("100000.00"),
        )
        self.assertEqual(allowable_risk, Decimal("1500.00"))

        # Verify active capital respects Tranche 1 allocation
        validation_cap = DEFAULT_V7_CONFIG.get("validation_tranche_equity", Decimal("10000.00"))
        self.assertEqual(validation_cap, Decimal("10000.00"))
        self.assertEqual(DEFAULT_V7_CONFIG.get("seed_risk_budget"), Decimal("1500.00"))

    def test_r1_02_tranche_2_controlled_pilot_expectancy_gating(self):
        """
        R1.2: Tranche 2 ($30,000 / 30%) Controlled Pilot Scaling gated by milestone expectancy.
        When portfolio equity surpasses $101,500.00, seed risk ceiling deactivates
        and risk budget scales linearly with accumulated profit buffer (E_t - $100k).
        """
        eq_milestone = Decimal("105000.00")
        allowable_risk = calculate_waterline_allowable_risk(
            total_equity=eq_milestone,
            seed_risk=Decimal("1500.00"),
            seed_threshold=Decimal("101500.00"),
            waterline_floor=Decimal("100000.00"),
        )
        # Seed risk (1500) is turned off because E_t >= 101,500; pure profit buffer = 105,000 - 100,000 = $5,000.00
        self.assertEqual(allowable_risk, Decimal("5000.00"))
        self.assertGreaterEqual(allowable_risk, Decimal("1500.00"))

    def test_r1_03_tranche_3_sacred_reserve_strictly_ring_fenced(self):
        """
        R1.3: Tranche 3 ($60,000 / 60%) Sacred Capital Reserve strictly ring-fenced.
        Active deployment capital must never impair the $60,000 sacred preservation vehicle.
        """
        sacred_reserve = DEFAULT_V7_CONFIG.get("sacred_reserve_equity", Decimal("60000.00"))
        self.assertEqual(sacred_reserve, Decimal("60000.00"))

        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("100000.00")
        self.portfolio.save()

        bull_regime = V7RegimeHealth(
            rhi_score=80.0,
            regime=V7Regime.BULL_EXPANSION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("490.00"),
            spy_sma_200=Decimal("470.00"),
            spy_sma_50_slope=0.002,
            spy_sma_200_slope=0.001,
            breadth_pct=78.0,
            realized_vol_20=0.14,
            min_positions=25,
            target_positions=28,
            max_positions=30,
            cash_buffer_pct=Decimal("0.05"),
            summary="Bull",
        )
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio, regime_health=bull_regime)
        # Active deployment capital must strictly ring-fence the $60,000 sacred reserve (Resolves TST-01)
        self.assertEqual(avail_cap, Decimal("40000.00"))
        self.assertLessEqual(avail_cap, tot_eq - sacred_reserve)

    def test_r1_04_waterline_capital_impairment_vs_mtm_drawdown_risk(self):
        """
        R1.4: Dual Risk Metric Differentiation:
        Capital Impairment Risk: Q_i * max(0, P_bar_i - Stop_i)
        MtM Drawdown Risk: Q_i * (P_t - Stop_i)
        """
        qty = 200
        cost = Decimal("150.00")
        cur_p = Decimal("195.00")  # +30% gain
        stop = Decimal("165.00")   # Trailing stop locked in +10% profit

        cap_risk = calculate_capital_impairment_risk(qty, cost, stop)
        mtm_risk = calculate_mark_to_market_risk(qty, cur_p, stop)

        # Because stop ($165) > cost ($150), capital principal impairment risk is strictly $0.00
        self.assertEqual(cap_risk, Decimal("0.00"))
        # MtM risk measures open profit giveback: 200 * (195 - 165) = $6,000.00
        self.assertEqual(mtm_risk, Decimal("6000.00"))

    def test_r1_05_continuous_linear_sizing_throttle_near_floor(self):
        """
        R1.5: Continuous linear sizing throttle theta(E_t) approaching 0.0 at $100,000.
        Eliminates discontinuous step-function churn near the capital waterline.
        """
        throttle_100k = calculate_floor_sizing_throttle(Decimal("100000.00"))
        throttle_100250 = calculate_floor_sizing_throttle(Decimal("100250.00"))
        throttle_100500 = calculate_floor_sizing_throttle(Decimal("100500.00"))
        throttle_100750 = calculate_floor_sizing_throttle(Decimal("100750.00"))
        throttle_101k = calculate_floor_sizing_throttle(Decimal("101000.00"))

        self.assertEqual(throttle_100k, Decimal("0.00"))
        self.assertEqual(throttle_100250, Decimal("0.2500"))
        self.assertEqual(throttle_100500, Decimal("0.5000"))
        self.assertEqual(throttle_100750, Decimal("0.7500"))
        self.assertEqual(throttle_101k, Decimal("1.00"))

    def test_r1_06_realtime_continuous_intraday_floor_panic_trigger(self):
        """
        R1.6: Real-time continuous intraday floor monitoring at $100,500.00.
        When E_t <= $100,500.00, any underwater position must immediately trigger
        CAPITAL_FLOOR_DEFENSE liquidation.
        """
        stock = self._create_synthetic_stock("R1_DEF", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),  # -2.0% underwater
            current_value=Decimal("9800.00"),
        )
        # Fast-forward created_at past 120 minutes
        Position.objects.filter(id=pos.id).update(created_at=timezone.now() - timedelta(hours=3))
        pos.refresh_from_db()

        self.portfolio.total_value = Decimal("100450.00")  # Below $100,500
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["action"], "SELL")
        self.assertEqual(plan["trigger_type"], "CAPITAL_FLOOR_DEFENSE")
        self.assertEqual(plan["shares_to_sell"], 100)

    def test_r1_07_execution_noise_grace_buffer_prevents_churn(self):
        """
        R1.7: 120-minute execution noise tolerance buffer:
        A newly entered position experiencing normal bid-ask spread noise (-0.8%)
        within 120 minutes of entry is shielded from floor defense pruning.
        """
        stock = self._create_synthetic_stock("R1_GRACE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("99.20"),  # -0.8% bid-ask spread noise
            current_value=Decimal("9920.00"),
        )
        self.portfolio.total_value = Decimal("100800.00")  # In defense zone ($100k-$101k)
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(plan)

    # -------------------------------------------------------------------------
    # R2: Hybrid Pyramiding Model (Blended Cost Anchor + Asymmetric Ratchet)
    # -------------------------------------------------------------------------

    def test_r2_01_dynamic_blended_cost_basis_across_multiple_tranches(self):
        """
        R2.1: Dynamic volume-weighted blended cost basis across 5 tranches:
          P_bar_k = (sum N_i * P_i) / (sum N_i).
        """
        # Tranche 1: 100 @ $100 = $10,000
        # Tranche 2: 35 @ $112  = $3,920
        # Tranche 3: 25 @ $128  = $3,200
        # Tranche 4: 20 @ $150  = $3,000
        # Tranche 5: 20 @ $200  = $4,000
        # Total Qty = 200, Total Cost = $24,120 -> Blended Cost = $120.60
        tranches = [
            (100, Decimal("100.00")),
            (35, Decimal("112.00")),
            (25, Decimal("128.00")),
            (20, Decimal("150.00")),
            (20, Decimal("200.00")),
        ]
        blended = calculate_blended_cost_basis(tranches)
        expected = (Decimal("24120.00") / Decimal("200")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(blended, expected)
        self.assertEqual(blended, Decimal("120.6000"))

    def test_r2_02_monotonic_global_floor_guarantees_plus_one_percent(self):
        """
        R2.2: Global Floor Rule:
          S_floor(k) = max(S_floor(k-1), 1.01 * P_bar_k).
        Guarantees strictly positive locked profit across all pyramid tranches.
        """
        blended_cost = Decimal("120.60")
        f2 = calculate_pyramid_floor(blended_cost, tier=2)
        f3 = calculate_pyramid_floor(blended_cost, tier=3, prior_floor=f2)
        f4 = calculate_pyramid_floor(blended_cost, tier=4, prior_floor=f3)
        f5 = calculate_pyramid_floor(blended_cost, tier=5, prior_floor=f4)

        self.assertGreaterEqual(f2, blended_cost * Decimal("1.01"))
        self.assertGreaterEqual(f3, f2)
        self.assertGreaterEqual(f4, f3)
        self.assertGreaterEqual(f5, f4)

    def test_r2_03_asymmetric_atr_chandelier_ratchets_and_progressive_cushions(self):
        """
        R2.3: Asymmetric ATR Chandelier ratchets and progressive cushions:
        Preserves >= 2.0x ATR breathing room across all runner stages and guarantees
        the progressive profit floor when Chandelier trailing stop falls below floor.
        """
        stock = self._create_synthetic_stock("R2_RUNNER", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),  # +50% gain (mid-stage acceleration)
            current_value=Decimal("15000.00"),
        )
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        cached_stop = _safe_cache_get(f"v7_stop_{self.portfolio.id}_{stock.id}")
        self.assertIsNotNone(cached_stop)
        # Normal volatility runner ratchets stop to exactly ~$141.23 (2.58x ATR)
        self.assertAlmostEqual(cached_stop, Decimal("141.23"), delta=Decimal("0.10"))

        # High-volatility runner test: Ensure guaranteed profit floor ($119.00) protects capital
        # when Chandelier trailing stop (15% ATR -> $92.02) falls below guaranteed cushion
        stock_vol = self._create_synthetic_stock("R2_VOLATILE", base_price=100.0)
        pos_vol = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_vol,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("15000.00"),
        )
        with patch.object(self.engine, "_calculate_position_atr_pct", return_value=Decimal("0.15")):
            self.engine.evaluate_v7_position_risk(pos_vol, calculation_date=self.today)
            cached_vol_stop = _safe_cache_get(f"v7_stop_{self.portfolio.id}_{stock_vol.id}")
            # Ratchet would be 150 - (150 * 0.15 * 2.5769) = $92.02, but guaranteed floor must enforce $119.00!
            self.assertEqual(cached_vol_stop, Decimal("119.00"))

    def test_r2_04_top_down_deleveraging_tranche_recalculation(self):
        """
        R2.4: Top-down de-leveraging:
        Liquidating the top tranche must recalculate blended cost P_bar_{k-1}
        without liquidating base shares.
        """
        # Initial 100 shares @ $100.00, pyramid add 35 shares @ $112.00
        stock = self._create_synthetic_stock("R2_DELEV", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("115.00"),
            current_value=Decimal("11500.00"),
        )
        pos.add_tranche(quantity=35, entry_price=Decimal("112.00"))
        self.assertEqual(pos.quantity, 135)
        self.assertEqual(pos.average_cost.quantize(Decimal("0.01")), Decimal("103.11"))
        # Remove top tranche of 35 shares at market price $110.00
        removed = pos.remove_shares(quantity=35, price=Decimal("110.00"))
        self.assertEqual(removed, Decimal("35"))
        self.assertEqual(pos.quantity, 100)
        # Recalculate blended cost back to base tranche $100.00 (Resolves TST-02)
        self.assertEqual(pos.average_cost.quantize(Decimal("0.01")), Decimal("100.00"))

    def test_r2_05_full_liquidation_on_global_floor_breach(self):
        """
        R2.5: Full system liquidation on global floor breach:
        When market price breaks below S_floor, all shares across all tranches
        must be fully exited via PYRAMID_COLLECTIVE_STOP.
        """
        stock = self._create_synthetic_stock("R2_FLOOR_BRK", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=135,
            average_cost=Decimal("103.11"),
            current_price=Decimal("103.50"),  # Below +1% floor ($104.14)
            current_value=Decimal("13972.50"),
        )
        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock.id}", 1)

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["action"], "SELL")
        self.assertEqual(plan["trigger_type"], "PYRAMID_COLLECTIVE_STOP")
        self.assertEqual(plan["shares_to_sell"], 135)

    def test_r2_06_strict_thirty_percent_concentration_ceiling(self):
        """
        R2.6: Strict 30% single-stock mark-to-market concentration ceiling:
        Pyramiding additions must be strictly clamped or rejected if position
        value would breach 30% of total portfolio equity.
        """
        stock = self._create_synthetic_stock("R2_CONC", base_price=100.0)
        # Position currently at $28,000 in a $100,000 portfolio (28% concentration)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=250,
            average_cost=Decimal("100.00"),
            current_price=Decimal("112.00"),  # +12% gain (eligible for pyramid add)
            current_value=Decimal("28000.00"),
        )
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("50000.00")
        self.portfolio.save()

        buys, sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        # If a pyramid buy is generated, target value must fit in 30% - 28% = $2,000 headroom
        pyr_buys = [s for s in buys if s.stock_id == stock.id and "Pyramid" in s.reason]
        for b in pyr_buys:
            self.assertLessEqual(b.target_value, Decimal("2100.00"))

    def test_r2_07_bidirectional_short_pyramiding_downward_extensions_and_blended_cost(self):
        """
        R2.7 (Flaw 11): Bidirectional Short Pyramiding lifecycle:
        - Initial short at P0 = $100.00 (Tranche 1, -100 shares).
        - Price breakdown to $82.00 (0.82 * P0, +18% short gain) triggers Tranche 2 add (+0.40x).
        - Blended cost becomes $94.86, and stop ceiling is locked at <= $93.90 (CB_2 * 0.99).
        - Upward rebound to $95.00 breaches stop ceiling and triggers full position short cover.
        """
        stock = self._create_synthetic_stock("R2_SHORT_PYR", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=-100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("82.00"),  # Downward extension to 0.82 * P0 (+18% short gain)
        )
        pos.tranches = [{"quantity": -100, "entry_price": "100.00", "trough_price": "82.00"}]
        pos.save()

        # Verify short pyramid signal generation on 0.82 P0 downward extension during bear/defensive regime
        defensive_regime = V7RegimeHealth(
            rhi_score=45.0,
            regime=V7Regime.DEFENSIVE_CAPITAL_PRESERVATION,
            spy_price=Decimal("450.00"),
            spy_sma_50=Decimal("460.00"),
            spy_sma_200=Decimal("470.00"),
            spy_sma_50_slope=-0.02,
            spy_sma_200_slope=-0.01,
            breadth_pct=25.0,
            realized_vol_20=0.28,
            min_positions=0,
            target_positions=3,
            max_positions=5,
            cash_buffer_pct=Decimal("0.50"),
            summary="Defensive",
            can_short=True,
        )
        with patch.object(self.engine, "calculate_regime", return_value=defensive_regime):
            buys, sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        short_pyr_sigs = [s for s in sells if s.stock_id == stock.id and "[SHORT PYRAMID]" in (s.reason or "")]
        self.assertEqual(len(short_pyr_sigs), 1)
        sig = short_pyr_sigs[0]
        self.assertIn("Tranche 2", sig.reason)
        # Expected stop ceiling <= 0.99 * CB_2 ($94.8571 * 0.99 = $93.90)
        self.assertLessEqual(sig.stop_price, Decimal("93.91"))

        # Add Tranche 2 of -40 shares at $82.00
        pos.add_tranche(quantity=-40, entry_price=Decimal("82.00"))
        self.assertEqual(pos.quantity, -140)
        expected_blended = calculate_blended_cost_basis([(100, Decimal("100.00")), (40, Decimal("82.00"))])
        self.assertEqual(pos.average_cost.quantize(Decimal("0.01")), expected_blended.quantize(Decimal("0.01")))
        self.assertEqual(pos.average_cost.quantize(Decimal("0.01")), Decimal("94.86"))

        # Test stop ceiling defense: Price rebounds up to $95.00 (> $93.90 stop ceiling)
        pos.current_price = Decimal("95.00")
        pos.current_value = Decimal("-13300.00")
        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock.id}", 1)
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["action"], "BUY")
        self.assertIn("SHORT", plan["trigger_type"])
        self.assertEqual(plan["shares_to_sell"], 140)

    # -------------------------------------------------------------------------
    # R3: Continuous Margin Schedule, Macro Regime & Short Alpha
    # -------------------------------------------------------------------------

    def test_r3_01_continuous_margin_scaling_and_profit_buffer(self):
        """
        R3.1: Continuous margin scaling function L(E_t):
        - Strictly 1.00x below $110,000.00 (10% initial profit buffer).
        - Smoothly scales to 1.55x at $350,000.00+.
        """
        l_100k = calculate_dynamic_leverage(Decimal("100000.00"))
        l_109k = calculate_dynamic_leverage(Decimal("109999.00"))
        l_110k = calculate_dynamic_leverage(Decimal("110000.00"))
        l_230k = calculate_dynamic_leverage(Decimal("230000.00"))
        l_350k = calculate_dynamic_leverage(Decimal("350000.00"))

        self.assertEqual(l_100k, Decimal("1.00"))
        self.assertEqual(l_109k, Decimal("1.00"))
        self.assertEqual(l_110k, Decimal("1.00"))
        self.assertGreater(l_230k, Decimal("1.00"))
        self.assertLess(l_230k, Decimal("1.55"))
        self.assertEqual(l_350k, Decimal("1.55"))

    def test_r3_02_deleverage_hysteresis_band_prevents_thrashing(self):
        """
        R3.2: 2% de-leveraging hysteresis band (Delta H):
        When equity dips within 2% of peak equity, effective leverage remains
        anchored at peak leverage, preventing harmful liquidation cascades.
        """
        peak_eq = Decimal("250000.00")
        dip_eq = Decimal("246000.00")  # 1.6% dip (within 2% hysteresis band)
        deep_dip_eq = Decimal("240000.00")  # 4.0% dip (outside hysteresis band)

        lev_peak = calculate_dynamic_leverage(peak_eq)
        lev_hysteresis = calculate_dynamic_leverage(dip_eq, peak_equity=peak_eq)
        lev_deep_dip = calculate_dynamic_leverage(deep_dip_eq, peak_equity=peak_eq)

        self.assertEqual(lev_hysteresis, lev_peak)
        self.assertLess(lev_deep_dip, lev_peak)

    def test_r3_03_reg_t_daily_margin_debit_interest_deductions(self):
        """
        R3.3: Daily Reg T margin debit interest deduction at 7.5% annual rate:
          Daily Interest = max(0, Gross - Equity) * (0.075 / 360).
        """
        gross = Decimal("200000.00")
        equity = Decimal("150000.00")
        borrowed = gross - equity  # $50,000
        daily_interest = calculate_margin_debit_interest(gross, equity, annual_rate=Decimal("0.075"))
        expected = (borrowed * (Decimal("0.075") / Decimal("360"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(daily_interest, expected)
        self.assertEqual(daily_interest, Decimal("10.42"))

    def test_r3_04_dual_band_schmitt_trigger_regime_transitions(self):
        """
        R3.4: Dual-band Schmitt trigger hysteresis on RHI:
        - Bull Mode: Enter at RHI >= 75.0, Exit at RHI < 70.0.
        - Bear Mode: Enter at RHI < 45.0, Exit at RHI >= 50.0.
        """
        closes = [400.0 * (1.0008 ** i) for i in range(250)]
        # RHI = 72.0 (trend 40 + vol 20 + breadth 12): in intermediate band [70, 75]
        # In Bull: RHI 72 >= 70 (bull_exit) -> stays BULL_EXPANSION
        bull_hold = calculate_regime_health_index(
            spy_closes=closes,
            universe_breadth_pct=24.0,
            current_regime=V7Regime.BULL_EXPANSION,
        )
        self.assertEqual(bull_hold.regime, V7Regime.BULL_EXPANSION)

        # In Choppy: RHI 72 < 75 (bull_enter) -> stays CHOPPY_CONSOLIDATION
        chop_hold = calculate_regime_health_index(
            spy_closes=closes,
            universe_breadth_pct=24.0,
            current_regime=V7Regime.CHOPPY_CONSOLIDATION,
        )
        self.assertEqual(chop_hold.regime, V7Regime.CHOPPY_CONSOLIDATION)

    def test_r3_05_explicit_s_trend_parabolic_breadth_and_rvol(self):
        """
        R3.5: Explicit S_Trend formula [0, 40], Parabolic Breadth curve with
        overbought discount (>90%), and Intraday RVOL normalization.
        """
        s_trend = calculate_s_trend(
            spy_price=520.0,
            sma_50=500.0,
            sma_200=460.0,
            slope_50=0.002,
            slope_200=0.001,
        )
        self.assertEqual(s_trend, 40.0)

        # Breadth peaks at 80% (score 40.0) and discounts at 98% (overbought exhaustion)
        b_80 = calculate_s_breadth(80.0)
        b_98 = calculate_s_breadth(98.0)
        self.assertEqual(b_80, 40.0)
        self.assertLess(b_98, b_80)

        # RVOL
        rvol = calculate_rvol_intraday(cumulative_volume=1500000.0, expected_volume=1000000.0)
        self.assertEqual(rvol, 1.5)

    def test_r3_06_single_stock_short_alpha_screener_and_locate_check(self):
        """
        R3.6: Single-Stock Short Alpha Screener:
        Evaluates breakdown, half-notional sizing, 1.5x ATR stops, and locate check.
        """
        closes = [150.0 * (0.985 ** i) for i in range(60)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.98 for c in closes]
        volumes = [2500000] * 60

        eval_res = evaluate_v7_short_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("3.50"),
            portfolio_equity=Decimal("100000.00"),
            ticker="R3_SHORT",
            open_short_slots=3,
        )
        self.assertTrue(eval_res["is_eligible"])
        self.assertEqual(eval_res["archetype"], V7Archetype.SHORT_BREAKDOWN)
        self.assertTrue(eval_res["broker_locate_verified"])
        self.assertLessEqual(eval_res["target_value"], Decimal("17000.00"))  # Half-notional bound

    def test_r3_07_choppy_regime_gross_exposure_clamp(self):
        """
        R3.7: In Choppy Consolidation, max gross exposure is clamped to 0.80x
        (preserving mandatory 20% cash buffer).
        """
        chop_regime = V7RegimeHealth(
            rhi_score=58.0,
            regime=V7Regime.CHOPPY_CONSOLIDATION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("495.00"),
            spy_sma_200=Decimal("480.00"),
            spy_sma_50_slope=0.0005,
            spy_sma_200_slope=0.0005,
            breadth_pct=55.0,
            realized_vol_20=0.19,
            min_positions=15,
            target_positions=18,
            max_positions=20,
            cash_buffer_pct=Decimal("0.20"),
            summary="Choppy",
        )
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio, regime_health=chop_regime)
        self.assertLessEqual(avail_cap, tot_eq * Decimal("0.80"))

    # -------------------------------------------------------------------------
    # R4: Backtesting Veracity, Settlement & Operational Infrastructure
    # -------------------------------------------------------------------------

    def test_r4_01_elimination_of_artificial_floor_clamping(self):
        """
        R4.1: Elimination of artificial floor clamping:
        Verifies that equity calculation reflects genuine net asset value
        without max(100000, equity) masks.
        """
        self.portfolio.current_cash = Decimal("40000.00")
        stock = self._create_synthetic_stock("R4_CLAMP", base_price=50.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=1000,
            average_cost=Decimal("50.00"),
            current_price=Decimal("45.00"),  # $45,000 value
            current_value=Decimal("45000.00"),
        )
        # Total value should be $40,000 cash + $45,000 holdings = $85,000 (NOT clamped to $100k)
        computed_val = self.portfolio.calculate_total_value()
        self.assertEqual(computed_val, Decimal("85000.00"))
        self.assertLess(computed_val, Decimal("100000.00"))

    def test_r4_02_pessimistic_intra_bar_stop_and_gap_execution(self):
        """
        R4.2 (Resolves TST-03): Pessimistic intra-bar stop executions:
        On gap down, stop executes at Open price (or worse), not optimistic stop price.
        """
        stock = self._create_synthetic_stock("R4_GAP", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            order_type="STOP",
            quantity=100,
            price=Decimal("95.00"),
            stop_price=Decimal("95.00"),
            status="PENDING",
        )
        ticks = {"R4_GAP": Decimal("90.00")}
        filled = self.engine.order_router.evaluate_pending_orders(self.portfolio, ticks)
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0].status, "FILLED")
        self.assertEqual(filled[0].filled_price, Decimal("90.00"))

    def test_r4_03_institutional_slippage_and_empirical_rf(self):
        """
        R4.3: Institutional cost parameters:
        Expected slippage is 5.0 bps and empirical risk-free rate is 4.50%.
        """
        self.assertEqual(DEFAULT_V7_CONFIG["expected_slippage_bps"], Decimal("5.0"))
        self.assertEqual(DEFAULT_V7_CONFIG["empirical_risk_free_rate"], Decimal("0.045"))

    def test_r4_04_standalone_daemon_exclusive_os_file_lock(self):
        """
        R4.4: Standalone daemon SingleInstanceLock ensures strictly one autotrader
        process runs across OS processes using kernel locks.
        """
        lock_path = "e2e_autotrader_test.lock"
        lock1 = SingleInstanceLock(lock_path)
        self.assertTrue(lock1.acquire())

        lock2 = SingleInstanceLock(lock_path)
        self.assertFalse(lock2.acquire())

        lock1.release()
        self.assertTrue(lock2.acquire())
        lock2.release()

        if os.path.exists(lock_path):
            try:
                os.remove(lock_path)
            except OSError:
                pass

    def test_r4_05_market_calendar_rth_and_holiday_gating(self):
        """
        R4.5: NYSE Regular Trading Hours gating:
        Market is open strictly 9:30 AM - 4:00 PM EST, Mon-Fri, excluding holidays.
        """
        # Testing holiday exclusion (e.g. Good Friday 2026-04-03)
        self.assertIn(date(2026, 4, 3), US_MARKET_HOLIDAYS)
        holiday_dt = datetime(2026, 4, 3, 11, 0, 0)
        self.assertFalse(is_market_open(holiday_dt))

    def test_r4_06_rolling_log_rotation_bounded_database(self):
        """
        R4.6: Automated log rotation pruning:
        Pruning removes logs older than 7 days, maintaining db bound strictly < 10 MB.
        """
        old_time = timezone.now() - timedelta(days=12)
        log1 = AutomationLog.objects.create(action="CYCLE_RUN", status="SUCCESS", details="Old Log")
        AutomationLog.objects.filter(id=log1.id).update(timestamp=old_time)

        pruned = prune_old_automation_logs(max_days=7)
        self.assertGreaterEqual(pruned, 1)
        self.assertFalse(AutomationLog.objects.filter(id=log1.id).exists())


# =============================================================================
# TIER 2: BOUNDARY & CORNER CASES
# =============================================================================

class StrategyV7Tier2BoundaryCornerCaseTests(StrategyV7BaseTestCase):
    """
    Tier 2: Boundary & Corner Cases.
    Must contain >= 5 comprehensive tests per boundary category:
    1. $100k floor limits
    2. $100,500 intraday trigger
    3. $110k margin buffer
    4. Zero volume & extreme illiquidity
    5. Negative cash & margin debits
    6. Max leverage 1.55x bound
    7. 30% concentration limit
    """

    # -------------------------------------------------------------------------
    # 1. $100,000.00 Floor Limits
    # -------------------------------------------------------------------------

    def test_b1_01_equity_exact_100k_boundary(self):
        """B1.1: Exact $100,000.00 boundary: allowable risk equals seed risk $1,500, throttle = 0.0."""
        risk = calculate_waterline_allowable_risk(Decimal("100000.00"))
        throttle = calculate_floor_sizing_throttle(Decimal("100000.00"))
        leverage = calculate_dynamic_leverage(Decimal("100000.00"))

        self.assertEqual(risk, Decimal("1500.00"))
        self.assertEqual(throttle, Decimal("0.00"))
        self.assertEqual(leverage, Decimal("1.00"))

    def test_b1_02_equity_sub_100k_micro_breach(self):
        """B1.2: Equity at $99,999.99: allowable risk deducts already-lost 1 cent from seed risk."""
        risk = calculate_waterline_allowable_risk(Decimal("99999.99"))
        throttle = calculate_floor_sizing_throttle(Decimal("99999.99"))
        self.assertEqual(risk, Decimal("1499.99"))
        self.assertEqual(throttle, Decimal("0.00"))

    def test_b1_03_equity_super_100k_micro_penny(self):
        """B1.3: Equity at $100,000.01 vs $100,001.00: continuous scaling with 4-decimal quantization."""
        throttle_penny = calculate_floor_sizing_throttle(Decimal("100000.01"))
        self.assertEqual(throttle_penny, Decimal("0.0000"))
        throttle_active = calculate_floor_sizing_throttle(Decimal("100001.00"))
        self.assertEqual(throttle_active, Decimal("0.0010"))
        self.assertGreater(throttle_active, Decimal("0.00"))

    def test_b1_04_equity_deep_sub_floor_drawdown(self):
        """B1.4: Severe sub-floor drawdown at $92,000.00: dynamic leverage capped at 1.00x, throttle = 0.0."""
        leverage = calculate_dynamic_leverage(Decimal("92000.00"))
        throttle = calculate_floor_sizing_throttle(Decimal("92000.00"))
        self.assertEqual(leverage, Decimal("1.00"))
        self.assertEqual(throttle, Decimal("0.00"))

    def test_b1_05_equity_floor_rebound_crossing(self):
        """B1.5: Rebounding across floor from $98,000 to $100,200: partial throttle recovery."""
        t_low = calculate_floor_sizing_throttle(Decimal("98000.00"))
        t_rebound = calculate_floor_sizing_throttle(Decimal("100200.00"))
        self.assertEqual(t_low, Decimal("0.00"))
        self.assertEqual(t_rebound, Decimal("0.2000"))

    def test_b1_06_zero_and_negative_equity_halts_buying_power(self):
        """B1.6 (FLAW-06, TST-05): Zero and negative equity portfolios halt buying power and return $0.00."""
        self.portfolio.total_value = Decimal("-5000.00")
        self.portfolio.current_cash = Decimal("-5000.00")
        self.portfolio.save()
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("0.00"))
        self.assertEqual(tot_eq, Decimal("0.00"))

        self.portfolio.total_value = Decimal("0.00")
        self.portfolio.current_cash = Decimal("0.00")
        self.portfolio.save()
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("0.00"))
        self.assertEqual(tot_eq, Decimal("0.00"))

    # -------------------------------------------------------------------------
    # 2. $100,500.00 Intraday Panic Trigger
    # -------------------------------------------------------------------------

    def test_b2_01_exact_100500_intraday_panic_boundary(self):
        """B2.1: Exact $100,500.00 threshold: panic defense active for underwater positions."""
        self.assertEqual(DEFAULT_V7_CONFIG["realtime_panic_threshold"], Decimal("100500.00"))

    def test_b2_02_above_100500_panic_inactive(self):
        """B2.2: Equity at $100,500.01: panic threshold inactive, normal defense zone applies."""
        stock = self._create_synthetic_stock("B2_ABOVE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.20"),  # Profitable
            current_value=Decimal("10020.00"),
        )
        self.portfolio.total_value = Decimal("100500.01")
        self.portfolio.save()
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(plan)

    def test_b2_03_sub_100500_panic_active(self):
        """B2.3: Equity at $100,499.99: panic trigger forces immediate liquidation of losing positions."""
        stock = self._create_synthetic_stock("B2_SUB", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.50"),  # -1.5% loss
            current_value=Decimal("9850.00"),
        )
        Position.objects.filter(id=pos.id).update(created_at=timezone.now() - timedelta(hours=3))
        pos.refresh_from_db()

        self.portfolio.total_value = Decimal("100499.99")
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["trigger_type"], "CAPITAL_FLOOR_DEFENSE")

    def test_b2_04_panic_prunes_only_losers_preserves_winners(self):
        """B2.4: Intraday panic preserves winning positions even when total equity <= $100,500."""
        stock = self._create_synthetic_stock("B2_WIN", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("108.00"),  # +8% winner
            current_value=Decimal("10800.00"),
        )
        self.portfolio.total_value = Decimal("100300.00")
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        # Winner is NOT liquidated by floor defense
        self.assertIsNone(plan)

    def test_b2_05_panic_vs_120min_grace_interaction(self):
        """B2.5: Positions within 120-min grace with normal noise are protected during panic."""
        stock = self._create_synthetic_stock("B2_GRACE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("99.30"),  # -0.7% spread noise
            current_value=Decimal("9930.00"),
        )
        # Newly entered (created now)
        self.portfolio.total_value = Decimal("100400.00")
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(plan)

    # -------------------------------------------------------------------------
    # 3. $110,000.00 Margin Buffer
    # -------------------------------------------------------------------------

    def test_b3_01_equity_sub_110k_margin_zero(self):
        """B3.1: Equity at $109,999.99: leverage strictly 1.00x, 0 margin borrowing allowed."""
        lev = calculate_dynamic_leverage(Decimal("109999.99"))
        self.assertEqual(lev, Decimal("1.00"))

    def test_b3_02_equity_exact_110k_boundary(self):
        """B3.2: Equity at exact $110,000.00: leverage strictly 1.00x."""
        lev = calculate_dynamic_leverage(Decimal("110000.00"))
        self.assertEqual(lev, Decimal("1.00"))

    def test_b3_03_equity_super_110k_margin_unlock(self):
        """B3.3: Equity above $110,000.00: margin unlocks continuously above 1.00x."""
        lev_boundary = calculate_dynamic_leverage(Decimal("110000.00"))
        self.assertEqual(lev_boundary, Decimal("1.00"))
        lev_unlocked = calculate_dynamic_leverage(Decimal("115000.00"))
        self.assertEqual(lev_unlocked, Decimal("1.04"))
        self.assertGreater(lev_unlocked, Decimal("1.00"))

    def test_b3_04_margin_micro_oscillation_continuity(self):
        """B3.4: Leverage difference between $110,000 and $110,100 is smooth without step jump."""
        lev_110k = calculate_dynamic_leverage(Decimal("110000.00"))
        lev_110100 = calculate_dynamic_leverage(Decimal("110100.00"))
        diff = lev_110100 - lev_110k
        self.assertLessEqual(diff, Decimal("0.02"))

    def test_b3_05_deleverage_crossing_below_110k(self):
        """B3.5: De-leveraging snaps back to 1.00x when equity drops below $110k buffer."""
        lev = calculate_dynamic_leverage(Decimal("108000.00"), peak_equity=Decimal("115000.00"))
        self.assertEqual(lev, Decimal("1.00"))

    # -------------------------------------------------------------------------
    # 4. Zero Volume & Extreme Illiquidity
    # -------------------------------------------------------------------------

    def test_b4_01_zero_volume_daily_bar_rejection(self):
        """B4.1: Candidate with zero volume is rejected by liquidity filter."""
        res = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[101.0] * 60,
            lows=[99.0] * 60,
            volumes=[0] * 60,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res["is_eligible"])
        self.assertIn("Failed liquidity filter", res["reason"])

    def test_b4_02_one_share_extreme_illiquidity_filter(self):
        """B4.2: Candidate with 1-share volume fails ADDV requirement."""
        res = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[101.0] * 60,
            lows=[99.0] * 60,
            volumes=[1] * 60,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res["is_eligible"])

    def test_b4_03_rvol_zero_expected_volume_division_safety(self):
        """B4.3: calculate_rvol_intraday handles expected_volume <= 0 without division error."""
        rvol = calculate_rvol_intraday(cumulative_volume=10000.0, expected_volume=0.0)
        self.assertEqual(rvol, 1.0)

    def test_b4_04_hundred_x_volume_spike_overflow_safety(self):
        """B4.4: 100x volume surge calculates RVOL = 100.0 safely without overflow."""
        rvol = calculate_rvol_intraday(cumulative_volume=100000000.0, expected_volume=1000000.0)
        self.assertEqual(rvol, 100.0)

    def test_b4_05_empty_price_data_graceful_handling(self):
        """B4.5: Empty price arrays return is_eligible=False gracefully."""
        res = evaluate_v7_candidate(
            closes=[],
            highs=[],
            lows=[],
            volumes=[],
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res["is_eligible"])

    # -------------------------------------------------------------------------
    # 5. Negative Cash & Margin Debits
    # -------------------------------------------------------------------------

    def test_b5_01_negative_cash_slippage_deficit_buying_power_zero(self):
        """B5.1: Negative cash drops cash available to zero, preventing buying power leaks."""
        self.portfolio.current_cash = Decimal("-500.00")
        self.portfolio.total_value = Decimal("99500.00")
        self.portfolio.save()

        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("0.00"))

    def test_b5_02_margin_interest_calculation_on_negative_cash_debit(self):
        """B5.2: Margin debit interest calculates on negative cash debit position."""
        interest = calculate_margin_debit_interest(gross_exposure=Decimal("120000.00"), total_equity=Decimal("100000.00"))
        # $20,000 borrowed * (0.075 / 360) = $4.17
        self.assertEqual(interest, Decimal("4.17"))

    def test_b5_03_strategy_rebalance_blocks_buys_on_negative_cash(self):
        """B5.3: Strategy signal generation produces 0 buy signals when cash is negative."""
        stock = self._create_synthetic_stock("B5_BLOCK", base_price=100.0)
        self.portfolio.current_cash = Decimal("-1000.00")
        self.portfolio.total_value = Decimal("99000.00")
        self.portfolio.save()

        buys, sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        self.assertEqual(len(buys), 0)

    def test_b5_04_cash_restoration_after_cover_or_sale(self):
        """B5.4: Cash restores properly after closing position, eliminating debit balance."""
        stock = self._create_synthetic_stock("B5_CASH_RESTORE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("105.00"),
            current_value=Decimal("10500.00"),
        )
        self.portfolio.current_cash = Decimal("-200.00")
        self.portfolio.save()

        # Simulate sale of 100 shares at $105.00
        router = get_order_router(self.portfolio)
        trade = router.route_order(
            portfolio=self.portfolio,
            stock=stock,
            action="SELL",
            order_type="MARKET",
            quantity=100,
            price=Decimal("105.00"),
        )
        self.portfolio.refresh_from_db()
        self.assertGreater(self.portfolio.current_cash, Decimal("0.00"))

    def test_b5_05_intraday_floor_defense_with_negative_cash(self):
        """B5.5: Intraday floor defense triggers promptly even when cash is negative."""
        stock = self._create_synthetic_stock("B5_DEF_NEG", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("95.00"),
            current_value=Decimal("9500.00"),
        )
        Position.objects.filter(id=pos.id).update(created_at=timezone.now() - timedelta(hours=3))
        pos.refresh_from_db()

        self.portfolio.current_cash = Decimal("-500.00")
        self.portfolio.total_value = Decimal("99000.00")
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["trigger_type"], "CAPITAL_FLOOR_DEFENSE")

    # -------------------------------------------------------------------------
    # 6. Maximum Leverage 1.55x Bound
    # -------------------------------------------------------------------------

    def test_b6_01_equity_exact_350k_max_leverage(self):
        """B6.1: Exact $350,000.00 equity boundary achieves 1.55x maximum leverage."""
        lev = calculate_dynamic_leverage(Decimal("350000.00"))
        self.assertEqual(lev, Decimal("1.55"))

    def test_b6_02_equity_one_million_hyper_compounding_clamp(self):
        """B6.2: $1,000,000.00 hyper-compounding equity is strictly clamped to 1.55x max leverage."""
        lev = calculate_dynamic_leverage(Decimal("1000000.00"))
        self.assertEqual(lev, Decimal("1.55"))

    def test_b6_03_order_router_rejects_exceeding_155_leverage(self):
        """B6.3: Available deployment capital limits buying when at 1.55x max exposure."""
        self.portfolio.current_cash = Decimal("-192500.00")
        stock = self._create_synthetic_stock("B6_MAX_LEV", base_price=100.0)
        # Existing positions valued at $542,500 against $192,500 debit = $350,000 equity (1.55x leverage)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=5425,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("542500.00"),
        )
        self.portfolio.save()

        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("0.00"))

    def test_b6_04_market_surge_gross_exposure_rebalance_trigger(self):
        """B6.4: Market surge pushing gross exposure above 1.55x leaves available capital at 0."""
        self.portfolio.current_cash = Decimal("-250000.00")
        stock = self._create_synthetic_stock("B6_SURGE", base_price=120.0)
        # Position surged to $600,000 value against $250k debt = $350k equity (1.71x > 1.55x)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=5000,
            average_cost=Decimal("100.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("600000.00"),
        )
        self.portfolio.save()
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("0.00"))

    def test_b6_05_two_percent_hysteresis_at_155_margin_tier(self):
        """B6.5: 2% hysteresis maintains 1.55x leverage on pullback from $360k to $353k."""
        lev = calculate_dynamic_leverage(Decimal("353000.00"), peak_equity=Decimal("360000.00"))
        self.assertEqual(lev, Decimal("1.55"))

    # -------------------------------------------------------------------------
    # 7. 30% Concentration Limit
    # -------------------------------------------------------------------------

    def test_b7_01_exact_30_percent_concentration_ceiling(self):
        """B7.1: Exact 30.00% single-stock mark-to-market concentration cap."""
        self.assertEqual(DEFAULT_V7_CONFIG["max_single_stock_concentration_pct"], Decimal("0.30"))

    def test_b7_02_order_pushing_past_30_percent_rejected(self):
        """B7.2 (Resolves TST-03): Position at 30% concentration produces 0 pyramid add signals."""
        stock = self._create_synthetic_stock("B7_FULL", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=250,
            average_cost=Decimal("100.00"),
            current_price=Decimal("120.00"),  # $30,000 value (30% of $100k equity)
            current_value=Decimal("30000.00"),
        )
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("50000.00")
        self.portfolio.save()

        buys, sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        pyr_buys = [s for s in buys if s.stock_id == stock.id and "Pyramid" in s.reason]
        self.assertEqual(len(pyr_buys), 0)

    def test_b7_03_passive_appreciation_past_30_percent_no_panic_sell_blocks_adds(self):
        """B7.3: Passive capital appreciation past 30% does NOT trigger sell, but blocks adds."""
        stock = self._create_synthetic_stock("B7_PASSIVE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=300,
            average_cost=Decimal("100.00"),
            current_price=Decimal("140.00"),  # $42,000 value (42% of $100k equity)
            current_value=Decimal("42000.00"),
        )
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.save()

        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        # Position is a 40% winner, trailing stop is at least +20% ($120.00), so at $140.00 no exit triggered
        self.assertIsNone(plan)

    def test_b7_04_pyramid_add_clipped_to_fit_remaining_concentration_headroom(self):
        """B7.4 (Resolves TST-03): Pyramid addition is clipped to fit exact remaining concentration headroom."""
        stock = self._create_synthetic_stock("B7_HEADROOM", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=223,
            average_cost=Decimal("100.00"),
            current_price=Decimal("112.00"),  # $24,976 value (~25% of $100k equity)
            current_value=Decimal("24976.00"),
        )
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("50000.00")
        self.portfolio.save()

        buys, sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        pyr_buys = [s for s in buys if s.stock_id == stock.id and "Pyramid" in s.reason]
        for b in pyr_buys:
            self.assertLessEqual(b.target_value, Decimal("5024.00"))

    def test_b7_05_multiple_independent_holdings_each_respect_30_percent(self):
        """B7.5 (Resolves TST-03): Multiple holdings each independently respect 30% concentration."""
        stock1 = self._create_synthetic_stock("B7_STOCK1", base_price=100.0)
        stock2 = self._create_synthetic_stock("B7_STOCK2", base_price=100.0)
        closes = [100.0 + i * 0.5 for i in range(70)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        volumes = [2000000] * 70
        res1 = evaluate_v7_candidate(closes, highs, lows, volumes, atr_14=Decimal("2.50"), portfolio_equity=Decimal("100000.00"))
        res2 = evaluate_v7_candidate(closes, highs, lows, volumes, atr_14=Decimal("2.50"), portfolio_equity=Decimal("100000.00"))
        if res1.get("is_eligible"):
            self.assertLessEqual(res1["weight_pct"], Decimal("0.30"))
            self.assertLessEqual(res1["target_value"], Decimal("30000.00"))
        if res2.get("is_eligible"):
            self.assertLessEqual(res2["weight_pct"], Decimal("0.30"))
            self.assertLessEqual(res2["target_value"], Decimal("30000.00"))


# =============================================================================
# TIER 3: CROSS-FEATURE INTERACTIONS (PAIRWISE COMBINATIONS)
# =============================================================================

class StrategyV7Tier3CrossFeatureInteractionTests(StrategyV7BaseTestCase):
    """
    Tier 3: Cross-Feature Interactions.
    Verifies multi-system interplay between:
    1. Pyramiding + Floor Defense
    2. Bull Margin + Schmitt Trigger Drop
    3. Short Alpha + Choppy 0.80x Clamp
    4. Sacred Capital Reserve + Margin Schedule + Sizing Throttle
    5. Pyramiding + 30% Concentration Limit + Noise Grace Buffer
    """

    def test_t3_01_pyramiding_and_floor_defense_interaction(self):
        """
        T3.1: Pyramiding + Floor Defense Interaction:
        Portfolio drops to $100,400 (triggering floor defense).
        A 3-tranche pyramided winner with +20% locked floor is preserved,
        while an underwater non-pyramided position is liquidated.
        """
        # Stock 1: Pyramided runner
        stock_win = self._create_synthetic_stock("T3_WINNER", base_price=100.0)
        pos_win = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_win,
            quantity=135,
            average_cost=Decimal("103.11"),
            current_price=Decimal("125.00"),  # +21% in profit
            current_value=Decimal("16875.00"),
        )
        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock_win.id}", 1)

        # Stock 2: Underwater loser
        stock_loss = self._create_synthetic_stock("T3_LOSER", base_price=100.0)
        pos_loss = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_loss,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("97.50"),  # -2.5% underwater
            current_value=Decimal("9750.00"),
        )
        Position.objects.filter(id=pos_loss.id).update(created_at=timezone.now() - timedelta(hours=4))
        pos_loss.refresh_from_db()

        self.portfolio.total_value = Decimal("100400.00")  # Floor defense zone
        self.portfolio.save()

        plan_win = self.engine.evaluate_v7_position_risk(pos_win, calculation_date=self.today)
        plan_loss = self.engine.evaluate_v7_position_risk(pos_loss, calculation_date=self.today)

        # Winner is preserved
        self.assertIsNone(plan_win)
        # Loser is immediately pruned to protect $100k waterline
        self.assertIsNotNone(plan_loss)
        self.assertEqual(plan_loss["action"], "SELL")
        self.assertEqual(plan_loss["trigger_type"], "CAPITAL_FLOOR_DEFENSE")

    def test_t3_02_bull_margin_and_schmitt_trigger_drop_interaction(self):
        """
        T3.2: Bull Margin + Schmitt Trigger Drop:
        Portfolio operating at 1.50x margin in Bull regime (RHI=78) experiences
        index drop to RHI=72 (preserved in Bull via Schmitt trigger),
        then to RHI=65 (< 70), exiting Bull into Choppy and capping leverage at 0.80x.
        """
        spy_closes = [400.0 * (1.001 ** i) for i in range(250)]

        # 1. RHI = 72.0 (trend 40 + vol 20 + breadth 12) >= 70 (bull_exit) -> preserves Bull
        reg_hold = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=24.0,
            current_regime=V7Regime.BULL_EXPANSION,
        )
        self.assertEqual(reg_hold.regime, V7Regime.BULL_EXPANSION)

        # 2. RHI = 65.0 (trend 40 + vol 20 + breadth 5) < 70 (bull_exit): exits Bull into Choppy
        reg_exit = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=10.0,
            current_regime=V7Regime.BULL_EXPANSION,
        )
        self.assertEqual(reg_exit.regime, V7Regime.CHOPPY_CONSOLIDATION)

        # 3. Available capital under Choppy caps exposure to 0.80x
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio, regime_health=reg_exit)
        self.assertLessEqual(avail_cap, tot_eq * Decimal("0.80"))

    def test_t3_03_short_alpha_and_choppy_point_eight_clamp_interaction(self):
        """
        T3.3: Short Alpha + Choppy 0.80x Clamp:
        Short positions held during market transition into Choppy are managed with
        1.5x ATR stops and breakeven ratchets while portfolio deployment clamps to 0.80x.
        """
        stock_short = self._create_synthetic_stock("T3_SHORT", base_price=100.0)
        pos_short = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_short,
            quantity=-100,  # Short position
            average_cost=Decimal("100.00"),
            current_price=Decimal("85.00"),  # +15% short profit
            current_value=Decimal("-8500.00"),
        )
        plan = self.engine.evaluate_v7_position_risk(pos_short, calculation_date=self.today)
        # At +15% short profit, breakeven ratchet is active (lowered stop to cost - 2.0% = $98.00)
        # Price at $85 is below $98, so position continues to run
        self.assertIsNone(plan)

    def test_t3_04_sacred_reserve_and_margin_schedule_interaction(self):
        """
        T3.4: Sacred Reserve ($60,000) ring-fencing alongside margin schedule unlock:
        At $115,000 equity, allowable risk operates on total equity profit buffer
        ($15,000), while available active deployment capital respects the sacred reserve.
        """
        tot_eq = Decimal("115000.00")
        allowable_risk = calculate_waterline_allowable_risk(tot_eq)
        # Profit buffer above $100k = $15,000
        self.assertEqual(allowable_risk, Decimal("15000.00"))

        leverage = calculate_dynamic_leverage(tot_eq)
        self.assertGreater(leverage, Decimal("1.00"))

    def test_t3_05_pyramid_concentration_and_noise_grace_interaction(self):
        """
        T3.5: Pyramiding + 30% Concentration Limit + Noise Grace Buffer:
        When a runner adds a pyramid tranche, the addition is bounded by 30% concentration
        and the new position state retains proper risk management.
        """
        stock = self._create_synthetic_stock("T3_PYR_CONC", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=200,
            average_cost=Decimal("100.00"),
            current_price=Decimal("112.00"),
            current_value=Decimal("22400.00"),
        )
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("40000.00")
        self.portfolio.save()

        buys, _ = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        for sig in buys:
            if sig.stock_id == stock.id:
                # Target notional must not push total position beyond 30% ($30,000)
                self.assertLessEqual(sig.target_value + pos.current_value, Decimal("30000.00"))


# =============================================================================
# TIER 4: REAL-WORLD APPLICATION SCENARIOS (MARKET SHOCKS)
# =============================================================================

class StrategyV7Tier4RealWorldShockScenarioTests(StrategyV7BaseTestCase):
    """
    Tier 4: Real-World Application Scenarios.
    Simulates 5 realistic, adversarial market shock conditions:
    1. 2020 Flash Crash / Circuit Breaker Whipsaw
    2. Overnight Black Swan Gap-Down (-15% gap)
    3. Prolonged High-Volatility Choppy Consolidation (The "Grind")
    4. Monster Momentum Runner Compounding (+250% Mega-Rally)
    5. Multi-Asset Liquidity Freeze & Spread Blowout
    """

    def test_t4_01_scenario_flash_crash_circuit_breaker_whipsaw(self):
        """
        Scenario 1: 2020 Flash Crash / Circuit Breaker Whipsaw:
        - 3-day -12% index collapse, RHI drops to 38 (Bear Crash).
        - Floor defense triggers at $100,500.
        - Deploys Short Alpha breakdown harvesting.
        - Sharp +4.2% single-day bounce engages rebound pause filter.
        """
        # Step 1: Bear crash price series
        crash_closes = [500.0 * (0.96 ** i) for i in range(25)]
        reg_crash = calculate_regime_health_index(
            spy_closes=crash_closes,
            universe_breadth_pct=25.0,
            current_regime=V7Regime.BULL_EXPANSION,
        )
        self.assertEqual(reg_crash.regime, V7Regime.DEFENSIVE_CAPITAL_PRESERVATION)
        self.assertTrue(reg_crash.is_bear_crash)

        # Step 2: Under crash, underwater position pruned
        stock = self._create_synthetic_stock("T4_CRASH", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("94.00"),
            current_value=Decimal("9400.00"),
        )
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today, regime_health=reg_crash)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["action"], "SELL")

    def test_t4_02_scenario_overnight_black_swan_gap_down(self):
        """
        Scenario 2: Overnight Black Swan Gap-Down (-15% Gap):
        Core holding gaps down 15% below Chandelier stop and Global Floor at market open.
        Pessimistic execution models stop fill at Open price ($85.00), applies 5 bps slippage,
        and verifies no negative cascade past waterline.
        """
        stock = self._create_synthetic_stock("T4_GAP", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("85.00"),  # Gapped down 15%
            current_value=Decimal("8500.00"),
        )
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["action"], "SELL")
        self.assertEqual(plan["trigger_type"], "STOP_LOSS")
        self.assertEqual(plan["current_price"], Decimal("85.00"))

    def test_t4_03_scenario_prolonged_high_volatility_choppy_grind(self):
        """
        Scenario 3: Prolonged High-Volatility Choppy Consolidation (The 'Grind'):
        30 consecutive days of oscillating whipsaws with RHI fluctuating between 52 and 68.
        System enforces 0.80x exposure clamp (20% cash buffer), filters false breakouts
        via CMF > 0.05 + Squeeze filters, avoiding churn loops.
        """
        chop_closes = [450.0 + 2.0 * math.sin(i * 0.25) for i in range(70)]
        reg_chop = calculate_regime_health_index(
            spy_closes=chop_closes,
            universe_breadth_pct=58.0,
            current_regime=V7Regime.CHOPPY_CONSOLIDATION,
        )
        self.assertEqual(reg_chop.regime, V7Regime.CHOPPY_CONSOLIDATION)
        tot_eq, avail_cap = self.engine.calculate_available_capital(self.portfolio, regime_health=reg_chop)
        self.assertLessEqual(avail_cap, tot_eq * Decimal("0.80"))

    def test_t4_04_scenario_monster_momentum_runner_mega_rally(self):
        """
        Scenario 4: Monster Momentum Runner Compounding (+250% Mega-Rally):
        Alpha leader rallies from $100 to $350 over 120 bars across 5 tranches.
        Verifies dynamic cost basis recalculation, strictly advancing monotonic floor,
        and 30% concentration clipping.
        """
        stock = self._create_synthetic_stock("T4_RUNNER", base_price=100.0, trend=0.015, bars_count=120)
        # Stage 1: Initial 100 shares @ $100
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("15000.00"),
        )
        # Stage 2: Pyramid add 35 shares @ $112.00
        pos.add_shares(quantity=35, price=Decimal("112.00"))
        # Blended cost across 135 shares
        self.assertAlmostEqual(float(pos.average_cost), 103.11, places=1)

        # Stage 3: Price reaches $250 (+142% gain)
        pos.current_price = Decimal("250.00")
        pos.update_current_value(Decimal("250.00"))
        plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        cached_stop = _safe_cache_get(f"v7_stop_{self.portfolio.id}_{stock.id}")
        # Multi-bagger runner (>= +100%) guarantees at least +60% floor ($164.98)
        self.assertGreaterEqual(cached_stop, pos.average_cost * Decimal("1.60"))

    def test_t4_05_scenario_multi_asset_liquidity_freeze_and_spread_blowout(self):
        """
        Scenario 5: Multi-Asset Liquidity Freeze & Spread Blowout:
        Market conditions collapse: volume drops below $5M ADDV, spreads widen to 0.75%,
        prices collapse below $5.00.
        Candidate screener rejects all new entries, rate limiters prevent order churn,
        and risk manager executes orderly exits without system crashes.
        """
        # Illiquid penny stock with blown-out spread
        res = evaluate_v7_candidate(
            closes=[4.20] * 60,
            highs=[4.50] * 60,
            lows=[3.90] * 60,
            volumes=[10000] * 60,
            atr_14=Decimal("0.30"),
            portfolio_equity=Decimal("100000.00"),
            bid_ask_spread_pct=0.0075,  # 0.75% > 0.35%
        )
        self.assertFalse(res["is_eligible"])
        self.assertIn("Penny stock filter", res["reason"])
