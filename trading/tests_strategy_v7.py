"""
Comprehensive Test Suite for Strategy V7 Titan:
Institutional Quant Architecture Engine.

Testing all 6 key architectural pillars:
1. Multi-Regime Adaptive Alpha (Regime Health Index - RHI: Bull Expansion, Choppy Consolidation, Defensive Preservation).
2. Mansfield Relative Strength (MRS) & Carter TTM Squeeze with Chaikin Money Flow (CMF).
3. Risk Parity / Inverse-Volatility Dynamic Sizing clamped between 2.0% and 6.0% notional.
4. Convex Asymmetric Pyramiding with Zero Additional Risk (Tranche 2 at +12%, Tranche 3 at +28%, stop adjustments).
5. Dynamic Kase/Chandelier Trailing Ratchet (2.5x ATR -> 1.8x ATR at +40% -> 1.2x ATR at +100%).
6. DB State Persistence, Server Reboot Idempotency, In-Flight Deduplication, and Rate Limiting (25 orders/min).
"""

import math
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.order_router import get_order_router
from trading.services.strategy_v7 import (
    DEFAULT_V7_CONFIG,
    StrategyV7Engine,
    V7Archetype,
    V7Candidate,
    V7Regime,
    V7RegimeHealth,
    calculate_mansfield_rs,
    calculate_regime_health_index,
    calculate_risk_parity_weights,
    detect_ttm_squeeze,
    evaluate_v7_candidate,
    evaluate_v7_short_candidate,
    get_strategy_v7_engine,
    normalize_v7_sector,
    _safe_cache_set,
)


class StrategyV7CoreTests(TestCase):
    """Deep unit testing for StrategyV7Engine logic, math, and guardrails."""

    def setUp(self):
        cache.clear()
        TradingSignal.objects.all().delete()
        self.today = date(2026, 10, 16)
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v7"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 15
        self.settings.max_capital_per_stock = Decimal("50000.00")
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Strategy V7 Titan Portfolio",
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
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=volume,
                )
            )
        PriceData.objects.bulk_create(bars)
        stock.latest_close_price = Decimal(str(round(p, 4)))
        return stock

    # =========================================================================
    # 1. MULTI-REGIME ADAPTIVE ALPHA (REGIME HEALTH INDEX - RHI)
    # =========================================================================

    def test_rhi_bull_expansion_regime(self):
        """High breadth, low realized vol, positive 50/200 SMA slope -> BULL_EXPANSION (RHI >= 75)."""
        spy_closes = []
        p = 400.0
        for i in range(250):
            p *= 1.0012  # steady ~30% annual gain
            spy_closes.append(p)

        regime = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=85.0,  # 85% > 50-SMA
            calculation_date=self.today,
        )

        self.assertGreaterEqual(regime.rhi_score, 75.0)
        self.assertEqual(regime.regime, V7Regime.BULL_EXPANSION)
        self.assertEqual(regime.min_positions, 25)
        self.assertEqual(regime.max_positions, 30)
        self.assertEqual(regime.cash_buffer_pct, Decimal("0.05"))

        # Verify concentrated apex allocation mode (4 slots, target 4, max 5) and dynamic leverage (2.0x-2.5x)
        conc_regime = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=85.0,
            calculation_date=self.today,
            concentrated_apex_mode=True,
        )
        self.assertEqual(conc_regime.min_positions, 4)
        self.assertEqual(conc_regime.target_positions, 4)
        self.assertEqual(conc_regime.max_positions, 5)
        self.assertGreaterEqual(DEFAULT_V7_CONFIG["regime_capacities"][V7Regime.BULL_EXPANSION]["max_leverage"], Decimal("2.00"))
        self.assertGreaterEqual(DEFAULT_V7_CONFIG["regime_capacities"][V7Regime.BULL_EXPANSION]["dynamic_leverage_high"], Decimal("2.50"))

    def test_rhi_choppy_consolidation_regime(self):
        """Moderate breadth (55%), medium vol (~18%), flat slopes -> CHOPPY_CONSOLIDATION (45 <= RHI < 75)."""
        spy_closes = []
        p = 450.0
        # First 150 bars trending up to 500, then last 100 bars oscillating around 505 (above 200-SMA at ~480)
        for i in range(150):
            p += (500.0 - 450.0) / 150.0
            spy_closes.append(p)
        for i in range(100):
            c = 505.0 + (5.0 * math.sin(i / 4.0))
            spy_closes.append(c)

        regime = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=55.0,
            calculation_date=self.today,
        )

        self.assertGreaterEqual(regime.rhi_score, 45.0)
        self.assertLess(regime.rhi_score, 75.0)
        self.assertEqual(regime.regime, V7Regime.CHOPPY_CONSOLIDATION)
        self.assertEqual(regime.min_positions, 15)
        self.assertEqual(regime.max_positions, 20)
        self.assertEqual(regime.cash_buffer_pct, Decimal("0.20"))

    def test_rhi_defensive_capital_preservation_regime(self):
        """Low breadth (15%), high vol (~35%), downward trending SPY -> DEFENSIVE_CAPITAL_PRESERVATION (RHI < 45)."""
        spy_closes = []
        p = 550.0
        for i in range(250):
            noise = 1.0 + (0.02 if i % 2 == 0 else -0.02)
            p = (p * 0.998) * noise
            spy_closes.append(p)

        regime = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=15.0,
            calculation_date=self.today,
        )

        self.assertLess(regime.rhi_score, 45.0)
        self.assertEqual(regime.regime, V7Regime.DEFENSIVE_CAPITAL_PRESERVATION)
        self.assertEqual(regime.min_positions, 5)
        self.assertEqual(regime.max_positions, 10)
        self.assertEqual(regime.cash_buffer_pct, Decimal("0.50"))
        # Verify Short Alpha configuration in Bear / Defensive regime
        self.assertTrue(regime.is_bear_crash)
        self.assertTrue(DEFAULT_V7_CONFIG["enable_short_alpha"])
        self.assertEqual(DEFAULT_V7_CONFIG["max_short_positions"], 3)
        self.assertGreaterEqual(DEFAULT_V7_CONFIG["bear_margin"], Decimal("1.40"))
        self.assertEqual(DEFAULT_V7_CONFIG["short_pyramid_max_adds"], 2)

    def test_rhi_insufficient_spy_bars_fallback(self):
        """Verify graceful fallback baseline when SPY price data is empty or < 20 bars."""
        regime = calculate_regime_health_index(spy_closes=[100.0, 101.0])
        self.assertEqual(regime.regime, V7Regime.CHOPPY_CONSOLIDATION)
        self.assertEqual(regime.min_positions, 15)
        self.assertEqual(regime.max_positions, 20)
        self.assertIn("Default baseline", regime.summary)

    # =========================================================================
    # 2. MANSFIELD RELATIVE STRENGTH (MRS)
    # =========================================================================

    def test_mansfield_rs_positive_and_rising(self):
        """Stock outperforming SPY over 20, 60, and 120 days with accelerating relative strength (positive slope)."""
        spy_closes = [100.0 * (1.001 ** i) for i in range(150)]
        stock_closes = [100.0 * (1.001 ** i) for i in range(145)]
        p = stock_closes[-1]
        for i in range(5):
            p *= 1.010
            stock_closes.append(p)

        res = calculate_mansfield_rs(stock_closes, spy_closes)
        self.assertTrue(res["is_positive_mrs"])
        self.assertTrue(res["is_positive_slope"])
        self.assertGreater(res["mrs_20"], 0.0)
        self.assertGreater(res["mrs_60"], 0.0)
        self.assertGreater(res["mrs_slope"], 0.0)

    def test_mansfield_rs_negative_or_falling_rejected(self):
        """Stock underperforming SPY has negative MRS and fails filter."""
        stock_closes = [100.0 * (0.998 ** i) for i in range(150)]
        spy_closes = [100.0 * (1.002 ** i) for i in range(150)]

        res = calculate_mansfield_rs(stock_closes, spy_closes)
        self.assertFalse(res["is_positive_mrs"])
        self.assertLess(res["mrs_20"], 0.0)

    def test_mansfield_rs_insufficient_bars(self):
        """Less than 25 bars returns graceful non-positive state."""
        res = calculate_mansfield_rs([10.0] * 10, [10.0] * 10)
        self.assertFalse(res["is_positive_mrs"])
        self.assertFalse(res["is_positive_slope"])

    # =========================================================================
    # 3. CARTER TTM SQUEEZE & CHAIKIN MONEY FLOW (CMF)
    # =========================================================================

    def test_ttm_squeeze_detection_and_breakout(self):
        """Verify volatility compression (BB inside KC) transitioning into breakout with CMF > 0.05."""
        highs = []
        lows = []
        closes = []
        volumes = []

        # 30 bars of tight range (compression)
        p = 100.0
        for i in range(30):
            c = p + (0.1 * math.sin(i))
            h = c + 0.1
            l = c - 0.1
            closes.append(c)
            highs.append(h)
            lows.append(l)
            volumes.append(1000000)

        # Then 10 bars of explosive breakout upwards with strong accumulation (closing at highs)
        for i in range(10):
            c = closes[-1] + 1.5
            h = c + 0.05  # Close right at high -> maximum CMF accumulation
            l = c - 0.80
            closes.append(c)
            highs.append(h)
            lows.append(l)
            volumes.append(4000000)

        res = detect_ttm_squeeze(highs, lows, closes, volumes)
        self.assertTrue(res["is_valid"])
        self.assertTrue(res["squeeze_breakout"])
        self.assertGreater(res["cmf_20"], 0.05)

    def test_choppy_regime_requires_squeeze_breakout_and_cmf(self):
        """In Choppy Consolidation, stocks without squeeze breakout or CMF <= 0 are rejected."""
        regime = V7RegimeHealth(
            rhi_score=55.0,
            regime=V7Regime.CHOPPY_CONSOLIDATION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("495.00"),
            spy_sma_200=Decimal("490.00"),
            spy_sma_50_slope=0.001,
            spy_sma_200_slope=0.001,
            breadth_pct=52.0,
            realized_vol_20=0.18,
            min_positions=15,
            target_positions=18,
            max_positions=20,
            cash_buffer_pct=Decimal("0.20"),
            summary="Choppy",
        )

        closes = [99.2] * 60
        highs = [101.0] * 60
        lows = [99.0] * 60
        volumes = [1000000] * 60

        eval_res = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=regime,
        )
        self.assertFalse(eval_res["is_eligible"])
        self.assertIn("Choppy regime quality filter", eval_res["reason"])

    # =========================================================================
    # 4. RISK PARITY / INVERSE-VOLATILITY DYNAMIC SIZING
    # =========================================================================

    def test_risk_parity_inverse_volatility_sizing(self):
        """Positions are sized inversely proportional to ATR%, clamped strictly in [2.0%, 6.0%]."""
        stock_low = self._create_synthetic_stock("RP_LOW", base_price=100.0)
        stock_mid = self._create_synthetic_stock("RP_MID", base_price=100.0)
        stock_high = self._create_synthetic_stock("RP_HIGH", base_price=100.0)

        candidate_atrs = {
            stock_low: Decimal("0.015"),   # 1.5% ATR -> raw weight 0.015/0.015 = 1.0 -> clamped to 6.0%
            stock_mid: Decimal("0.0375"),  # 3.75% ATR -> raw weight 0.015/0.0375 = 0.40 -> clamped to 6.0%
            stock_high: Decimal("0.100"),  # 10.0% ATR -> raw weight 0.015/0.100 = 0.15 -> clamped to 6.0%
        }

        weights = calculate_risk_parity_weights(
            candidate_atrs=candidate_atrs,
            total_equity=Decimal("100000.00"),
            target_risk_pct=Decimal("0.015"),
            min_weight=Decimal("0.02"),
            max_weight=Decimal("0.06"),
        )

        for stock, w in weights.items():
            self.assertGreaterEqual(w, Decimal("0.02"))
            self.assertLessEqual(w, Decimal("0.06"))

        # Verify candidate evaluation applies [2.0%, 6.0%] clamping
        closes = [100.0 * (1.002 ** i) for i in range(60)]
        highs = [c * 1.08 for c in closes]
        lows = [c * 0.92 for c in closes]
        volumes = [2000000] * 60

        eval_res = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("8.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        if eval_res["is_eligible"]:
            self.assertGreaterEqual(eval_res["weight_pct"], Decimal("0.02"))
            self.assertLessEqual(eval_res["weight_pct"], Decimal("0.06"))

    # =========================================================================
    # 5. CONVEX ASYMMETRIC PYRAMIDING WITH ZERO ADDITIONAL RISK
    # =========================================================================

    def test_convex_pyramiding_tranche_2_at_12_pct_gain(self):
        """
        At +12% gain:
        - Tranche 2 adds 0.35x base tranche notional.
        - Immediately adjusts collective stop loss to (Average Cost + 1.0%), guaranteeing a risk-free winning trade.
        """
        stock = self._create_synthetic_stock("WINNER1", base_price=100.0, trend=0.003)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("113.00"),  # +13% gain >= +12%
            current_value=Decimal("11300.00"),
        )

        buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)

        pyr_sigs = [s for s in buy_sigs if "V7 Pyramid Tranche 2" in s.reason]
        self.assertEqual(len(pyr_sigs), 1)
        sig = pyr_sigs[0]

        # Stop price anchored to dynamic blended cost basis + 1.0% ($104.03)
        expected_stop = Decimal("104.03")
        self.assertEqual(sig.stop_price, expected_stop)
        self.assertGreater(sig.stop_price, pos.average_cost)

        # Notional should be 0.35x base notional ($10,000 * 0.35 = $3,500) -> 3500 // 113 = 30 shares
        self.assertEqual(sig.target_quantity, 30)

    def test_convex_pyramiding_tranche_3_at_28_pct_gain(self):
        """
        At +28% gain with Tranche 2 already added:
        - Tranche 3 adds 0.25x base tranche notional.
        - Collective stop moves to +5% floor anchored to dynamic blended cost basis ($108.89).
        """
        stock = self._create_synthetic_stock("WINNER2", base_price=100.0, trend=0.004)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=135,
            average_cost=Decimal("100.00"),
            current_price=Decimal("130.00"),  # +30% gain >= +28%
            current_value=Decimal("17550.00"),
        )

        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock.id}", 1)

        buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)

        pyr_sigs = [s for s in buy_sigs if "V7 Pyramid Tranche 3" in s.reason]
        self.assertEqual(len(pyr_sigs), 1)
        sig = pyr_sigs[0]

        expected_stop = Decimal("108.89")
        self.assertEqual(sig.stop_price, expected_stop)
        self.assertGreater(sig.stop_price, pos.average_cost)

    def test_pyramiding_max_adds_capped_at_2(self):
        """Pyramiding max adds is capped at 2 (no 4th tranche even at +60% gain)."""
        stock = self._create_synthetic_stock("SUPERWIN", base_price=100.0, trend=0.005)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=160,
            average_cost=Decimal("100.00"),
            current_price=Decimal("160.00"),  # +60% gain
            current_value=Decimal("25600.00"),
        )

        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock.id}", 2)

        buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        pyr_sigs = [s for s in buy_sigs if "V7 Pyramid" in s.reason]
        self.assertEqual(len(pyr_sigs), 0)

    # =========================================================================
    # 6. DYNAMIC KASE/CHANDELIER TRAILING RATCHET
    # =========================================================================

    def test_trailing_ratchet_tightens_with_gain(self):
        """
        Trailing room adapts:
        - < 40% gain: 2.5x ATR
        - 40% to 100% gain: 1.8x ATR (guaranteed +25% floor)
        - >= 100% gain: 1.2x ATR (guaranteed +70% floor)
        """
        stock = self._create_synthetic_stock("RUNNER", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("210.00"),
            current_value=Decimal("21000.00"),
        )
        pos.peak_price = Decimal("215.00")

        pos.current_price = Decimal("165.00")
        exit_plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)

        self.assertIsNotNone(exit_plan)
        self.assertEqual(exit_plan["action"], "SELL")
        self.assertEqual(exit_plan["trigger_type"], "DYNAMIC_TRAILING_STOP")
        self.assertIn("Trailing Ratchet Exit", exit_plan["reason"])

    def test_noise_immune_initial_hard_stop(self):
        """Noise-immune hard stop triggers at -6.5% (clamped strictly in [5.0%, 8.5%])."""
        stock = self._create_synthetic_stock("LOSER", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("93.00"),  # -7.0% loss breaches -6.5%
            current_value=Decimal("9300.00"),
        )

        exit_plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_plan)
        self.assertEqual(exit_plan["action"], "SELL")
        self.assertEqual(exit_plan["trigger_type"], "STOP_LOSS")

    # =========================================================================
    # 7. DB STATE PERSISTENCE & SERVER REBOOT IDEMPOTENCY
    # =========================================================================

    def test_pyramid_state_reconstruction_across_server_reboot(self):
        """
        When cache is cleared (simulating server reboot), pyramiding count and peak prices
        are reconstructed accurately from DB TradingSignal records and filled Trade history.
        """
        stock = self._create_synthetic_stock("REBOOT_TEST", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("12000.00"),
        )

        TradingSignal.objects.create(
            stock=stock,
            signal_date=self.today - timedelta(days=2),
            signal_type="BUY",
            target_quantity=30,
            reason="V7 Pyramid Tranche 2 (+12% gain runner compounding)",
            is_executed=True,
        )

        cache.clear()

        adds_done, base_notional = self.engine.get_pyramid_state(self.portfolio, stock, pos)
        self.assertEqual(adds_done, 1)

    # =========================================================================
    # 8. DUPLICATE ORDER SUPPRESSION & RATE LIMITING
    # =========================================================================

    def test_in_flight_duplicate_buy_prevention(self):
        """In-flight atomic lock and pending buy check suppress duplicate buy orders."""
        stock = self._create_synthetic_stock("DUPCHECK", base_price=100.0)
        sig = TradingSignal(
            stock=stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=50,
            target_value=Decimal("5000.00"),
            order_type="MARKET",
            reason="V7 Squeeze Breakout",
        )

        cache.set(f"v7_inflight_{self.portfolio.id}_{stock.id}", True, timeout=60)

        res = self.engine.execute_v7_rebalance(self.portfolio, [sig], [])
        self.assertEqual(res["bought_count"], 0)
        self.assertTrue(sig.is_executed)

    def test_rate_limiter_throttles_at_25_orders_per_minute(self):
        """When 25 orders are executed in last 60s, rate limiter halts further buys to eliminate runaway loops."""
        for i in range(25):
            st = self._create_synthetic_stock(f"THROTTLE{i}", base_price=50.0)
            Trade.objects.create(
                portfolio=self.portfolio,
                stock=st,
                trade_type="BUY",
                order_type="MARKET",
                quantity=10,
                status="FILLED",
                created_at=timezone.now(),
            )

        new_stock = self._create_synthetic_stock("NEWBUY", base_price=100.0)
        sig = TradingSignal(
            stock=new_stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=20,
            target_value=Decimal("2000.00"),
            order_type="MARKET",
            reason="V7 Momentum",
        )

        res = self.engine.execute_v7_rebalance(self.portfolio, [sig], [])
        self.assertEqual(res["bought_count"], 0)
        self.assertIn("Throttled by V7 rate limiter", sig.reason)

    def test_sizing_is_clamped_to_per_stock_capital_cap(self):
        """
        Percentage-based sizing must never exceed SystemSettings.max_capital_per_stock,
        because RiskGatekeeper rejects any order above that absolute dollar cap.
        """
        self.settings.max_capital_per_stock = Decimal("5000.00")
        self.settings.save(update_fields=["max_capital_per_stock"])

        stock = self._create_synthetic_stock("CAPCLAMP", base_price=100.0)
        cand = V7Candidate(
            stock=stock,
            score=95.0,
            archetype=V7Archetype.EXPANSION_MOMENTUM,
            current_price=Decimal("100.00"),
            pivot_price=Decimal("100.00"),
            stop_price=Decimal("94.00"),
            stop_distance=Decimal("6.00"),
            trail_percent=Decimal("5.00"),
            target_value=Decimal("25000.00"),
            target_quantity=250,
            weight_pct=Decimal("0.25"),
            atr_14=Decimal("2.00"),
            atr_pct=Decimal("0.02"),
            mrs_score=2.0,
            mrs_slope=0.5,
            cmf_20=0.1,
            squeeze_status="off",
            reason="[V7 Momentum] oversized test candidate",
        )

        capped = self.engine._apply_per_stock_capital_cap([cand], Decimal("100000.00"))
        self.assertEqual(len(capped), 1)
        self.assertLessEqual(capped[0].target_value, Decimal("5000.00"))
        self.assertEqual(capped[0].target_quantity, 50)
        self.assertIn("per-stock limit", capped[0].reason)

    def test_execution_trims_oversized_buy_to_cap(self):
        """An oversized signal is trimmed at execution time so the order is not rejected."""
        self.settings.max_capital_per_stock = Decimal("5000.00")
        self.settings.save(update_fields=["max_capital_per_stock"])

        stock = self._create_synthetic_stock("CAPEXEC", base_price=100.0)
        stock.latest_close_price = Decimal("100.00")

        sig = TradingSignal(
            stock=stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=500,
            target_value=Decimal("50000.00"),
            order_type="MARKET",
            reason="V7 Oversized Momentum",
        )

        res = self.engine.execute_v7_rebalance(self.portfolio, [sig], [])
        self.assertEqual(res["bought_count"], 1)
        self.assertEqual(sig.target_quantity, 50)
        self.assertEqual(res["bought_trades"][0].quantity, 50)
        self.assertLessEqual(res["bought_trades"][0].quantity * Decimal("100.00"), Decimal("5000.00"))

    def test_execution_blocks_buy_when_cap_already_held(self):
        """A pyramid add is refused when the existing holding already fills the cap."""
        self.settings.max_capital_per_stock = Decimal("5000.00")
        self.settings.save(update_fields=["max_capital_per_stock"])

        stock = self._create_synthetic_stock("CAPHELD", base_price=100.0)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=50,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("5000.00"),
        )
        sig = TradingSignal(
            stock=stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=30,
            target_value=Decimal("3000.00"),
            order_type="MARKET",
            reason="V7 Pyramid Tranche 2",
        )

        res = self.engine.execute_v7_rebalance(self.portfolio, [sig], [])
        self.assertEqual(res["bought_count"], 0)
        self.assertTrue(sig.is_executed)
        self.assertIn("per-stock capital cap", sig.reason)

    # =========================================================================
    # 9. SECTOR CONCENTRATION & NORMALIZATION
    # =========================================================================

    def test_sector_normalization(self):
        """Normalizes varied sector strings and aliases."""
        self.assertEqual(normalize_v7_sector("technology / growth"), "Technology")
        self.assertEqual(normalize_v7_sector("tech"), "Technology")
        self.assertEqual(normalize_v7_sector("semiconductors"), "Semiconductors")
        self.assertEqual(normalize_v7_sector("consumer staples"), "Consumer Defensive")
        self.assertEqual(normalize_v7_sector("", ticker="NVDA"), "Semiconductors")

    # =========================================================================
    # 10. END-TO-END CYCLE & AUTOTRADER DISPATCH
    # =========================================================================

    def test_execute_v7_cycle_end_to_end(self):
        """Full end-to-end execution of V7 cycle with automation log recording."""
        stock = self._create_synthetic_stock("APEX", base_price=100.0, trend=0.003)

        res = self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        self.assertTrue(res["success"])
        self.assertIn("V7 Cycle complete", res["message"])

        log = AutomationLog.objects.filter(details__icontains="StrategyV7 Titan").first()
        self.assertIsNotNone(log)

    def test_get_strategy_v7_engine_factory(self):
        """Verify factory function properly configures engine instance."""
        eng = get_strategy_v7_engine(settings=self.settings, portfolio=self.portfolio)
        self.assertIsInstance(eng, StrategyV7Engine)
        self.assertEqual(eng.portfolio, self.portfolio)

    def test_run_strategy_cycle_alias(self):
        """Verify run_strategy_cycle delegates to execute_v7_cycle."""
        stock = self._create_synthetic_stock("ALIAS_TEST", base_price=100.0)
        res = self.engine.run_strategy_cycle(calculation_date=self.today)
        self.assertTrue(res["success"])

    def test_broad_sector_grouping(self):
        """Verify broad sector grouping correctly collapses subsectors."""
        self.assertEqual(normalize_v7_sector("semiconductors", broad_grouping=True), "Technology")
        self.assertEqual(normalize_v7_sector("consumer staples", broad_grouping=True), "Consumer")
        self.assertEqual(normalize_v7_sector("consumer discretionary", broad_grouping=True), "Consumer")
        self.assertEqual(normalize_v7_sector("communication services", broad_grouping=True), "Communication")

    def test_sector_concentration_cap_enforced(self):
        """Verify candidate is rejected when sector concentration limit is reached."""
        current_counts = {"Technology": 6}
        eval_res = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[101.0] * 60,
            lows=[99.0] * 60,
            volumes=[1000000] * 60,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
            sector="Technology",
            current_sector_counts=current_counts,
            max_per_sector=6,
        )
        self.assertFalse(eval_res["is_eligible"])
        self.assertIn("Sector concentration limit reached", eval_res["reason"])

    def test_penny_stock_and_sma50_filters(self):
        """Verify penny stocks (< $1.00) and stocks below 50-SMA are rejected."""
        # Penny stock
        penny_res = evaluate_v7_candidate(
            closes=[0.50] * 60,
            highs=[0.55] * 60,
            lows=[0.45] * 60,
            volumes=[1000000] * 60,
            atr_14=Decimal("0.05"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(penny_res["is_eligible"])
        self.assertIn("Penny stock filter", penny_res["reason"])

        # Below 50-SMA: price declining
        declining_closes = [100.0 - (0.5 * i) for i in range(60)]
        below_sma_res = evaluate_v7_candidate(
            closes=declining_closes,
            highs=[c + 1.0 for c in declining_closes],
            lows=[c - 1.0 for c in declining_closes],
            volumes=[1000000] * 60,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(below_sma_res["is_eligible"])
        self.assertIn("price below 50-SMA", below_sma_res["reason"])

    def test_defensive_regime_filtering_and_pruning(self):
        """In Defensive mode, non-defensive high-vol stocks are excluded, and underwater positions pruned."""
        defensive_regime = V7RegimeHealth(
            rhi_score=30.0,
            regime=V7Regime.DEFENSIVE_CAPITAL_PRESERVATION,
            spy_price=Decimal("450.00"),
            spy_sma_50=Decimal("460.00"),
            spy_sma_200=Decimal("470.00"),
            spy_sma_50_slope=-0.01,
            spy_sma_200_slope=-0.005,
            breadth_pct=20.0,
            realized_vol_20=0.35,
            min_positions=5,
            target_positions=8,
            max_positions=10,
            cash_buffer_pct=Decimal("0.50"),
            summary="Defensive",
        )

        # Non-defensive tech stock with 4% ATR%
        eval_res = evaluate_v7_candidate(
            closes=[100.0] * 60,
            highs=[104.0] * 60,
            lows=[96.0] * 60,
            volumes=[1000000] * 60,
            atr_14=Decimal("4.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=defensive_regime,
            sector="Technology",
        )
        self.assertFalse(eval_res["is_eligible"])
        self.assertIn("Defensive regime filter", eval_res["reason"])

        # Prune underwater position in defensive regime
        stock = self._create_synthetic_stock("UNDERWATER", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("97.00"),  # -3.0% loss (< -2.0%)
            current_value=Decimal("9700.00"),
        )
        exit_plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today, regime_health=defensive_regime)
        self.assertIsNotNone(exit_plan)
        self.assertEqual(exit_plan["trigger_type"], "DEFENSIVE_REGIME_PRUNE")

    def test_convex_pyramiding_collective_stop_breach(self):
        """Collective stop breach after Tranche 2 (+12% add) triggers PYRAMID_COLLECTIVE_STOP sell."""
        stock = self._create_synthetic_stock("PYR_STOP_TEST", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=135,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.50"),  # below avg_cost + 1.0% ($101.00)
            current_value=Decimal("13567.50"),
        )
        _safe_cache_set(f"v7_pyr_{self.portfolio.id}_{stock.id}", 1)

        exit_plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_plan)
        self.assertEqual(exit_plan["trigger_type"], "PYRAMID_COLLECTIVE_STOP")
        self.assertIn("Collective Stop breached", exit_plan["reason"])

    def test_trailing_ratchet_mid_stage_40_to_100_pct(self):
        """Between +40% and +100% gain: 1.8x ATR trailing ratchet with guaranteed +25% floor."""
        stock = self._create_synthetic_stock("MID_STAGE", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("124.00"),  # pulled back below +25% floor ($125.00)
            current_value=Decimal("12400.00"),
        )
        pos.peak_price = Decimal("150.00")  # peak gain +50%

        exit_plan = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_plan)
        self.assertEqual(exit_plan["trigger_type"], "DYNAMIC_TRAILING_STOP")

    def test_duplicate_sell_order_prevention(self):
        """Verify duplicate sell signals are ignored when a sell trade is already pending."""
        stock = self._create_synthetic_stock("DUPSELL", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )

        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            order_type="MARKET",
            quantity=100,
            status="PENDING",
            is_settled=False,
        )

        sig = TradingSignal(
            stock=stock,
            signal_date=self.today,
            signal_type="SELL",
            target_quantity=100,
            reason="V7 Risk Exit",
        )

        res = self.engine.execute_v7_rebalance(self.portfolio, [], [sig])
        self.assertEqual(res["sold_count"], 0)
        self.assertTrue(sig.is_executed)

    def test_autotrader_dispatches_v7_strategy(self):
        """Verify AutoTrader dispatches Strategy V7 when SystemSettings.strategy == 'v7'."""
        from trading.services.autotrader import AutoTrader
        self.settings.strategy = "v7"
        self.settings.save(update_fields=["strategy"])

        autotrader = AutoTrader(portfolio=self.portfolio)
        stock = self._create_synthetic_stock("AUTOTRADE_V7", base_price=100.0)

        res = autotrader.execute_trading_cycle(force=True)
        self.assertTrue(res.get("success", False))
        self.assertIn("V7", res.get("message", ""))

    # =========================================================================
    # 8. BI-DIRECTIONAL SHORT ALPHA ENGINE & VELOCITY ALPHA TESTS
    # =========================================================================

    def test_bi_directional_short_alpha_candidate_evaluation(self):
        """
        In Bear/Crash regimes:
        - Stocks trading below 20-SMA with negative 5-day / 1-month momentum
          are evaluated for Short Alpha with archetype SHORT_BREAKDOWN.
        - Noise-immune stop loss is set at 11% above entry price.
        - Stocks with positive momentum or above 20-SMA are rejected.
        """
        # 1. Technical breakdown stock: falling price below 20-SMA
        closes = [100.0 * (0.995 ** i) for i in range(40)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.98 for c in closes]
        volumes = [2000000] * 40

        eval_breakdown = evaluate_v7_short_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            portfolio_equity=Decimal("100000.00"),
            ticker="BREAKDOWN",
            open_short_slots=3,
        )
        self.assertTrue(eval_breakdown["is_eligible"])
        self.assertEqual(eval_breakdown["archetype"], V7Archetype.SHORT_BREAKDOWN)
        self.assertGreater(eval_breakdown["stop_price"], eval_breakdown["current_price"])
        self.assertIn("[SHORT]", eval_breakdown["reason"])

        expected_stop = (eval_breakdown["current_price"] * Decimal("1.11")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertAlmostEqual(float(eval_breakdown["stop_price"]), float(expected_stop), places=1)

        # 2. Strong uptrending stock: should NOT be eligible for short
        up_closes = [100.0 * (1.005 ** i) for i in range(40)]
        up_highs = [c * 1.01 for c in up_closes]
        up_lows = [c * 0.98 for c in up_closes]
        eval_uptrend = evaluate_v7_short_candidate(
            closes=up_closes,
            highs=up_highs,
            lows=up_lows,
            volumes=volumes,
            portfolio_equity=Decimal("100000.00"),
            ticker="UPTREND",
            open_short_slots=3,
        )
        self.assertFalse(eval_uptrend["is_eligible"])

    def test_bear_crash_freezes_longs_and_deploys_short_slots(self):
        """
        During Bear/Crash regime (SPY below 50-SMA / plunge):
        - Long entries are completely frozen (0 longs).
        - Up to 3 Short Alpha slots are screened and deployed on breakdown stocks.
        """
        # Create breakdown stock in DB
        stock_short = self._create_synthetic_stock("CRASH_SHORT", base_price=100.0, trend=-0.01)

        crash_regime = V7RegimeHealth(
            rhi_score=25.0,
            regime=V7Regime.DEFENSIVE_CAPITAL_PRESERVATION,
            spy_price=Decimal("450.00"),
            spy_sma_50=Decimal("480.00"),
            spy_sma_200=Decimal("490.00"),
            spy_sma_50_slope=-0.02,
            spy_sma_200_slope=-0.01,
            breadth_pct=15.0,
            realized_vol_20=0.38,
            min_positions=5,
            target_positions=8,
            max_positions=10,
            cash_buffer_pct=Decimal("0.50"),
            summary="Bear/Crash Breakdown",
            is_bear_crash=True,
        )

        with patch.object(self.engine, "calculate_regime", return_value=crash_regime):
            buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)

            # ZERO long buy signals generated
            long_buys = [s for s in buy_sigs if "[SHORT COVER]" not in s.reason]
            self.assertEqual(len(long_buys), 0)

            # Short alpha signals deployed in sell_signals with [SHORT]
            short_sells = [s for s in sell_sigs if "[SHORT]" in s.reason]
            self.assertGreaterEqual(len(short_sells), 1)
            self.assertLessEqual(len(short_sells), 3)
            for ss in short_sells:
                self.assertIsNotNone(ss.stop_price)

        # Verify 2-Tier Short Alpha Pyramiding (+18% short profit triggers Tranche 2 add)
        stock_pyr = self._create_synthetic_stock("PYR_SHORT", base_price=100.0)
        pos_short = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_pyr,
            quantity=-100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("82.00"),  # +18% profit on short (>= 15% tier 1 hurdle)
            current_value=Decimal("-8200.00"),
        )
        with patch.object(self.engine, "calculate_regime", return_value=crash_regime):
            _, pyr_sells = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
            pyr_sigs = [s for s in pyr_sells if "[SHORT PYRAMID]" in s.reason and s.stock == stock_pyr]
            self.assertEqual(len(pyr_sigs), 1)
            self.assertIn("Tranche 2", pyr_sigs[0].reason)
            self.assertTrue(pyr_sigs[0].is_short_authorized)

    def test_short_position_noise_immune_stop_and_trailing_ratchet(self):
        """
        Risk management on active short position (quantity < 0):
        1. Noise-immune Hard Stop: +11% price bounce triggers SHORT_STOP_LOSS (BUY to cover).
        2. Breakeven Ratchet: at +12% short profit, stop moves to entry - 2.0%.
        3. Dynamic Trailing Stop: at +25% peak short gain, a 22% bounce from trough triggers cover.
        4. Bull Recovery Cover: market transition back to Bull triggers cover.
        """
        stock = self._create_synthetic_stock("SHORT_POS", base_price=100.0)

        # 1. Test Hard Stop on Short (+11% loss)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=-100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("111.50"),  # price rose to $111.50 (+11.5% loss on short)
            current_value=Decimal("-11150.00"),
        )
        exit_sl = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_sl)
        self.assertEqual(exit_sl["action"], "BUY")
        self.assertEqual(exit_sl["trigger_type"], "SHORT_STOP_LOSS")
        self.assertIn("Noise-immune Short Stop Loss", exit_sl["reason"])

        # 2. Test Breakeven Ratchet (+12% profit floor)
        pos.current_price = Decimal("98.50")
        pos.trough_price = Decimal("86.00")  # peak short gain +14% (>= 12%)
        _safe_cache_set(f"v7_trough_{self.portfolio.id}_{stock.id}", Decimal("86.00"))

        exit_be = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_be)
        self.assertEqual(exit_be["action"], "BUY")
        self.assertEqual(exit_be["trigger_type"], "SHORT_BREAKEVEN_STOP")

        # 3. Test Dynamic Trailing Stop from Trough
        pos.current_price = Decimal("78.00")
        pos.trough_price = Decimal("60.00")  # peak short gain +40%, trough at $60
        _safe_cache_set(f"v7_trough_{self.portfolio.id}_{stock.id}", Decimal("60.00"))

        exit_trail = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(exit_trail)
        self.assertEqual(exit_trail["action"], "BUY")
        self.assertEqual(exit_trail["trigger_type"], "SHORT_DYNAMIC_TRAILING_STOP")

        # 4. Test Bull Recovery Cover
        bull_regime = V7RegimeHealth(
            rhi_score=80.0,
            regime=V7Regime.BULL_EXPANSION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("480.00"),
            spy_sma_200=Decimal("450.00"),
            spy_sma_50_slope=0.02,
            spy_sma_200_slope=0.01,
            breadth_pct=85.0,
            realized_vol_20=0.12,
            min_positions=25,
            target_positions=28,
            max_positions=30,
            cash_buffer_pct=Decimal("0.05"),
            summary="Bull",
        )
        pos.current_price = Decimal("80.00")
        pos.trough_price = Decimal("75.00")
        _safe_cache_set(f"v7_trough_{self.portfolio.id}_{stock.id}", Decimal("75.00"))

        exit_bull = self.engine.evaluate_v7_position_risk(pos, calculation_date=self.today, regime_health=bull_regime)
        self.assertIsNotNone(exit_bull)
        self.assertEqual(exit_bull["action"], "BUY")
        self.assertEqual(exit_bull["trigger_type"], "BULL_RECOVERY_COVER")

    def test_bull_regime_multi_timeframe_velocity_alpha(self):
        """
        In Bull regime, fresh 5-day / 10-day velocity scoring and volume surge
        boost candidate score and award Apex conviction multiplier (up to 8% ceiling).
        """
        closes = [100.0] * 55 + [100.0 * (1.025 ** (i + 1)) for i in range(5)]
        highs = [c + 0.05 for c in closes]
        lows = [c - 0.95 for c in closes]
        volumes = [1000000] * 59 + [4000000]

        bull_regime = V7RegimeHealth(
            rhi_score=85.0,
            regime=V7Regime.BULL_EXPANSION,
            spy_price=Decimal("500.00"),
            spy_sma_50=Decimal("480.00"),
            spy_sma_200=Decimal("450.00"),
            spy_sma_50_slope=0.02,
            spy_sma_200_slope=0.01,
            breadth_pct=85.0,
            realized_vol_20=0.12,
            min_positions=25,
            target_positions=28,
            max_positions=30,
            cash_buffer_pct=Decimal("0.05"),
            summary="Bull",
        )

        eval_res = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=bull_regime,
        )
        self.assertTrue(eval_res["is_eligible"])
        self.assertGreater(eval_res["score"], 50.0)
        self.assertEqual(eval_res["weight_pct"], Decimal("0.08"))


class BenchmarkRegimeHonestyTests(TestCase):
    """The regime must come from SPY, never from a stand-in stock's bars."""

    def setUp(self):
        cache.clear()
        self.today = date(2026, 10, 16)

    def _seed_bars(self, stock, bars=60, start=Decimal("100.00")):
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=self.today - timedelta(days=i),
                    open_price=start + i,
                    high=start + i + 1,
                    low=start + i - 1,
                    close=start + i,
                    volume=1_000_000,
                )
                for i in range(bars)
            ]
        )

    def test_regime_refuses_to_substitute_another_stock_for_spy(self):
        decoy = Stock.objects.create(ticker="AAPL", name="Apple", is_active=True)
        self._seed_bars(decoy)

        regime = StrategyV7Engine().calculate_regime(calculation_date=self.today)

        self.assertFalse(regime.has_spy_data)
        # Baseline RHI, not a bullish reading borrowed from AAPL's uptrend.
        self.assertEqual(regime.rhi_score, 60.0)

    def test_regime_reports_real_spy_history_as_present(self):
        spy = Stock.objects.create(ticker="SPY", name="SPY", is_active=False)
        self._seed_bars(spy, bars=250)

        regime = StrategyV7Engine().calculate_regime(calculation_date=self.today)

        self.assertTrue(regime.has_spy_data)

    def test_display_regime_uses_the_v7_score_the_engine_trades_on(self):
        from trading.services.market_regime import get_display_regime

        health = calculate_regime_health_index(
            spy_closes=[100.0 + i * 0.1 for i in range(250)],
            universe_breadth_pct=50.0,
        )
        health.rhi_score = 66.5
        health.regime = V7Regime.CHOPPY_CONSOLIDATION

        with patch.object(StrategyV7Engine, "calculate_regime", return_value=health):
            data = get_display_regime(strategy="v7")

        self.assertEqual(data["rhi_score"], 66.5)
        self.assertEqual(data["rhi_category"], "Choppy")
        self.assertEqual(data["status"], V7Regime.CHOPPY_CONSOLIDATION)

    def test_benchmark_seed_creates_an_inactive_spy(self):
        from trading.services.market_regime import ensure_benchmark_history

        with patch(
            "trading.services.momentum_calculator.get_momentum_calculator"
        ) as get_calc:
            get_calc.return_value.backfill_price_data.return_value = 0
            ensure_benchmark_history()

        spy = Stock.objects.get(ticker="SPY")
        self.assertFalse(spy.is_active)

    def test_benchmark_seed_never_leaves_an_active_spy(self):
        from trading.services.market_regime import ensure_benchmark_history

        Stock.objects.create(ticker="SPY", name="SPY", is_active=True)
        with patch(
            "trading.services.momentum_calculator.get_momentum_calculator"
        ) as get_calc:
            get_calc.return_value.backfill_price_data.return_value = 0
            ensure_benchmark_history()

        self.assertFalse(Stock.objects.get(ticker="SPY").is_active)


class QualityDipReboundTests(TestCase):
    """V7 must be able to buy a crashed long-term leader without buying a knife."""

    def setUp(self):
        cache.clear()

    def _regime(self):
        return V7RegimeHealth(
            rhi_score=55,
            regime=V7Regime.CHOPPY_CONSOLIDATION,
            spy_price=Decimal("500"),
            spy_sma_50=Decimal("490"),
            spy_sma_200=Decimal("470"),
            spy_sma_50_slope=0.1,
            spy_sma_200_slope=0.1,
            breadth_pct=50,
            realized_vol_20=0.2,
            min_positions=15,
            target_positions=17,
            max_positions=20,
            cash_buffer_pct=Decimal("0.05"),
            summary="chop",
        )

    def _leader_series(self):
        # Long base, sharp leadership run, then a ~20% crash that stabilises.
        closes = [100.0] * 150
        for i in range(1, 51):
            closes.append(100.0 + 100.0 * i / 50.0)
        for i in range(1, 21):
            closes.append(200.0 - 40.0 * i / 20.0)
        closes[-2] = 159.5
        closes[-1] = 160.5
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        highs[-1] = 163.0
        lows[-1] = 158.0
        return closes, highs, lows

    def test_crashed_leader_is_bought_in_choppy_regime(self):
        closes, highs, lows = self._leader_series()
        spy_closes = [100.0 + i * 0.2 for i in range(len(closes))]

        result = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=[2_000_000] * len(closes),
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=self._regime(),
            spy_closes=spy_closes,
            ticker="NVDA",
            sector="Semiconductors",
        )

        self.assertTrue(result["is_eligible"], result.get("reason"))
        self.assertTrue(result["is_dip_rebound"])
        self.assertEqual(result["archetype"], V7Archetype.QUALITY_DIP_REBOUND)
        self.assertIn("Quality dip", result["reason"])
        # Half-size entry: 6% risk-parity cap becomes 3%.
        self.assertLessEqual(result["weight_pct"], Decimal("0.03"))
        self.assertGreaterEqual(result["target_quantity"], 1)

    def test_falling_knife_is_rejected(self):
        closes, highs, lows = self._leader_series()
        closes[-1] = 157.0
        highs[-1] = 161.0
        lows[-1] = 157.0  # closes exactly at the low, and makes a new 5-day low
        spy_closes = [100.0 + i * 0.2 for i in range(len(closes))]

        result = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=[2_000_000] * len(closes),
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=self._regime(),
            spy_closes=spy_closes,
            ticker="NVDA",
            sector="Semiconductors",
        )

        self.assertFalse(result["is_eligible"])
        self.assertNotEqual(result.get("archetype"), V7Archetype.QUALITY_DIP_REBOUND)

    def test_crash_below_200_sma_is_rejected(self):
        closes = [100.0] * 150
        for i in range(1, 51):
            closes.append(100.0 + 100.0 * i / 50.0)
        for i in range(1, 41):
            closes.append(200.0 - 100.0 * i / 40.0)
        closes[-2] = 101.0
        closes[-1] = 102.0
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        highs[-1] = 104.0
        lows[-1] = 100.0
        spy_closes = [100.0 + i * 0.2 for i in range(len(closes))]

        result = evaluate_v7_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=[2_000_000] * len(closes),
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            regime_health=self._regime(),
            spy_closes=spy_closes,
            ticker="MU",
            sector="Semiconductors",
        )

        self.assertFalse(result["is_eligible"])

    def test_mean_reversion_filter_exposes_rsi_2(self):
        from trading.services.strategy_v7 import evaluate_mean_reversion_filter

        data = evaluate_mean_reversion_filter([100.0] * 30)
        self.assertIn("rsi_2", data)





class UniverseScaleTests(TestCase):
    """The bundled universe must be far larger than the old 100-name cap and
    must flow through seeding and breadth computation without truncation."""

    def test_bundled_constituent_list_exceeds_500_names(self):
        from trading.services.sp500_constituents import SP500_CONSTITUENTS

        self.assertGreater(len(SP500_CONSTITUENTS), 500)
        self.assertIn("NVDA", SP500_CONSTITUENTS)
        self.assertIn("MU", SP500_CONSTITUENTS)

    def test_seeding_materialises_the_full_universe(self):
        from trading.services.sp500_constituents import SP500_CONSTITUENTS
        from trading.services.universe_seeder import ensure_universe_seeded

        created = ensure_universe_seeded()
        self.assertEqual(created, len(SP500_CONSTITUENTS))
        self.assertGreaterEqual(Stock.objects.count(), 500)
        # Idempotent: a second boot creates nothing new.
        self.assertEqual(ensure_universe_seeded(), 0)

    def test_universe_breadth_is_not_truncated_at_100_names(self):
        """150 active names above their 50-SMA must all count, not the first 100."""
        today = timezone.now().date()
        for i in range(150):
            stock = Stock.objects.create(
                ticker=f"BC{i:03d}",
                name=f"Breadth Co {i}",
                is_active=True,
            )
            closes = [100.0 + (1.0 if i % 2 == 0 else -1.0) * j for j in range(50)]
            PriceData.objects.bulk_create(
                [
                    PriceData(stock=stock, date=today - timedelta(days=49 - j), close=Decimal(str(c)), open_price=Decimal(str(c)), high=Decimal(str(c)), low=Decimal(str(c)), volume=1000)
                    for j, c in enumerate(closes)
                ]
            )

        portfolio = Portfolio.objects.create(
            name="Breadth Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        engine = get_strategy_v7_engine(portfolio=portfolio)
        breadth = engine._calculate_universe_breadth(today)
        # 75 of the 150 synthetic names have a rising series (latest >= mean).
        self.assertGreater(breadth, 0.0)
        self.assertLessEqual(breadth, 100.0)
        # If the old [:100] slice were still present the ratio would be distorted;
        # with all 150 counted and exactly half rising, breadth is ~50%.
        self.assertAlmostEqual(breadth, 50.0, delta=1.0)


class LongTermSleeveTests(TestCase):
    """Positions split into a 5-name long-term sleeve and normal rotation."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="Long Term Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        start = date.today() - timedelta(days=300)
        # Seven durable leaders (above rising 200-SMA, positive 12m return).
        for i in range(7):
            stock = Stock.objects.create(ticker=f"DUR{i}", name=f"Durable {i}", is_active=True)
            rows = []
            price = 100.0
            for j in range(260):
                price *= 1.0012 + (0.004 if j % 2 else -0.004)
                d = start + timedelta(days=j)
                rows.append(PriceData(stock=stock, date=d, open_price=Decimal(str(round(price, 4))),
                                      high=Decimal(str(round(price, 4))), low=Decimal(str(round(price, 4))),
                                      close=Decimal(str(round(price, 4))), volume=1_000_000))
            PriceData.objects.bulk_create(rows, batch_size=500)
            Position.objects.create(portfolio=self.portfolio, stock=stock, quantity=10,
                                    average_cost=Decimal("100.00"), current_price=Decimal("120.00"),
                                    current_value=Decimal("1200.00"))

        # Two broken names: below a falling 200-SMA and negative over 12 months.
        for i in range(2):
            stock = Stock.objects.create(ticker=f"BRK{i}", name=f"Broken {i}", is_active=True)
            rows = []
            price = 200.0
            for j in range(260):
                price *= 0.998
                d = start + timedelta(days=j)
                rows.append(PriceData(stock=stock, date=d, open_price=Decimal(str(round(price, 4))),
                                      high=Decimal(str(round(price, 4))), low=Decimal(str(round(price, 4))),
                                      close=Decimal(str(round(price, 4))), volume=1_000_000))
            PriceData.objects.bulk_create(rows, batch_size=500)
            Position.objects.create(portfolio=self.portfolio, stock=stock, quantity=10,
                                    average_cost=Decimal("200.00"), current_price=Decimal("120.00"),
                                    current_value=Decimal("1200.00"))

    def test_positions_default_to_normal(self):
        pos = self.portfolio.positions.first()
        self.assertFalse(pos.is_long_term)

    def test_only_five_durable_leaders_are_tagged_long_term(self):
        engine = get_strategy_v7_engine(portfolio=self.portfolio)
        tagged = engine.classify_long_term_positions(self.portfolio)

        self.assertEqual(len(tagged), 5)
        self.assertEqual(self.portfolio.positions.filter(is_long_term=True).count(), 5)
        self.assertEqual(
            self.portfolio.positions.filter(stock__ticker__startswith="BRK", is_long_term=True).count(),
            0,
            "a broken downtrend must never enter the long-term sleeve",
        )
        self.assertTrue(all(t.startswith("DUR") for t in tagged))

    def test_rerun_is_idempotent_and_caps_at_five(self):
        engine = get_strategy_v7_engine(portfolio=self.portfolio)
        engine.classify_long_term_positions(self.portfolio, max_slots=3)
        self.assertEqual(self.portfolio.positions.filter(is_long_term=True).count(), 3)
        engine.classify_long_term_positions(self.portfolio)
        self.assertEqual(self.portfolio.positions.filter(is_long_term=True).count(), 5)


class StrategyV7DurableStateTests(TestCase):
    """The cycle must mark every open position (longs and shorts) to market
    before sizing, because short liabilities are excluded from equity otherwise."""

    def setUp(self):
        cache.clear()
        TradingSignal.objects.all().delete()
        self.today = timezone.now().date()
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v7"
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Durable State Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.engine = StrategyV7Engine(
            portfolio_or_settings=self.portfolio, settings=self.settings
        )

    def _flat_stock(self, ticker: str, price: float, bars: int = 40, low: float = None) -> Stock:
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker, defaults={"name": ticker, "is_active": True, "sector": "Technology"}
        )
        stock.price_data.all().delete()
        rows = []
        for i in range(bars):
            d = self.today - timedelta(days=(bars - i))
            lo = low if low is not None else price * 0.995
            rows.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(price)),
                    high=Decimal(str(price * 1.005)),
                    low=Decimal(str(lo)),
                    close=Decimal(str(price)),
                    volume=2_000_000,
                )
            )
        PriceData.objects.bulk_create(rows)
        stock.latest_close_price = Decimal(str(price))
        return stock

    def test_cycle_marks_shorts_to_market_and_counts_their_liability(self):
        long_stock = self._flat_stock("LONGMARK", 120.0)
        short_stock = self._flat_stock("SHORTMARK", 90.0)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=long_stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=short_stock,
            quantity=-5,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("-500.00"),
        )

        regime = V7RegimeHealth(
            rhi_score=80.0,
            regime=V7Regime.BULL_EXPANSION,
            spy_price=Decimal("400"),
            spy_sma_50=Decimal("390"),
            spy_sma_200=Decimal("380"),
            spy_sma_50_slope=1.0,
            spy_sma_200_slope=1.0,
            breadth_pct=70.0,
            realized_vol_20=12.0,
            min_positions=25,
            target_positions=28,
            max_positions=30,
            cash_buffer_pct=Decimal("0.05"),
            summary="test regime",
        )

        with patch("trading.services.strategy_v7.get_order_router") as mock_router, \
             patch.object(StrategyV7Engine, "calculate_regime", return_value=regime), \
             patch.object(StrategyV7Engine, "generate_trading_signals", return_value=([], [])), \
             patch.object(
                 StrategyV7Engine,
                 "execute_v7_rebalance",
                 return_value={"success": True, "sold_count": 0, "bought_count": 0},
             ):
            mock_router.return_value.evaluate_pending_orders.return_value = []
            result = self.engine.execute_v7_cycle(self.portfolio, self.today)

        self.assertTrue(result["success"])
        short_pos = self.portfolio.positions.get(stock=short_stock)
        long_pos = self.portfolio.positions.get(stock=long_stock)
        self.assertEqual(short_pos.current_price, Decimal("90.0000"))
        self.assertEqual(short_pos.current_value, Decimal("-450.00"))
        self.assertEqual(long_pos.current_value, Decimal("1200.00"))
        self.assertEqual(
            self.portfolio.total_value,
            Decimal("100750.00"),
            "equity must net the short liability: 100000 cash + 1200 long - 450 short",
        )
