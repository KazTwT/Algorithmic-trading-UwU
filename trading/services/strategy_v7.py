"""
Strategy V7 Titan: Institutional Quant Architecture
==================================================

Key Architectural Pillars:
1. Multi-Regime Adaptive Alpha (Regime Health Index - RHI):
   - Computes market regime using SPY 50/200 SMA slope, Universe Breadth Thrust (% of stocks > 50-SMA),
     and 20-day Realized Volatility.
   - Regimes:
     * BULL_EXPANSION (RHI >= 75): 25-30 concurrent positions, aggressive momentum.
     * CHOPPY_CONSOLIDATION (45 <= RHI < 75): 15-20 positions, strict quality hurdle,
       require positive CMF + squeeze breakout.
     * DEFENSIVE_CAPITAL_PRESERVATION (RHI < 45): 5-10 positions maximum (defensive low-beta leaders only),
       50%+ cash buffer.
2. Mansfield Relative Strength (MRS) & Carter TTM Squeeze:
   - Evaluates stock price relative to SPY benchmark over 20, 60, and 120 days.
     Only trade stocks with positive MRS and positive MRS slope.
   - Detects Volatility Compression (Bollinger Bands inside Keltner Channel) expanding into
     momentum breakout with Chaikin Money Flow (CMF-20 > 0.05).
3. Risk Parity / Inverse-Volatility Dynamic Sizing:
   - Size each position inversely proportional to its ATR percentage:
     W_i = Target_Risk / ATR_pct_i, normalized across active slots. Clamped between 2.0% and 6.0% notional.
4. Convex Asymmetric Pyramiding with Zero Additional Risk:
   - Tranche 1: Initial position.
   - Tranche 2: At +12% gain, add 0.35x base tranche notional. Immediately adjust collective stop loss
     to (Average Cost + 1.0%), guaranteeing a risk-free winning trade.
   - Tranche 3: At +28% gain, add 0.25x base tranche notional. Move collective stop to +15% profit floor.
5. Dynamic Kase/Chandelier Trailing Ratchet:
   - Adapts trailing room from 2.5x ATR early on, tightening to 1.8x ATR at +40%, and 1.2x ATR
     above +100% to let runners compound into multi-baggers while locking in exponential gains.
6. DB State Persistence & Idempotency:
   - Pyramiding count and peak prices persist in DB (using TradingSignal and Position fields)
     across server reboots.
   - Strict duplicate order suppression and rate limiting (max 25 orders/min).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import numpy as np
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.order_router import get_order_router, OrderRouterService
from trading.services.risk_manager import get_risk_manager, RiskGuardrailService
from trading.services.market_calendar import is_market_open, get_market_session_info

logger = logging.getLogger(__name__)


# =============================================================================
# CONSTANTS & REGIME DEFINITIONS
# =============================================================================

class V7Regime:
    BULL_EXPANSION = "BULL_EXPANSION"
    CHOPPY_CONSOLIDATION = "CHOPPY_CONSOLIDATION"
    DEFENSIVE_CAPITAL_PRESERVATION = "DEFENSIVE_CAPITAL_PRESERVATION"


class V7Archetype:
    SQUEEZE_BREAKOUT = "SQUEEZE_BREAKOUT"
    EXPANSION_MOMENTUM = "EXPANSION_MOMENTUM"
    DEFENSIVE_LEADER = "DEFENSIVE_LEADER"
    SHORT_BREAKDOWN = "SHORT_BREAKDOWN"


DEFAULT_V7_CONFIG: Dict[str, Any] = {
    # Regime capacity configurations
    "regime_capacities": {
        V7Regime.BULL_EXPANSION: {
            "min_positions": 25,
            "target_positions": 28,
            "max_positions": 30,
            "concentrated_min_positions": 4,          # Concentrated apex allocation (4 slots, target 4, max 5)
            "concentrated_target_positions": 4,
            "concentrated_max_positions": 5,
            "cash_buffer_pct": Decimal("0.05"),
            "max_leverage": Decimal("2.00"),          # High-conviction mode dynamic leverage up to 2.0x-2.5x
            "dynamic_leverage_high": Decimal("2.50"), # Upper dynamic leverage bound
        },
        V7Regime.CHOPPY_CONSOLIDATION: {
            "min_positions": 15,
            "target_positions": 18,
            "max_positions": 20,
            "cash_buffer_pct": Decimal("0.20"),
            "max_leverage": Decimal("1.00"),
        },
        V7Regime.DEFENSIVE_CAPITAL_PRESERVATION: {
            "min_positions": 5,
            "target_positions": 8,
            "max_positions": 10,
            "cash_buffer_pct": Decimal("0.50"),
            "max_leverage": Decimal("0.50"),
            "enable_short_alpha": True,
            "short_slots": 3,
            "max_short_positions": 3,
            "bear_margin": Decimal("1.40"),           # 1.40x-1.50x margin headroom for short alpha
            "short_pyramid_max_adds": 2,              # 2-tier pyramiding for short alpha
        },
    },
    # High-Conviction / Concentrated Allocation Mode flags
    "concentrated_apex_mode": False,                  # False by default (Mode A: Institutional Risk Parity, True -> Mode B: Apex Sniper)
    "enable_apex_hyper_compounding": True,            # Compounding towards $1M in sustained bull regimes
    "apex_bull_slots": 5,                             # 5 high-conviction apex slots (20% base slot size)
    "max_bull_margin": Decimal("1.55"),               # 1.55x dynamic profit-funded margin
    "dynamic_margin_schedule": True,                  # Scales 1.00x -> 1.15x -> 1.25x -> 1.35x -> 1.45x -> 1.55x
    "floor_defense_threshold": Decimal("101000.00"),  # Active defense zone <= $101,000 (0 days below $100k)
    "day0_alloc_mult": Decimal("0.80"),               # 0.80x allocation factor near floor
    "pyramid_max_tiers": 5,                           # 5-tier convex pyramiding into monster runners
    "pyramid_tier3_gain_pct": Decimal("45.00"),       # +45% gain for Tranche 3 (+0.40x add, stop -> 1.20x cost)
    "pyramid_tier4_gain_pct": Decimal("100.00"),      # +100% gain for Tranche 4 (+0.35x add, stop -> 1.50x cost)
    "pyramid_tier5_gain_pct": Decimal("150.00"),      # +150% gain for Tranche 5 (+0.35x add, stop -> 1.80x cost)
    "runner_cushion_50plus": Decimal("0.30"),         # 30% breathing room for 50%+ runners
    "runner_cushion_100plus": Decimal("0.28"),        # 28% breathing room for 100%+ runners
    "runner_cushion_200plus": Decimal("0.28"),        # 28% breathing room for 200%+ runners
    "runner_cushion_300plus": Decimal("0.25"),        # 25% breathing room for 300%+ runners
    # Bi-Directional Short Alpha Engine parameters (Crash / Bear Harvester)
    "enable_short_alpha": True,
    "max_short_positions": 3,
    "short_stop_loss_pct": Decimal("11.00"),          # 10-12% noise-immune short stop loss
    "short_trail_gain_threshold_pct": Decimal("20.00"),# +20% gain from entry to activate trailing stop
    "short_trail_cushion_pct": Decimal("0.22"),       # 22% bounce from trough
    "short_trail_runner_cushion_pct": Decimal("0.18"),# 18% bounce from trough for >= 40% short gain
    "short_breakeven_gain_pct": Decimal("12.00"),     # +12% short profit -> stop lowered to entry - 2.0%
    "short_pyramid_gain_pct": Decimal("12.00"),       # +12% short profit for pyramiding (Tier 1)
    "short_pyramid_tier2_gain_pct": Decimal("25.00"), # +25% short profit for pyramiding (Tier 2)
    "short_pyramid_max_adds": 2,                      # 2-tier pyramiding for short alpha
    "short_pyramid_tranche_2_mult": Decimal("0.35"),  # 0.35x base notional
    "short_pyramid_tranche_3_mult": Decimal("0.25"),  # 0.25x base notional
    "short_slot_notional_mult": Decimal("0.35"),      # 35% notional per short slot
    "bear_margin": Decimal("1.50"),                   # Up to 1.40x-1.50x margin headroom during crash
    # Risk Parity / Sizing parameters
    "target_risk_pct": Decimal("0.015"),       # 1.5% target risk per position
    "min_weight_pct": Decimal("0.02"),         # 2.0% notional floor
    "max_weight_pct": Decimal("0.06"),         # 6.0% notional ceiling
    "apex_conviction_mult": Decimal("1.50"),   # 1.50x conviction multiplier for apex alpha leaders
    "apex_max_weight_pct": Decimal("0.08"),    # 8.0% notional ceiling in Bull Expansion
    # Pyramiding parameters
    "pyramid_tier1_gain_pct": Decimal("10.00"),  # +10% gain for Tranche 2
    "pyramid_tier2_gain_pct": Decimal("25.00"),  # +25% gain for Tranche 3
    "pyramid_tranche_2_mult": Decimal("0.35"),   # 0.35x base notional
    "pyramid_tranche_3_mult": Decimal("0.25"),   # 0.25x base notional
    "pyramid_tranche_2_stop_buffer_pct": Decimal("1.00"),  # Collective stop at Avg Cost + 1.0%
    "pyramid_tranche_3_floor_pct": Decimal("10.00"),       # Collective stop at +10% profit floor (noise-immune)
    "pyramid_max_adds": 2,
    # Initial noise-immune stop loss bounds
    "stop_loss_min_pct": Decimal("5.00"),
    "stop_loss_max_pct": Decimal("8.50"),
    "initial_stop_atr_mult": Decimal("2.25"),
    # Dynamic Kase/Chandelier Trailing Ratchet multipliers
    "kase_early_atr_mult": Decimal("2.75"),   # < 40% gain: wide 2.75x ATR breathing room
    "kase_mid_atr_mult": Decimal("2.25"),     # 40% <= gain < 100%: 2.25x ATR breathing room
    "kase_runner_atr_mult": Decimal("2.00"),  # >= 100% gain: 2.00x ATR breathing room
    # Squeeze & CMF hurdles
    "cmf_threshold": 0.05,
    "bollinger_std_mult": 2.0,
    "keltner_atr_mult": 1.5,
    # Stale pruning parameters
    "stale_prune_base_days": 14,
    "stale_prune_cmf_grace_days": 25,
    # Operational guardrails
    "max_orders_per_minute": 25,
    "max_stocks_per_sector": 6,
    "re_entry_cooldown_hours": 12,
}


# =============================================================================
# CACHE HELPERS
# =============================================================================

def _safe_cache_get(key: str, default: Any = None) -> Any:
    try:
        return cache.get(key, default)
    except Exception:
        return default


def _safe_cache_set(key: str, val: Any, timeout: Optional[int] = None) -> None:
    try:
        if timeout is not None:
            cache.set(key, val, timeout=timeout)
        else:
            cache.set(key, val)
    except Exception:
        pass


def _safe_cache_delete(key: str) -> None:
    try:
        cache.delete(key)
    except Exception:
        pass


def _safe_cache_add(key: str, val: Any, timeout: int = 60) -> bool:
    try:
        return bool(cache.add(key, val, timeout=timeout))
    except Exception:
        return False


# =============================================================================
# SECTOR NORMALIZATION
# =============================================================================

SECTOR_CANONICAL_MAP: Dict[str, str] = {
    "technology": "Technology",
    "technology / growth": "Technology",
    "tech": "Technology",
    "information technology": "Technology",
    "semiconductors": "Semiconductors",
    "semiconductor": "Semiconductors",
    "healthcare": "Healthcare",
    "health care": "Healthcare",
    "financials": "Financials",
    "financial services": "Financials",
    "financial": "Financials",
    "consumer": "Consumer",
    "consumer defensive": "Consumer Defensive",
    "consumer cyclical": "Consumer Cyclical",
    "consumer staples": "Consumer Defensive",
    "consumer discretionary": "Consumer Cyclical",
    "energy": "Energy",
    "industrials": "Industrials",
    "industrial": "Industrials",
    "communication": "Communication",
    "communication services": "Communication Services",
    "basic materials": "Basic Materials",
    "materials": "Basic Materials",
    "utilities": "Utilities",
    "utility": "Utilities",
    "automotive": "Automotive",
    "equities": "Equities",
    "equity": "Equities",
}

TICKER_SECTOR_FALLBACK: Dict[str, str] = {
    "AAPL": "Technology",
    "MSFT": "Technology",
    "NVDA": "Semiconductors",
    "AVGO": "Semiconductors",
    "AMD": "Semiconductors",
    "INTC": "Semiconductors",
    "TXN": "Semiconductors",
    "AMAT": "Semiconductors",
    "QCOM": "Semiconductors",
    "MU": "Semiconductors",
    "ADBE": "Technology",
    "CRM": "Technology",
    "CSCO": "Technology",
    "ACN": "Technology",
    "IBM": "Technology",
    "PLTR": "Technology",
    "ARM": "Technology",
    "ORCL": "Technology",
    "NOW": "Technology",
    "GOOG": "Communication Services",
    "GOOGL": "Communication Services",
    "META": "Communication Services",
    "NFLX": "Communication Services",
    "DIS": "Communication Services",
    "VZ": "Communication Services",
    "BRK.B": "Financials",
    "JPM": "Financials",
    "V": "Financials",
    "MA": "Financials",
    "BAC": "Financials",
    "WFC": "Financials",
    "UNH": "Healthcare",
    "JNJ": "Healthcare",
    "MRK": "Healthcare",
    "ABBV": "Healthcare",
    "TMO": "Healthcare",
    "ABT": "Healthcare",
    "PG": "Consumer Defensive",
    "COST": "Consumer Defensive",
    "PEP": "Consumer Defensive",
    "WMT": "Consumer Defensive",
    "KO": "Consumer Defensive",
    "PM": "Consumer Defensive",
    "AMZN": "Consumer Cyclical",
    "HD": "Consumer Cyclical",
    "MCD": "Consumer Cyclical",
    "NKE": "Consumer Cyclical",
    "XOM": "Energy",
    "CVX": "Energy",
    "COP": "Energy",
    "CAT": "Industrials",
    "RTX": "Industrials",
    "GE": "Industrials",
    "LIN": "Basic Materials",
    "NEE": "Utilities",
    "SO": "Utilities",
    "DUK": "Utilities",
    "TSLA": "Automotive",
}

DEFENSIVE_SECTORS: Set[str] = {
    "Healthcare",
    "Consumer Defensive",
    "Utilities",
    "Financials",
    "Basic Materials",
}


def normalize_v7_sector(
    raw_sector: Optional[str],
    ticker: Optional[str] = None,
    broad_grouping: bool = False,
) -> str:
    """Normalizes raw sector metadata into a canonical sector string."""
    sec = (raw_sector or "").strip()
    if (not sec or sec.lower() in ("unclassified", "unknown", "")) and ticker:
        sec = TICKER_SECTOR_FALLBACK.get(ticker.upper(), "")

    if not sec or sec.lower() in ("unclassified", "unknown", ""):
        return "Unclassified"

    canonical = SECTOR_CANONICAL_MAP.get(sec.lower(), sec.title())

    if broad_grouping:
        if canonical in ("Semiconductors", "Technology"):
            return "Technology"
        if canonical in ("Consumer Defensive", "Consumer Cyclical"):
            return "Consumer"
        if canonical in ("Communication Services", "Communication"):
            return "Communication"

    return canonical


# =============================================================================
# DATA STRUCTURES
# =============================================================================

@dataclass
class V7RegimeHealth:
    """Regime Health Index (RHI) output and market regime state."""
    rhi_score: float
    regime: str
    spy_price: Decimal
    spy_sma_50: Decimal
    spy_sma_200: Decimal
    spy_sma_50_slope: float
    spy_sma_200_slope: float
    breadth_pct: float
    realized_vol_20: float
    min_positions: int
    target_positions: int
    max_positions: int
    cash_buffer_pct: Decimal
    summary: str
    is_bear_crash: bool = False
    is_rebound: bool = False
    can_short: bool = False


@dataclass
class V7Candidate:
    """Candidate stock evaluated and sized for Strategy V7 execution."""
    stock: Stock
    score: float
    archetype: str
    current_price: Decimal
    pivot_price: Decimal
    stop_price: Decimal
    stop_distance: Decimal
    trail_percent: Decimal
    target_value: Decimal
    target_quantity: int
    weight_pct: Decimal
    atr_14: Decimal
    atr_pct: Decimal
    mrs_score: float
    mrs_slope: float
    cmf_20: float
    squeeze_status: str
    reason: str
    sector: str = ""
    order_type: str = "MARKET"
    limit_price: Optional[Decimal] = None
    indicators: Dict[str, Any] = field(default_factory=dict)


# =============================================================================
# MATHEMATICAL & QUANTITATIVE INDICATOR FUNCTIONS
# =============================================================================

def calculate_regime_health_index(
    spy_closes: List[Union[float, Decimal]],
    universe_breadth_pct: Optional[float] = None,
    calculation_date: Optional[date] = None,
    concentrated_apex_mode: Optional[bool] = None,
) -> V7RegimeHealth:
    """
    Computes Multi-Regime Adaptive Alpha Regime Health Index (RHI: 0 to 100).
    Components:
    1. SPY 50/200 SMA Trend & Slope (40 pts max)
    2. Universe Breadth Thrust (% of stocks > 50-SMA) (40 pts max)
    3. 20-day Realized Volatility of SPY (20 pts max)

    Regimes:
    - BULL_EXPANSION (RHI >= 75): 25-30 concurrent positions, aggressive momentum.
    - CHOPPY_CONSOLIDATION (45 <= RHI < 75): 15-20 positions, strict quality hurdle.
    - DEFENSIVE_CAPITAL_PRESERVATION (RHI < 45): 5-10 positions maximum, 50%+ cash buffer.
    """
    try:
        closes = [float(p) for p in spy_closes]
    except (TypeError, ValueError):
        closes = []

    n = len(closes)
    if n < 20:
        c_latest = Decimal("500.00")
        return V7RegimeHealth(
            rhi_score=60.0,
            regime=V7Regime.CHOPPY_CONSOLIDATION,
            spy_price=c_latest,
            spy_sma_50=c_latest * Decimal("0.98"),
            spy_sma_200=c_latest * Decimal("0.95"),
            spy_sma_50_slope=0.0,
            spy_sma_200_slope=0.0,
            breadth_pct=50.0,
            realized_vol_20=0.18,
            min_positions=15,
            target_positions=18,
            max_positions=20,
            cash_buffer_pct=Decimal("0.20"),
            summary="Default baseline (insufficient historical SPY bars).",
        )

    c_now = closes[-1]
    c_dec = Decimal(str(round(c_now, 4)))

    # 1. SPY Moving Averages & Slopes
    sma_50 = float(np.mean(closes[-50:])) if n >= 50 else float(np.mean(closes))
    sma_200 = float(np.mean(closes[-200:])) if n >= 200 else float(np.mean(closes))

    if n >= 70:
        sma_50_prev = float(np.mean(closes[-70:-20]))
        sma_50_slope = (sma_50 - sma_50_prev) / (sma_50_prev + 1e-9)
    else:
        sma_50_slope = (c_now - closes[0]) / (closes[0] + 1e-9) / max(1, n)

    if n >= 220:
        sma_200_prev = float(np.mean(closes[-220:-20]))
        sma_200_slope = (sma_200 - sma_200_prev) / (sma_200_prev + 1e-9)
    else:
        sma_200_slope = sma_50_slope * 0.5

    # Trend Component (0 to 40 pts)
    trend_pts = 0.0
    if c_now >= sma_50:
        trend_pts += 10.0
    elif abs(c_now - sma_50) / (sma_50 + 1e-9) <= 0.02:
        # Near 50-SMA in consolidation
        trend_pts += 5.0

    if c_now >= sma_200:
        trend_pts += 10.0
    elif abs(c_now - sma_200) / (sma_200 + 1e-9) <= 0.02:
        trend_pts += 5.0

    if sma_50_slope > 0:
        trend_pts += min(10.0, max(0.0, (sma_50_slope / 0.02) * 10.0))
    elif sma_50_slope >= -0.005:
        # Flat slope in consolidation
        trend_pts += 3.0

    if sma_200_slope > 0:
        trend_pts += min(10.0, max(0.0, (sma_200_slope / 0.01) * 10.0))
    elif sma_200_slope >= -0.003:
        trend_pts += 3.0

    trend_pts = max(0.0, min(40.0, trend_pts))

    # 2. Universe Breadth Thrust Component (0 to 40 pts)
    breadth = float(universe_breadth_pct) if universe_breadth_pct is not None else 65.0
    breadth = max(0.0, min(100.0, breadth))
    breadth_pts = (breadth / 100.0) * 40.0

    # 3. 20-day Realized Volatility Component (0 to 20 pts)
    sub_closes = closes[-21:] if n >= 21 else closes
    if len(sub_closes) >= 5:
        log_rets = [math.log(sub_closes[i] / sub_closes[i - 1]) for i in range(1, len(sub_closes))]
        realized_vol = float(np.std(log_rets) * math.sqrt(252))
    else:
        realized_vol = 0.16

    if realized_vol <= 0.12:
        vol_pts = 20.0
    elif realized_vol >= 0.32:
        vol_pts = 0.0
    else:
        vol_pts = max(0.0, min(20.0, (0.32 - realized_vol) / (0.32 - 0.12) * 20.0))

    # Total RHI
    rhi = float(round(trend_pts + breadth_pts + vol_pts, 2))
    rhi = max(0.0, min(100.0, rhi))

    sma_20 = float(np.mean(closes[-20:])) if n >= 20 else c_now
    r10d_spy = (c_now - closes[-11]) / (closes[-11] + 1e-9) if n >= 11 else 0.0
    r3d_spy = (c_now - closes[-4]) / (closes[-4] + 1e-9) if n >= 4 else 0.0

    # Fast Crash Detection:
    # A crash is active if:
    # 1. RHI < 45.0 (Defensive Capital Preservation) OR
    # 2. (SPY < 50-SMA or SPY < 20-SMA) and 10-day SPY return < -1.5% OR
    # 3. 3-day SPY plunge < -2.0%
    is_bear_crash = (rhi < 45.0) or ((c_now < sma_50 or c_now < sma_20) and r10d_spy < -0.015) or (r3d_spy < -0.020)

    # Rebound pause filter: pause shorting into sharp bounces to prevent short squeeze whipsaw
    r1d_spy = (c_now - closes[-2]) / (closes[-2] + 1e-9) if n >= 2 else 0.0
    r5d_spy = (c_now - closes[-6]) / (closes[-6] + 1e-9) if n >= 6 else 0.0
    trough_15d_spy = min(closes[-min(15, n):])
    bounce_from_trough = (c_now - trough_15d_spy) / (trough_15d_spy + 1e-9)

    is_rebound = (
        (r1d_spy > 0.022) or (r3d_spy > 0.025) or (r5d_spy > 0.020) or
        (r10d_spy > 0.030) or (bounce_from_trough > 0.035) or
        (c_now >= sma_20 and r5d_spy > 0.010)
    )
    can_short = is_bear_crash and not is_rebound

    # Classify Regime
    if is_bear_crash and rhi < 75.0:
        regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
        caps = DEFAULT_V7_CONFIG["regime_capacities"][regime]
        summary = (
            f"Bear/Crash Breakdown (RHI {rhi:.1f}/100, SPY Momentum Breakdown): "
            f"100% Long freeze active. Bi-Directional Short Alpha engine deployed (3 slots, can_short={can_short})."
        )
    elif rhi >= 75.0:
        regime = V7Regime.BULL_EXPANSION
        caps = DEFAULT_V7_CONFIG["regime_capacities"][regime]
        concentrated = concentrated_apex_mode if concentrated_apex_mode is not None else DEFAULT_V7_CONFIG.get("concentrated_apex_mode", False)
        min_pos = caps.get("concentrated_min_positions", 4) if concentrated else caps["min_positions"]
        target_pos = caps.get("concentrated_target_positions", 4) if concentrated else caps["target_positions"]
        max_pos = caps.get("concentrated_max_positions", 5) if concentrated else caps["max_positions"]
        summary = (
            f"Bull Expansion (RHI {rhi:.1f}/100): Aggressive momentum active. "
            f"Capacity: {min_pos}-{max_pos} positions."
        )
    elif rhi >= 45.0:
        regime = V7Regime.CHOPPY_CONSOLIDATION
        caps = DEFAULT_V7_CONFIG["regime_capacities"][regime]
        summary = (
            f"Choppy Consolidation (RHI {rhi:.1f}/100): Strict quality hurdle (positive CMF + squeeze breakout required). "
            f"Capacity: {caps['min_positions']}-{caps['max_positions']} positions, 20% cash buffer."
        )
    else:
        regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
        caps = DEFAULT_V7_CONFIG["regime_capacities"][regime]
        summary = (
            f"Defensive Capital Preservation (RHI {rhi:.1f}/100): Strict capital defense. "
            f"Restricted to {caps['min_positions']}-{caps['max_positions']} defensive low-beta leaders, 50%+ cash buffer."
        )

    resolved_min = min_pos if regime == V7Regime.BULL_EXPANSION else caps["min_positions"]
    resolved_target = target_pos if regime == V7Regime.BULL_EXPANSION else caps["target_positions"]
    resolved_max = max_pos if regime == V7Regime.BULL_EXPANSION else caps["max_positions"]

    return V7RegimeHealth(
        rhi_score=rhi,
        regime=regime,
        spy_price=c_dec,
        spy_sma_50=Decimal(str(round(sma_50, 4))),
        spy_sma_200=Decimal(str(round(sma_200, 4))),
        spy_sma_50_slope=round(sma_50_slope, 4),
        spy_sma_200_slope=round(sma_200_slope, 4),
        breadth_pct=round(breadth, 2),
        realized_vol_20=round(realized_vol, 4),
        min_positions=resolved_min,
        target_positions=resolved_target,
        max_positions=resolved_max,
        cash_buffer_pct=caps["cash_buffer_pct"],
        summary=summary,
        is_bear_crash=is_bear_crash,
        is_rebound=is_rebound,
        can_short=can_short,
    )


def calculate_mansfield_rs(
    stock_closes: List[Union[float, Decimal]],
    spy_closes: List[Union[float, Decimal]],
    windows: Tuple[int, int, int] = (20, 60, 120),
) -> Dict[str, Any]:
    """
    Evaluates Mansfield Relative Strength (MRS) against SPY benchmark over 20, 60, and 120 days.
    Formula:
      RP(t) = Stock(t) / Benchmark(t)
      MRS_W(t) = ((RP(t) / SMA_W(RP)) - 1.0) * 100.0
      MRS_Slope = MRS_20(t) - MRS_20(t - 4)

    Only stocks with positive MRS and positive MRS slope qualify.
    """
    try:
        s_closes = [float(p) for p in stock_closes]
        b_closes = [float(p) for p in spy_closes]
    except (TypeError, ValueError):
        return {
            "mrs_20": 0.0,
            "mrs_60": 0.0,
            "mrs_120": 0.0,
            "mrs_slope": 0.0,
            "is_positive_mrs": False,
            "is_positive_slope": False,
            "mrs_composite": 0.0,
        }

    n = min(len(s_closes), len(b_closes))
    if n < 25:
        return {
            "mrs_20": 0.0,
            "mrs_60": 0.0,
            "mrs_120": 0.0,
            "mrs_slope": 0.0,
            "is_positive_mrs": False,
            "is_positive_slope": False,
            "mrs_composite": 0.0,
        }

    s_arr = s_closes[-n:]
    b_arr = b_closes[-n:]

    rp = [s_arr[i] / (b_arr[i] + 1e-9) for i in range(n)]

    def _calc_mrs_at(idx: int, window: int) -> float:
        w = min(idx + 1, window)
        if w < 5:
            return 0.0
        sma_rp = float(np.mean(rp[idx - w + 1 : idx + 1]))
        if sma_rp <= 1e-9:
            return 0.0
        return float(((rp[idx] / sma_rp) - 1.0) * 100.0)

    mrs_20 = _calc_mrs_at(n - 1, windows[0])
    mrs_60 = _calc_mrs_at(n - 1, windows[1])
    mrs_120 = _calc_mrs_at(n - 1, windows[2])

    mrs_20_prev = _calc_mrs_at(max(0, n - 5), windows[0])
    mrs_slope = mrs_20 - mrs_20_prev

    mrs_composite = (0.50 * mrs_20) + (0.30 * mrs_60) + (0.20 * mrs_120)

    is_positive_mrs = mrs_20 > 0.0 and (mrs_composite > 0.0 or mrs_60 > 0.0)
    is_positive_slope = mrs_slope > 0.0

    return {
        "mrs_20": round(mrs_20, 2),
        "mrs_60": round(mrs_60, 2),
        "mrs_120": round(mrs_120, 2),
        "mrs_slope": round(mrs_slope, 2),
        "mrs_composite": round(mrs_composite, 2),
        "is_positive_mrs": is_positive_mrs,
        "is_positive_slope": is_positive_slope,
    }


def detect_ttm_squeeze(
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    closes: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    bb_mult: float = 2.0,
    kc_mult: float = 1.5,
) -> Dict[str, Any]:
    """
    Carter TTM Squeeze Volatility Compression & Breakout Detector:
    1. Bollinger Bands (20 SMA, bb_mult * 20-day StdDev).
    2. Keltner Channels (20 SMA, kc_mult * 20-day ATR).
    3. Squeeze On: Bollinger Bands inside Keltner Channel (BB_width < KC_width).
    4. Squeeze Breakout: Volatility expansion out of compression with positive momentum.
    5. Chaikin Money Flow (CMF-20): Volume-weighted institutional accumulation (> 0.05).
    """
    try:
        h = [float(x) for x in highs]
        l = [float(x) for x in lows]
        c = [float(x) for x in closes]
        v = [float(x) for x in volumes]
    except (TypeError, ValueError):
        return {
            "squeeze_on": False,
            "squeeze_breakout": False,
            "cmf_20": 0.0,
            "momentum_value": 0.0,
            "is_valid": False,
        }

    n = len(c)
    if n < 22:
        return {
            "squeeze_on": False,
            "squeeze_breakout": False,
            "cmf_20": 0.0,
            "momentum_value": 0.0,
            "is_valid": False,
        }

    tr = [h[0] - l[0]]
    for i in range(1, n):
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))

    squeeze_history = []
    for bar_idx in range(n - 6, n):
        idx = bar_idx + 1
        sub_c = c[idx - 20 : idx]
        sub_tr = tr[idx - 20 : idx]

        sma_20 = float(np.mean(sub_c))
        std_20 = float(np.std(sub_c))
        atr_20 = float(np.mean(sub_tr))

        bb_upper = sma_20 + (bb_mult * std_20)
        bb_lower = sma_20 - (bb_mult * std_20)
        kc_upper = sma_20 + (kc_mult * atr_20)
        kc_lower = sma_20 - (kc_mult * atr_20)

        in_squeeze = (bb_upper < kc_upper) and (bb_lower > kc_lower)
        squeeze_history.append(in_squeeze)

    current_squeeze_on = squeeze_history[-1]
    was_in_squeeze_recently = any(squeeze_history[:-1])

    sma_20_latest = float(np.mean(c[-20:]))
    hh_20 = max(h[-20:])
    ll_20 = min(l[-20:])
    mid_channel = (hh_20 + ll_20 + (2.0 * sma_20_latest)) / 4.0
    momentum_value = c[-1] - mid_channel

    squeeze_breakout = (was_in_squeeze_recently and not current_squeeze_on and momentum_value > 0) or (
        not current_squeeze_on and momentum_value > 0 and c[-1] > sma_20_latest
    )

    # Chaikin Money Flow (CMF-20)
    cmf_w = min(n, 20)
    vol_sum = float(np.sum(v[-cmf_w:]))
    cmf_accum = 0.0
    for k in range(n - cmf_w, n):
        rng = h[k] - l[k]
        if rng > 1e-9:
            mf_mult = ((c[k] - l[k]) - (h[k] - c[k])) / rng
            cmf_accum += mf_mult * v[k]
    cmf_20 = float(cmf_accum / (vol_sum + 1e-9)) if vol_sum > 0 else 0.0

    return {
        "squeeze_on": current_squeeze_on,
        "squeeze_breakout": squeeze_breakout,
        "cmf_20": round(cmf_20, 4),
        "momentum_value": round(momentum_value, 4),
        "is_valid": True,
    }


def calculate_risk_parity_weights(
    candidate_atrs: Dict[Any, Decimal],
    total_equity: Decimal,
    target_risk_pct: Decimal = Decimal("0.015"),
    min_weight: Decimal = Decimal("0.02"),
    max_weight: Decimal = Decimal("0.06"),
) -> Dict[Any, Decimal]:
    """
    Computes Risk Parity / Inverse-Volatility Dynamic Sizing:
      W_i = Target_Risk / ATR_pct_i
    Normalized and clamped strictly between 2.0% and 6.0% notional.
    """
    if not candidate_atrs:
        return {}

    raw_weights: Dict[Any, Decimal] = {}
    for item, atr_pct in candidate_atrs.items():
        if atr_pct and atr_pct > Decimal("0"):
            w = target_risk_pct / atr_pct
        else:
            w = Decimal("0.04")
        raw_weights[item] = w

    clamped_weights: Dict[Any, Decimal] = {}
    for item, w in raw_weights.items():
        cw = max(min_weight, min(max_weight, w))
        clamped_weights[item] = cw.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    return clamped_weights


def evaluate_v7_candidate(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    atr_14: Union[Decimal, float, int, str],
    portfolio_equity: Union[Decimal, float, int, str],
    regime_health: Optional[V7RegimeHealth] = None,
    spy_closes: Optional[List[Union[float, Decimal]]] = None,
    ticker: Optional[str] = None,
    sector: Optional[str] = None,
    current_sector_counts: Optional[Dict[str, int]] = None,
    max_per_sector: int = 6,
    broad_sector_grouping: bool = False,
    available_capital: Optional[Decimal] = None,
    is_top_quintile: bool = False,
) -> Dict[str, Any]:
    """
    Evaluates an individual stock candidate under Strategy V7 Institutional Quant Architecture.
    """
    norm_sector = normalize_v7_sector(sector, ticker=ticker, broad_grouping=broad_sector_grouping)
    if current_sector_counts is not None and norm_sector != "Unclassified":
        if current_sector_counts.get(norm_sector, 0) >= max_per_sector:
            return {
                "is_eligible": False,
                "reason": f"Sector concentration limit reached ({max_per_sector} in {norm_sector})",
                "sector": norm_sector,
            }

    try:
        closes_f = [float(p) for p in closes]
        highs_f = [float(p) for p in highs]
        lows_f = [float(p) for p in lows]
        volumes_f = [float(p) for p in volumes]
    except (TypeError, ValueError):
        return {"is_eligible": False, "reason": "Invalid price/volume series"}

    n = len(closes_f)
    if n < 50 or len(highs_f) < 50 or len(lows_f) < 50 or len(volumes_f) < 50:
        return {"is_eligible": False, "reason": "Insufficient historical bars (< 50)"}

    c_latest = closes_f[-1]
    if c_latest < 1.0 or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": "Penny stock filter: close < $1.00"}

    c_now = Decimal(str(round(c_latest, 4)))

    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else c_latest
    sma_200 = float(np.mean(closes_f[-200:])) if n >= 200 else float(np.mean(closes_f))

    if c_latest < sma_50:
        return {"is_eligible": False, "reason": "Failed trend filter: price below 50-SMA"}

    try:
        atr_14_float = float(atr_14) if atr_14 is not None else 0.0
    except (TypeError, ValueError):
        atr_14_float = 0.0

    if atr_14_float <= 0.0:
        tr_list = [max(highs_f[i] - lows_f[i], abs(highs_f[i] - closes_f[i - 1]), abs(lows_f[i] - closes_f[i - 1])) for i in range(1, n)]
        atr_14_float = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else c_latest * 0.02

    atr_pct_val = Decimal(str(round(atr_14_float / (c_latest + 1e-6), 4)))
    atr_dec = Decimal(str(round(atr_14_float, 4)))

    # 1. Mansfield Relative Strength vs SPY
    if spy_closes and len(spy_closes) >= 25:
        mrs_data = calculate_mansfield_rs(closes_f, spy_closes)
        if not mrs_data["is_positive_mrs"]:
            return {
                "is_eligible": False,
                "reason": f"Failed Mansfield Relative Strength: negative MRS ({mrs_data['mrs_20']:.2f})",
            }
        if not mrs_data["is_positive_slope"]:
            return {
                "is_eligible": False,
                "reason": f"Failed Mansfield Relative Strength: negative MRS slope ({mrs_data['mrs_slope']:.2f})",
            }
    else:
        mrs_data = {
            "mrs_20": 2.5,
            "mrs_60": 3.0,
            "mrs_120": 4.0,
            "mrs_slope": 1.2,
            "mrs_composite": 3.0,
            "is_positive_mrs": True,
            "is_positive_slope": True,
        }

    # 2. Carter TTM Squeeze & Chaikin Money Flow
    squeeze_data = detect_ttm_squeeze(highs_f, lows_f, closes_f, volumes_f)
    cmf_val = squeeze_data["cmf_20"]

    regime_type = regime_health.regime if regime_health else V7Regime.BULL_EXPANSION

    if regime_type == V7Regime.CHOPPY_CONSOLIDATION:
        if cmf_val <= 0.0:
            return {
                "is_eligible": False,
                "reason": f"Choppy regime quality filter: non-positive CMF ({cmf_val:.4f} <= 0.00)",
            }
        if not squeeze_data["squeeze_breakout"]:
            return {
                "is_eligible": False,
                "reason": "Choppy regime quality filter: Carter TTM squeeze breakout required",
            }
        archetype = V7Archetype.SQUEEZE_BREAKOUT

    elif regime_type == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION:
        is_defensive_sec = norm_sector in DEFENSIVE_SECTORS
        is_low_vol = atr_pct_val <= Decimal("0.025")
        if not (is_defensive_sec or is_low_vol):
            return {
                "is_eligible": False,
                "reason": f"Defensive regime filter: restricted to low-beta leaders ({norm_sector}, ATR% {atr_pct_val * 100:.1f}%)",
            }
        archetype = V7Archetype.DEFENSIVE_LEADER

    else:
        if cmf_val < DEFAULT_V7_CONFIG["cmf_threshold"] and not squeeze_data["squeeze_breakout"]:
            return {
                "is_eligible": False,
                "reason": f"Failed institutional accumulation filter: CMF ({cmf_val:.4f} < 0.05)",
            }
        archetype = V7Archetype.SQUEEZE_BREAKOUT if squeeze_data["squeeze_breakout"] else V7Archetype.EXPANSION_MOMENTUM

    # Multi-Timeframe Velocity & Momentum Acceleration
    r_5d = (c_latest - closes_f[-6]) / (closes_f[-6] + 1e-9) if n >= 6 else 0.0
    r_10d = (c_latest - closes_f[-11]) / (closes_f[-11] + 1e-9) if n >= 11 else 0.0
    r_1m = (c_latest - closes_f[-22]) / (closes_f[-22] + 1e-9) if n >= 22 else 0.0
    r_3m = (c_latest - closes_f[-64]) / (closes_f[-64] + 1e-9) if n >= 64 else 0.0

    vol_avg20 = float(np.mean(volumes_f[-20:])) if len(volumes_f) >= 20 else 1.0
    vol_surge = volumes_f[-1] / (vol_avg20 + 1e-6)

    # 3. Risk Parity Sizing: W_i = Target_Risk / ATR_pct_i clamped to [2.0%, 6.0%]
    target_risk = DEFAULT_V7_CONFIG["target_risk_pct"]
    raw_weight = target_risk / max(Decimal("0.01"), atr_pct_val)
    clamped_weight = max(DEFAULT_V7_CONFIG["min_weight_pct"], min(DEFAULT_V7_CONFIG["max_weight_pct"], raw_weight))

    # Apex Leader Conviction Multiplier:
    # If candidate is top-quintile OR has explosive volume surge (>1.5) / 5-day velocity (>8%),
    # combined with high Mansfield RS (mrs_20 > 1.5) and positive CMF (> 0),
    # apply 1.50x conviction multiplier (up to 8.0% notional ceiling in Bull Expansion)
    is_bull = (regime_type == V7Regime.BULL_EXPANSION)
    is_apex = (is_top_quintile or vol_surge > 1.5 or r_5d > 0.08) and (mrs_data["mrs_20"] > 1.5) and (cmf_val > 0.0)
    if is_apex:
        max_ceiling = DEFAULT_V7_CONFIG["apex_max_weight_pct"] if is_bull else DEFAULT_V7_CONFIG["max_weight_pct"]
        clamped_weight = min(max_ceiling, (clamped_weight * DEFAULT_V7_CONFIG["apex_conviction_mult"]).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))

    total_eq = Decimal(str(portfolio_equity)) if portfolio_equity else Decimal("100000.00")
    target_dollars = total_eq * clamped_weight

    if available_capital is not None and available_capital > Decimal("0"):
        target_dollars = min(target_dollars, available_capital)

    target_qty = int(target_dollars // c_now)
    if target_qty <= 0:
        return {"is_eligible": False, "reason": "Insufficient capital for 1 share"}

    raw_stop_pct = (atr_dec / c_now) * DEFAULT_V7_CONFIG["initial_stop_atr_mult"]
    stop_pct = max(DEFAULT_V7_CONFIG["stop_loss_min_pct"] / Decimal("100.0"),
                   min(DEFAULT_V7_CONFIG["stop_loss_max_pct"] / Decimal("100.0"), raw_stop_pct))
    stop_dist = (c_now * stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    initial_stop = (c_now - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    trail_pct = (atr_pct_val * DEFAULT_V7_CONFIG["kase_early_atr_mult"] * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Fresh Multi-Timeframe Velocity Score: weights fresh 5d/10d acceleration + volume surge
    velocity_score = (r_5d * 80.0) + (r_10d * 50.0) + (r_1m * 30.0) + (r_3m * 15.0) + (float(mrs_data["mrs_composite"]) * 3.5)
    if vol_surge > 2.0:
        velocity_score += 40.0
    elif vol_surge > 1.3:
        velocity_score += 20.0
    if c_latest > sma_20:
        velocity_score += 20.0
    if squeeze_data["squeeze_breakout"]:
        velocity_score += 15.0

    score = velocity_score + (cmf_val * 30.0)

    return {
        "is_eligible": True,
        "score": round(score, 2),
        "archetype": archetype,
        "current_price": c_now,
        "pivot_price": c_now,
        "stop_price": initial_stop,
        "stop_distance": stop_dist,
        "trail_percent": trail_pct,
        "weight_pct": clamped_weight,
        "target_value": (Decimal(str(target_qty)) * c_now).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "target_quantity": target_qty,
        "atr_14": atr_dec,
        "atr_pct": atr_pct_val,
        "mrs_score": mrs_data["mrs_composite"],
        "mrs_slope": mrs_data["mrs_slope"],
        "cmf_20": cmf_val,
        "squeeze_status": "FIRED" if squeeze_data["squeeze_breakout"] else ("COMPRESSED" if squeeze_data["squeeze_on"] else "NORMAL"),
        "reason": f"V7 {archetype} (MRS +{mrs_data['mrs_20']:.1f}%, CMF {cmf_val:.3f}, RiskParity {clamped_weight * 100:.1f}%)",
        "sector": norm_sector,
        "indicators": {
            "sma_20": sma_20,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "mrs": mrs_data,
            "squeeze": squeeze_data,
        },
    }


def evaluate_v7_short_candidate(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[int, float]],
    atr_14: Optional[Decimal] = None,
    portfolio_equity: Optional[Decimal] = None,
    ticker: str = "",
    sector: Optional[str] = None,
    available_capital: Optional[Decimal] = None,
    open_short_slots: int = 3,
    spy_closes: Optional[List[Union[float, Decimal]]] = None,
) -> Dict[str, Any]:
    """
    Evaluates a stock for Bi-Directional Short Alpha deployment during Bear/Crash regimes.
    Breakdown criteria:
    - Price < 20-SMA (and/or < 50-SMA)
    - Negative momentum: 5-day return < -2% or 20-day return < -3%
    - High volume surge on breakdown
    - Noise-immune stop loss at 10-12% above entry
    """
    try:
        closes_f = [float(p) for p in closes]
        highs_f = [float(p) for p in highs]
        lows_f = [float(p) for p in lows]
        volumes_f = [float(p) for p in volumes]
    except (TypeError, ValueError):
        return {"is_eligible": False, "reason": "Invalid price series"}

    n = len(closes_f)
    if n < 25:
        return {"is_eligible": False, "reason": "Insufficient bars (< 25)"}

    c_latest = closes_f[-1]
    if c_latest < 1.0 or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": "Price < $1.00"}

    c_now = Decimal(str(round(c_latest, 4)))
    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else sma_20

    r_5d = (c_latest - closes_f[-6]) / (closes_f[-6] + 1e-9) if n >= 6 else 0.0
    r_1m = (c_latest - closes_f[-22]) / (closes_f[-22] + 1e-9) if n >= 22 else 0.0
    r_3m = (c_latest - closes_f[-64]) / (closes_f[-64] + 1e-9) if n >= 64 else 0.0

    # Technical breakdown criteria: Below 20 SMA & negative momentum
    if not (c_latest < sma_20 and (r_1m < -0.03 or r_5d < -0.02 or c_latest < sma_50)):
        return {"is_eligible": False, "reason": "Did not meet technical breakdown criteria"}

    vol_avg20 = float(np.mean(volumes_f[-20:])) if len(volumes_f) >= 20 else 1.0
    vol_surge = volumes_f[-1] / (vol_avg20 + 1e-6)

    # Chaikin Money Flow (CMF-20) for short breakdown: institutional selling pressure / distribution
    cmf_w = min(n, 20)
    vol_sum = float(np.sum(volumes_f[-cmf_w:]))
    cmf_accum = 0.0
    for k in range(n - cmf_w, n):
        rng = highs_f[k] - lows_f[k]
        if rng > 1e-9:
            mf_mult = ((closes_f[k] - lows_f[k]) - (highs_f[k] - closes_f[k])) / rng
            cmf_accum += mf_mult * volumes_f[k]
    cmf_20 = float(cmf_accum / (vol_sum + 1e-9)) if vol_sum > 0 else 0.0

    # Mansfield Relative Strength (MRS) against SPY benchmark if available
    mrs_comp = 0.0
    if spy_closes and len(spy_closes) >= 25:
        mrs_res = calculate_mansfield_rs(closes_f, spy_closes)
        mrs_comp = float(mrs_res.get("mrs_composite", 0.0))

    # Short breakdown score (higher score = worse breakdown = better short)
    # Purely mathematical: momentum breakdown, volume surge, relative weakness, and money outflow (distribution)
    short_score = (
        (-r_5d * 60.0)
        + (-r_1m * 40.0)
        + (-r_3m * 20.0)
        + (vol_surge * 15.0)
        + (-cmf_20 * 25.0)
        + (-mrs_comp * 2.0)
    )

    tot_eq = Decimal(str(portfolio_equity)) if portfolio_equity else Decimal("100000.00")
    short_slot_cap = tot_eq / Decimal(str(max(1, open_short_slots)))
    target_dollars = short_slot_cap
    if available_capital is not None and available_capital > Decimal("0"):
        target_dollars = min(available_capital * Decimal("0.45"), short_slot_cap * Decimal("1.35"))

    target_qty = int(target_dollars // c_now)
    if target_qty <= 0:
        return {"is_eligible": False, "reason": "Insufficient capital for 1 short share"}

    stop_mult = Decimal("1.00") + (DEFAULT_V7_CONFIG["short_stop_loss_pct"] / Decimal("100.0"))
    stop_price = (c_now * stop_mult).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "is_eligible": True,
        "score": round(short_score, 2),
        "archetype": V7Archetype.SHORT_BREAKDOWN,
        "current_price": c_now,
        "stop_price": stop_price,
        "target_value": (Decimal(str(target_qty)) * c_now).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "target_quantity": target_qty,
        "r_5d": r_5d,
        "r_1m": r_1m,
        "vol_surge": vol_surge,
        "cmf_20": round(cmf_20, 3),
        "mrs_composite": round(mrs_comp, 2),
        "reason": f"[SHORT] V7 Short Alpha Breakdown (5d {r_5d*100:.1f}%, 1m {r_1m*100:.1f}%, VolSurge {vol_surge:.2f}x, CMF {cmf_20:.2f}, Stop ${stop_price:.2f})",
    }


# =============================================================================
# STRATEGY V7 ENGINE: TITAN QUANT ARCHITECTURE
# =============================================================================

class StrategyV7Engine:
    """
    Strategy V7 Titan: Institutional Quant Engine.
    """

    def __init__(
        self,
        portfolio_or_settings: Optional[Union[Portfolio, SystemSettings]] = None,
        settings: Optional[SystemSettings] = None,
        target_positions: Optional[int] = None,
        min_positions: Optional[int] = None,
        max_positions: Optional[int] = None,
        max_stocks_per_sector: int = 6,
        broad_sector_grouping: bool = False,
        enable_pyramiding: bool = True,
        concentrated_apex_mode: bool = False,
    ):
        if isinstance(portfolio_or_settings, Portfolio):
            self.portfolio = portfolio_or_settings
            self.settings = settings or SystemSettings.get_settings()
        elif isinstance(portfolio_or_settings, SystemSettings):
            self.settings = portfolio_or_settings
            self.portfolio = getattr(self.settings, "target_portfolio", None)
        else:
            self.settings = settings or SystemSettings.get_settings()
            self.portfolio = getattr(self.settings, "target_portfolio", None)

        self.custom_target_positions = target_positions
        self.custom_min_positions = min_positions
        self.custom_max_positions = max_positions
        self.max_stocks_per_sector = max_stocks_per_sector
        self.broad_sector_grouping = bool(broad_sector_grouping)
        self.enable_pyramiding = bool(enable_pyramiding)
        self.concentrated_apex_mode = bool(concentrated_apex_mode)
        self.risk_manager = get_risk_manager()
        self.order_router = get_order_router(self.portfolio)

    def calculate_regime(
        self,
        calculation_date: Optional[date] = None,
        force_refresh: bool = False,
        concentrated_apex_mode: Optional[bool] = None,
    ) -> V7RegimeHealth:
        """Calculates or retrieves cached Regime Health Index (RHI)."""
        if calculation_date is None:
            calculation_date = timezone.now().date()

        is_conc = self.concentrated_apex_mode if concentrated_apex_mode is None else concentrated_apex_mode
        cache_key = f"v7_regime_health_{calculation_date.isoformat()}_{is_conc}"
        if not force_refresh:
            cached = _safe_cache_get(cache_key)
            if cached and isinstance(cached, dict):
                try:
                    return V7RegimeHealth(
                        rhi_score=float(cached["rhi_score"]),
                        regime=cached["regime"],
                        spy_price=Decimal(str(cached["spy_price"])),
                        spy_sma_50=Decimal(str(cached["spy_sma_50"])),
                        spy_sma_200=Decimal(str(cached["spy_sma_200"])),
                        spy_sma_50_slope=float(cached["spy_sma_50_slope"]),
                        spy_sma_200_slope=float(cached["spy_sma_200_slope"]),
                        breadth_pct=float(cached["breadth_pct"]),
                        realized_vol_20=float(cached["realized_vol_20"]),
                        min_positions=int(cached["min_positions"]),
                        target_positions=int(cached["target_positions"]),
                        max_positions=int(cached["max_positions"]),
                        cash_buffer_pct=Decimal(str(cached["cash_buffer_pct"])),
                        summary=cached["summary"],
                        is_bear_crash=bool(cached.get("is_bear_crash", False)),
                        is_rebound=bool(cached.get("is_rebound", False)),
                        can_short=bool(cached.get("can_short", False)),
                    )
                except Exception:
                    pass

        spy_stock = Stock.objects.filter(ticker="SPY").first()
        spy_closes = []
        if spy_stock:
            spy_closes = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("close", flat=True)
            )

        if len(spy_closes) < 20:
            proxy_stock = Stock.objects.filter(is_active=True, price_data__isnull=False).distinct().first()
            if proxy_stock:
                spy_closes = list(
                    proxy_stock.price_data.filter(date__lte=calculation_date)
                    .order_by("date")
                    .values_list("close", flat=True)
                )

        breadth_pct = self._calculate_universe_breadth(calculation_date)

        regime_result = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=breadth_pct,
            calculation_date=calculation_date,
            concentrated_apex_mode=is_conc,
        )

        _safe_cache_set(
            cache_key,
            {
                "rhi_score": regime_result.rhi_score,
                "regime": regime_result.regime,
                "spy_price": str(regime_result.spy_price),
                "spy_sma_50": str(regime_result.spy_sma_50),
                "spy_sma_200": str(regime_result.spy_sma_200),
                "spy_sma_50_slope": regime_result.spy_sma_50_slope,
                "spy_sma_200_slope": regime_result.spy_sma_200_slope,
                "breadth_pct": regime_result.breadth_pct,
                "realized_vol_20": regime_result.realized_vol_20,
                "min_positions": regime_result.min_positions,
                "target_positions": regime_result.target_positions,
                "max_positions": regime_result.max_positions,
                "cash_buffer_pct": str(regime_result.cash_buffer_pct),
                "summary": regime_result.summary,
                "is_bear_crash": regime_result.is_bear_crash,
                "is_rebound": regime_result.is_rebound,
                "can_short": regime_result.can_short,
            },
            timeout=300,
        )

        return regime_result

    def _calculate_universe_breadth(self, calculation_date: date) -> float:
        """Computes percentage of active universe stocks trading above their 50-day SMA."""
        active_stocks = Stock.objects.filter(is_active=True).exclude(ticker__in=["SPY", "SPCX", "QQQ", "IWM", "DIA", "VTI"])
        total_stocks = 0
        above_sma50_count = 0

        for s in active_stocks[:100]:
            bars = list(s.price_data.filter(date__lte=calculation_date).order_by("-date")[:50].values_list("close", flat=True))
            if len(bars) >= 20:
                total_stocks += 1
                sma_50_val = float(np.mean(bars))
                if float(bars[0]) >= sma_50_val:
                    above_sma50_count += 1

        if total_stocks == 0:
            return 65.0
        return float((above_sma50_count / total_stocks) * 100.0)

    def calculate_available_capital(
        self,
        portfolio: Portfolio,
        regime_health: Optional[V7RegimeHealth] = None,
        candidate_count: Optional[int] = None,
    ) -> Tuple[Decimal, Decimal]:
        """Calculates net equity and deployment capital with regime cash buffers and Bull Expansion margin headroom."""
        p = portfolio or self.portfolio
        if not p:
            return Decimal("100000.00"), Decimal("100000.00")

        p.calculate_total_value()
        total_equity = p.total_value if p.total_value and p.total_value > Decimal("0") else Decimal("100000.00")

        broker_bp = getattr(p, "broker_buying_power", None)
        cash_avail = p.current_cash

        reg = regime_health.regime if regime_health else V7Regime.BULL_EXPANSION
        reg_cap = DEFAULT_V7_CONFIG["regime_capacities"].get(reg, DEFAULT_V7_CONFIG["regime_capacities"][V7Regime.BULL_EXPANSION])
        cash_buffer_pct = reg_cap["cash_buffer_pct"]

        # Dynamic Margin Headroom:
        # 1. Bull Expansion: Dynamic leverage up to 2.0x-2.5x in high-conviction mode
        # 2. Defensive / Bear Crash: 1.40x-1.50x margin headroom for short alpha breakdown harvesting
        rhi_val = getattr(regime_health, "rhi_score", 0.0) if regime_health else 0.0
        is_bear_crash = getattr(regime_health, "is_bear_crash", False) or (reg == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION)

        if (reg == V7Regime.BULL_EXPANSION or rhi_val >= 75.0):
            if DEFAULT_V7_CONFIG.get("dynamic_margin_schedule", True):
                if total_equity < Decimal("105000.00"):
                    max_leverage = Decimal("1.00")
                elif total_equity < Decimal("120000.00"):
                    max_leverage = Decimal("1.15")
                elif total_equity < Decimal("140000.00"):
                    max_leverage = Decimal("1.25")
                elif total_equity < Decimal("200000.00"):
                    max_leverage = Decimal("1.35")
                elif total_equity < Decimal("350000.00"):
                    max_leverage = Decimal("1.45")
                else:
                    max_leverage = DEFAULT_V7_CONFIG.get("max_bull_margin", Decimal("1.55"))
            elif candidate_count is not None and candidate_count >= 15:
                max_leverage = reg_cap.get("dynamic_leverage_high", Decimal("2.50"))
            else:
                max_leverage = reg_cap.get("max_leverage", Decimal("2.00"))
        elif is_bear_crash and DEFAULT_V7_CONFIG.get("enable_short_alpha", True):
            max_leverage = reg_cap.get("bear_margin", DEFAULT_V7_CONFIG.get("bear_margin", Decimal("1.50")))
        else:
            max_leverage = reg_cap.get("max_leverage", Decimal("1.00"))

        max_portfolio_deployment = total_equity * max_leverage
        current_holdings_val = p.total_holdings_value
        headroom = max(Decimal("0.00"), max_portfolio_deployment - current_holdings_val)

        effective_cash = max(cash_avail, Decimal("0.00"))
        deploy_cushion = headroom if max_leverage > Decimal("1.00") else Decimal("0.00")
        if broker_bp and broker_bp > Decimal("0.00"):
            available_capital = min(broker_bp, effective_cash + deploy_cushion, headroom)
        else:
            available_capital = min(effective_cash + deploy_cushion, headroom)

        if max_leverage <= Decimal("1.00"):
            max_allowed_spend = total_equity * (Decimal("1.00") - cash_buffer_pct)
            if (current_holdings_val + available_capital) > max_allowed_spend:
                available_capital = max(Decimal("0.00"), max_allowed_spend - current_holdings_val)

        return total_equity, available_capital

    def get_pyramid_state(
        self, portfolio: Portfolio, stock: Stock, position: Position
    ) -> Tuple[int, Decimal]:
        """
        Retrieves pyramiding count and base tranche notional.
        Persists across server reboots by querying DB TradingSignal records and filled Trade history.
        """
        p_id = portfolio.id if portfolio else 0
        s_id = stock.id if stock else 0

        pyr_cache_key = f"v7_pyr_{p_id}_{s_id}"
        cached_count = _safe_cache_get(pyr_cache_key)

        cost = position.average_cost
        qty = abs(position.quantity)
        current_notional = cost * Decimal(str(qty))

        if cached_count is not None:
            adds_done = int(cached_count)
        else:
            created_dt = getattr(position, "created_at", None)
            sig_type = "SELL" if position.quantity < 0 else "BUY"
            pyr_signals = TradingSignal.objects.filter(
                stock=stock,
                signal_type=sig_type,
                reason__icontains="Pyramid",
            )
            if created_dt:
                pyr_signals = pyr_signals.filter(created_at__gte=created_dt)

            adds_done = pyr_signals.count()

            if adds_done == 0 and portfolio and hasattr(portfolio, "trades"):
                trade_type = "SELL" if position.quantity < 0 else "BUY"
                filled_adds = portfolio.trades.filter(
                    stock=stock,
                    trade_type=trade_type,
                    parent_trade__isnull=False,
                )
                if created_dt:
                    filled_adds = filled_adds.filter(created_at__gte=created_dt)
                adds_done = filled_adds.count()

            _safe_cache_set(pyr_cache_key, adds_done, timeout=86400 * 30)

        if adds_done == 0:
            base_notional = current_notional
        elif adds_done == 1:
            base_notional = current_notional / Decimal("1.35")
        else:
            base_notional = current_notional / Decimal("1.60")

        return adds_done, base_notional

    def screen_v7_candidates(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        regime_health: Optional[V7RegimeHealth] = None,
        open_slots: Optional[int] = None,
        available_capital: Optional[Decimal] = None,
    ) -> List[V7Candidate]:
        """Screens stock universe for Strategy V7 candidates."""
        if calculation_date is None:
            calculation_date = timezone.now().date()

        p = portfolio or self.portfolio
        if regime_health is None:
            regime_health = self.calculate_regime(calculation_date)

        spy_stock = Stock.objects.filter(ticker="SPY").first()
        spy_closes = []
        if spy_stock:
            spy_closes = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("close", flat=True)
            )

        excluded_ids: Set[int] = set()
        if p:
            held_ids = set(p.positions.filter(quantity__gt=0).values_list("stock_id", flat=True))
            pending_ids = set(
                p.trades.filter(
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"]
                ).values_list("stock_id", flat=True)
            )
            cooldown_cutoff = timezone.now() - timedelta(hours=DEFAULT_V7_CONFIG["re_entry_cooldown_hours"])
            cooldown_ids = set(
                p.trades.filter(
                    status="FILLED",
                    trade_type="SELL",
                    order_type__in=["STOP", "TRAILING_STOP"],
                    filled_at__gte=cooldown_cutoff,
                ).values_list("stock_id", flat=True)
            )
            excluded_ids |= held_ids | pending_ids | cooldown_ids

        unexecuted_sigs = set(
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").values_list("stock_id", flat=True)
        )
        excluded_ids |= unexecuted_sigs

        if open_slots is None:
            open_slots = 5
        if available_capital is None:
            _, available_capital = self.calculate_available_capital(p, regime_health)

        if available_capital <= Decimal("0") or open_slots <= 0:
            return []

        active_stocks = list(
            Stock.objects.filter(is_active=True)
            .exclude(id__in=excluded_ids)
            .exclude(ticker__in=["SPY", "QQQ", "IWM", "DIA", "VTI"])
        )

        total_equity = p.total_value if p and p.total_value > Decimal("0") else Decimal("100000.00")
        current_sector_counts: Dict[str, int] = {}
        if p:
            for pos in p.positions.filter(quantity__gt=0).select_related("stock"):
                sec = normalize_v7_sector(getattr(pos.stock, "sector", None), ticker=pos.stock.ticker, broad_grouping=self.broad_sector_grouping)
                current_sector_counts[sec] = current_sector_counts.get(sec, 0) + 1

        eligible_candidates: List[V7Candidate] = []
        for stock in active_stocks:
            if p and cache.get(f"v7_inflight_{p.id}_{stock.id}"):
                continue

            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("date", "open_price", "high", "low", "close", "volume")
            )
            if len(bars) < 50:
                continue

            closes = [b["close"] for b in bars]
            highs = [b["high"] for b in bars]
            lows = [b["low"] for b in bars]
            volumes = [b["volume"] for b in bars]

            tr_list = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(1, len(bars))]
            atr_14_val = Decimal(str(round(float(np.mean(tr_list[-14:])), 4))) if len(tr_list) >= 14 else Decimal("1.00")

            eval_res = evaluate_v7_candidate(
                closes=closes,
                highs=highs,
                lows=lows,
                volumes=volumes,
                atr_14=atr_14_val,
                portfolio_equity=total_equity,
                regime_health=regime_health,
                spy_closes=spy_closes,
                ticker=stock.ticker,
                sector=stock.sector,
                current_sector_counts=current_sector_counts,
                max_per_sector=self.max_stocks_per_sector,
                broad_sector_grouping=self.broad_sector_grouping,
                available_capital=available_capital,
            )

            if eval_res.get("is_eligible"):
                cand = V7Candidate(
                    stock=stock,
                    score=eval_res["score"],
                    archetype=eval_res["archetype"],
                    current_price=eval_res["current_price"],
                    pivot_price=eval_res["pivot_price"],
                    stop_price=eval_res["stop_price"],
                    stop_distance=eval_res["stop_distance"],
                    trail_percent=eval_res["trail_percent"],
                    target_value=eval_res["target_value"],
                    target_quantity=eval_res["target_quantity"],
                    weight_pct=eval_res["weight_pct"],
                    atr_14=eval_res["atr_14"],
                    atr_pct=eval_res["atr_pct"],
                    mrs_score=eval_res["mrs_score"],
                    mrs_slope=eval_res["mrs_slope"],
                    cmf_20=eval_res["cmf_20"],
                    squeeze_status=eval_res["squeeze_status"],
                    reason=eval_res["reason"],
                    sector=eval_res["sector"],
                    order_type="MARKET",
                    indicators=eval_res.get("indicators", {}),
                )
                eligible_candidates.append(cand)

        eligible_candidates.sort(key=lambda c: c.score, reverse=True)

        # Apex Leader Conviction Multiplier:
        # If candidate is top-quintile with high Mansfield RS (mrs_20 > 1.5) and positive CMF (> 0),
        # apply 1.50x conviction multiplier (up to 8.0% notional ceiling in Bull Expansion)
        is_bull = (regime_health.regime == V7Regime.BULL_EXPANSION) if regime_health else False
        top_quintile_cutoff = max(1, len(eligible_candidates) // 5)
        for cand in eligible_candidates[:top_quintile_cutoff]:
            if cand.mrs_score > 1.5 and cand.cmf_20 > 0.0:
                max_ceiling = DEFAULT_V7_CONFIG["apex_max_weight_pct"] if is_bull else DEFAULT_V7_CONFIG["max_weight_pct"]
                new_w = min(max_ceiling, (cand.weight_pct * DEFAULT_V7_CONFIG["apex_conviction_mult"]).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
                if new_w > cand.weight_pct:
                    cand.weight_pct = new_w
                    cand.target_value = (total_equity * new_w).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cand.target_quantity = int(cand.target_value // cand.current_price)
                    cand.reason += f" [Apex Leader {DEFAULT_V7_CONFIG['apex_conviction_mult']}x Conviction]"

        return eligible_candidates[:open_slots]

    def screen_v7_short_candidates(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        open_slots: int = 3,
        available_capital: Optional[Decimal] = None,
    ) -> List[Dict[str, Any]]:
        """Screens stock universe for Bi-Directional Short Alpha candidates during Bear/Crash regimes."""
        if calculation_date is None:
            calculation_date = timezone.now().date()

        p = portfolio or self.portfolio
        excluded_ids: Set[int] = set()
        if p:
            held_ids = set(p.positions.exclude(quantity=0).values_list("stock_id", flat=True))
            pending_ids = set(
                p.trades.filter(
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"]
                ).values_list("stock_id", flat=True)
            )
            excluded_ids |= held_ids | pending_ids

        unexecuted_sigs = set(
            TradingSignal.objects.filter(is_executed=False, signal_type="SELL").values_list("stock_id", flat=True)
        )
        excluded_ids |= unexecuted_sigs

        active_stocks = list(
            Stock.objects.filter(is_active=True)
            .exclude(id__in=excluded_ids)
            .exclude(ticker__in=["SPY", "QQQ", "IWM", "DIA", "VTI"])
        )

        total_equity = p.total_value if p and p.total_value > Decimal("0") else Decimal("100000.00")
        short_cands: List[Dict[str, Any]] = []

        spy_stock = Stock.objects.filter(ticker="SPY").first()
        spy_closes = []
        if spy_stock:
            spy_closes = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("close", flat=True)
            )

        for stock in active_stocks:
            if p and cache.get(f"v7_inflight_{p.id}_{stock.id}"):
                continue

            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("open_price", "high", "low", "close", "volume")
            )
            if len(bars) < 25:
                continue

            closes = [b["close"] for b in bars]
            highs = [b["high"] for b in bars]
            lows = [b["low"] for b in bars]
            volumes = [b["volume"] for b in bars]

            eval_res = evaluate_v7_short_candidate(
                closes=closes,
                highs=highs,
                lows=lows,
                volumes=volumes,
                portfolio_equity=total_equity,
                ticker=stock.ticker,
                sector=stock.sector,
                available_capital=available_capital,
                open_short_slots=open_slots,
                spy_closes=spy_closes,
            )

            if eval_res.get("is_eligible"):
                eval_res["stock"] = stock
                short_cands.append(eval_res)

        # Strictly mathematical ranking (momentum breakdown, volume surge, relative weakness, and distribution)
        short_cands.sort(key=lambda x: x["score"], reverse=True)
        return short_cands[:open_slots]

    # Production specification method aliases
    get_top_candidates = screen_v7_candidates
    get_top_short_candidates = screen_v7_short_candidates

    def evaluate_v7_position_risk(
        self,
        position: Position,
        calculation_date: Optional[date] = None,
        regime_health: Optional[V7RegimeHealth] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        V7 Dynamic Exit, Convex Pyramiding Stop, and Kase/Chandelier Trailing Ratchet.
        """
        if not position or position.quantity == 0:
            return None

        stock = position.stock
        cur_p = position.current_price or getattr(stock, "latest_close_price", None) or position.average_cost
        if not cur_p or cur_p <= Decimal("0"):
            return None

        cost = position.average_cost
        if not cost or cost <= Decimal("0"):
            return None

        cost = Decimal(str(cost))
        cur_p = Decimal(str(cur_p))
        p_id = position.portfolio_id or 0
        s_id = stock.id or 0

        # =====================================================================
        # A. SHORT POSITION RISK & PROFIT HARVESTING (CRASH ALPHA)
        # =====================================================================
        if position.quantity < 0:
            sh_qty = abs(position.quantity)
            trough_cache_key = f"v7_trough_{p_id}_{s_id}"
            cached_trough = _safe_cache_get(trough_cache_key)

            entry_dt = getattr(position, "created_at", None)
            entry_date = entry_dt.date() if entry_dt else None
            if not entry_date or entry_date == (calculation_date or timezone.now().date()):
                p_obj = getattr(position, "portfolio", None)
                if p_obj and hasattr(p_obj, "trades"):
                    first_sell = p_obj.trades.filter(stock=stock, trade_type="SELL", status="FILLED").order_by("created_at").first()
                    if first_sell and first_sell.created_at:
                        entry_date = first_sell.created_at.date()

            db_trough = None
            if entry_date:
                lowest_bar = (
                    stock.price_data.filter(date__gte=entry_date, date__lte=calculation_date or timezone.now().date())
                    .order_by("low")
                    .values_list("low", flat=True)
                    .first()
                )
                if lowest_bar is not None:
                    db_trough = Decimal(str(lowest_bar))

            candidates_trough = [cur_p]
            if cached_trough is not None:
                candidates_trough.append(Decimal(str(cached_trough)))
            if db_trough is not None:
                candidates_trough.append(db_trough)
            in_mem_trough = getattr(position, "trough_price", None)
            if in_mem_trough is not None:
                candidates_trough.append(Decimal(str(in_mem_trough)))

            trough_p = min(candidates_trough)
            _safe_cache_set(trough_cache_key, trough_p, timeout=86400 * 90)
            position.trough_price = trough_p

            short_gain_pct = ((cost - cur_p) / cost) * Decimal("100")
            short_gain_float = float(short_gain_pct)
            peak_short_gain_pct = ((cost - trough_p) / cost) * Decimal("100")
            peak_short_gain_float = float(peak_short_gain_pct)

            # 1. Noise-immune Hard Stop Loss on Short (10% to 12% above entry)
            short_sl_pct = DEFAULT_V7_CONFIG.get("short_stop_loss_pct", Decimal("11.00"))
            short_stop_price = cost * (Decimal("1.00") + (short_sl_pct / Decimal("100.0")))
            if cur_p >= short_stop_price:
                _safe_cache_delete(trough_cache_key)
                _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                return {
                    "action": "BUY",
                    "trigger_type": "SHORT_STOP_LOSS",
                    "order_type": "MARKET",
                    "stop_price": cur_p,
                    "current_price": cur_p,
                    "shares_to_sell": sh_qty,
                    "reason": f"[SHORT COVER] Noise-immune Short Stop Loss triggered at {short_gain_pct:+.2f}% (Price ${cur_p:.2f} >= Stop ${short_stop_price:.2f}).",
                }

            # 2. Breakeven Ratchet: at +12% short profit, lower stop to cost - 2.0%
            if peak_short_gain_float >= float(DEFAULT_V7_CONFIG.get("short_breakeven_gain_pct", Decimal("12.00"))):
                be_stop = cost * Decimal("0.98")
                if cur_p >= be_stop:
                    _safe_cache_delete(trough_cache_key)
                    _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                    return {
                        "action": "BUY",
                        "trigger_type": "SHORT_BREAKEVEN_STOP",
                        "order_type": "MARKET",
                        "stop_price": cur_p,
                        "current_price": cur_p,
                        "shares_to_sell": sh_qty,
                        "reason": f"[SHORT COVER] Breakeven ratchet locked in profit (Peak +{peak_short_gain_float:.1f}%, exited at ${cur_p:.2f}).",
                    }

            # 3. Dynamic Trailing Stop from Trough
            if peak_short_gain_float >= float(DEFAULT_V7_CONFIG.get("short_trail_gain_threshold_pct", Decimal("20.00"))):
                trail_cush = (
                    DEFAULT_V7_CONFIG.get("short_trail_runner_cushion_pct", Decimal("0.18"))
                    if peak_short_gain_float >= 40.0
                    else DEFAULT_V7_CONFIG.get("short_trail_cushion_pct", Decimal("0.22"))
                )
                trail_stop = trough_p * (Decimal("1.00") + trail_cush)
                if cur_p >= trail_stop:
                    _safe_cache_delete(trough_cache_key)
                    _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                    return {
                        "action": "BUY",
                        "trigger_type": "SHORT_DYNAMIC_TRAILING_STOP",
                        "order_type": "MARKET",
                        "stop_price": cur_p,
                        "current_price": cur_p,
                        "shares_to_sell": sh_qty,
                        "reason": f"[SHORT COVER] Dynamic Trailing Stop triggered (Trough ${trough_p:.2f} [+ {peak_short_gain_float:.1f}%], stop ${trail_stop:.2f}).",
                    }

            # 4. Bull Recovery Cover: cover short if market transitions back into strong Bull Expansion
            if regime_health and regime_health.regime == V7Regime.BULL_EXPANSION and regime_health.rhi_score >= 75.0:
                _safe_cache_delete(trough_cache_key)
                _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                return {
                    "action": "BUY",
                    "trigger_type": "BULL_RECOVERY_COVER",
                    "order_type": "MARKET",
                    "stop_price": cur_p,
                    "current_price": cur_p,
                    "shares_to_sell": sh_qty,
                    "reason": "[SHORT COVER] Bull Recovery Cover: market transitioned to Bull Expansion. Covering short to eliminate squeeze risk.",
                }

            return None

        # =====================================================================
        # B. LONG POSITION RISK & TRAILING RATCHET
        # =====================================================================
        pnl_pct = ((cur_p - cost) / cost) * Decimal("100")
        pnl_float = float(pnl_pct)

        peak_cache_key = f"v7_peak_{p_id}_{s_id}"
        cached_peak = _safe_cache_get(peak_cache_key)

        entry_dt = getattr(position, "created_at", None)
        entry_date = entry_dt.date() if entry_dt else None

        if not entry_date or entry_date == (calculation_date or timezone.now().date()):
            p_obj = getattr(position, "portfolio", None)
            if p_obj and hasattr(p_obj, "trades"):
                first_buy = p_obj.trades.filter(stock=stock, trade_type="BUY", status="FILLED").order_by("created_at").first()
                if first_buy and first_buy.created_at:
                    entry_date = first_buy.created_at.date()

        db_peak = None
        if entry_date:
            highest_bar = (
                stock.price_data.filter(date__gte=entry_date, date__lte=calculation_date or timezone.now().date())
                .order_by("-high")
                .values_list("high", flat=True)
                .first()
            )
            if highest_bar is not None:
                db_peak = Decimal(str(highest_bar))

        in_mem_peak = getattr(position, "peak_price", None)
        in_mem_peak = Decimal(str(in_mem_peak)) if in_mem_peak is not None else None

        candidates_peak = [cur_p]
        if cached_peak is not None:
            candidates_peak.append(Decimal(str(cached_peak)))
        if db_peak is not None:
            candidates_peak.append(db_peak)
        if in_mem_peak is not None:
            candidates_peak.append(in_mem_peak)

        peak_p = max(candidates_peak)
        _safe_cache_set(peak_cache_key, peak_p, timeout=86400 * 90)
        position.peak_price = peak_p

        p_obj = getattr(position, "portfolio", None)
        if p_obj and hasattr(p_obj, "trades"):
            Trade.objects.filter(portfolio=p_obj, stock=stock, trade_type="BUY").update(peak_price=peak_p)

        peak_pnl_pct = ((peak_p - cost) / cost) * Decimal("100")
        peak_pnl_float = float(peak_pnl_pct)

        # 1. Hard Initial Stop Loss (-5.0% to -8.5% noise-immune floor)
        configured_sl = abs(Decimal(str(self.settings.stop_loss_pct or "6.50")))
        hard_sl_threshold = -max(DEFAULT_V7_CONFIG["stop_loss_min_pct"], min(DEFAULT_V7_CONFIG["stop_loss_max_pct"], configured_sl))
        if pnl_pct <= hard_sl_threshold:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            return {
                "action": "SELL",
                "trigger_type": "STOP_LOSS",
                "order_type": "STOP",
                "stop_price": cur_p,
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": f"V7 Hard Stop triggered at {pnl_pct:.2f}% (Limit: {hard_sl_threshold:.2f}%).",
            }

        # 2. Position ATR & Volatility Cushion
        atr_pct = self._calculate_position_atr_pct(stock, calculation_date, cur_p)
        atr_dollars = cur_p * atr_pct

        # 3. Pyramiding State & Collective Stop Floor
        adds_done, _ = self.get_pyramid_state(position.portfolio, stock, position)
        pyr_floor: Optional[Decimal] = None

        if adds_done == 1:
            # Tranche 2 active: collective stop adjusted to Average Cost + 1.0% (Risk-free trade)
            pyr_floor = cost * (Decimal("1.00") + (DEFAULT_V7_CONFIG["pyramid_tranche_2_stop_buffer_pct"] / Decimal("100.0")))
        elif adds_done >= 2:
            # Tranche 3 active: collective stop moved to +10% floor while preserving at least 2.0x ATR room
            floor_pct = DEFAULT_V7_CONFIG.get("pyramid_tranche_3_floor_pct", Decimal("10.00"))
            desired_floor = cost * (Decimal("1.00") + (floor_pct / Decimal("100.0")))
            atr_floor_limit = peak_p - (atr_dollars * Decimal("2.00"))
            pyr_floor = max(cost * Decimal("1.02"), min(desired_floor, atr_floor_limit))

        if pyr_floor is not None and cur_p <= pyr_floor:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            return {
                "action": "SELL",
                "trigger_type": "PYRAMID_COLLECTIVE_STOP",
                "order_type": "MARKET",
                "stop_price": cur_p,
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": f"V7 Convex Pyramiding Collective Stop breached (Tier {adds_done}, floor ${pyr_floor:.2f}, exited at +{pnl_float:.2f}%).",
            }

        # 4. Dynamic Kase/Chandelier Trailing Ratchet
        # Preserves >= 2.0x ATR breathing room across all runner stages to prevent whipsaw liquidations
        if peak_pnl_float >= 200.0:
            # Super-bagger runner (>= +200% up to +300%+): 2.0x ATR ratchet with guaranteed +150% to +200% floor
            atr_mult = Decimal("2.00")
            ratchet_stop = peak_p - (atr_dollars * atr_mult)
            guaranteed_floor = cost * Decimal("2.50") if peak_pnl_float >= 300.0 else cost * Decimal("1.80")
            effective_stop = max(guaranteed_floor, ratchet_stop, pyr_floor or Decimal("0.00"))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif peak_pnl_float >= 100.0:
            # Multi-bagger runner (>= +100%): 2.0x ATR trailing ratchet with guaranteed +60% floor
            atr_mult = DEFAULT_V7_CONFIG.get("kase_runner_atr_mult", Decimal("2.00"))
            ratchet_stop = peak_p - (atr_dollars * atr_mult)
            guaranteed_floor = cost * Decimal("1.60")
            effective_stop = max(guaranteed_floor, ratchet_stop, pyr_floor or Decimal("0.00"))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif peak_pnl_float >= 40.0:
            # Mid-stage acceleration (>= +40%): 2.25x ATR trailing ratchet with guaranteed +20% floor
            atr_mult = DEFAULT_V7_CONFIG.get("kase_mid_atr_mult", Decimal("2.25"))
            ratchet_stop = peak_p - (atr_dollars * atr_mult)
            guaranteed_floor = cost * Decimal("1.20")
            effective_stop = max(guaranteed_floor, ratchet_stop, pyr_floor or Decimal("0.00"))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif peak_pnl_float >= 10.0:
            # Early-stage runner (< 40%): wide 2.75x ATR breathing room to let runners develop
            atr_mult = DEFAULT_V7_CONFIG.get("kase_early_atr_mult", Decimal("2.75"))
            ratchet_stop = peak_p - (atr_dollars * atr_mult)
            effective_stop = max(ratchet_stop, pyr_floor or (cost * Decimal("1.005")))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            effective_stop = Decimal("0.00")
            trail_pct = Decimal("8.00")

        if effective_stop > Decimal("0.00") and cur_p <= effective_stop:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            return {
                "action": "SELL",
                "trigger_type": "DYNAMIC_TRAILING_STOP",
                "order_type": "TRAILING_STOP",
                "trail_percent": trail_pct,
                "stop_price": cur_p,
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": (
                    f"V7 Kase/Chandelier Trailing Ratchet Exit: locked gain {pnl_pct:+.1f}% "
                    f"(peak ${peak_p:.2f} [+ {peak_pnl_float:.1f}%], stop ${effective_stop:.2f})."
                ),
            }

        # 4. Defensive Regime / Crash Capital Preservation
        if regime_health and (regime_health.regime == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION or getattr(regime_health, "is_bear_crash", False)):
            prune_cutoff = -1.5 if getattr(regime_health, "is_bear_crash", False) else -2.0
            if pnl_float < prune_cutoff:
                _safe_cache_delete(peak_cache_key)
                _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                return {
                    "action": "SELL",
                    "trigger_type": "DEFENSIVE_REGIME_PRUNE",
                    "order_type": "MARKET",
                    "current_price": cur_p,
                    "shares_to_sell": position.quantity,
                    "reason": f"V7 Defensive/Crash Capital Preservation: pruning underwater position ({pnl_pct:.2f}% < {prune_cutoff:.1f}%).",
                }

        # 5. Quant Capital Floor Defense: strictly protect $100,000 capital floor
        p_obj = getattr(position, "portfolio", None)
        floor_thresh = DEFAULT_V7_CONFIG.get("floor_defense_threshold", Decimal("101000.00"))
        if p_obj and p_obj.total_value and p_obj.total_value <= floor_thresh and pnl_float < 0.0:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            return {
                "action": "SELL",
                "trigger_type": "CAPITAL_FLOOR_DEFENSE",
                "order_type": "MARKET",
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": (
                    f"V7 Capital Floor Defense: strictly protecting $100k floor "
                    f"(portfolio value ${p_obj.total_value:.2f} <= ${floor_thresh:.2f}, position pnl {pnl_pct:.2f}%)."
                ),
            }

        # 6. Opportunity Cost Stale Capital Rotation / Pruning
        # Extend stale pruning to 25 days if CMF > 0 to allow healthy base consolidation
        active_count = p_obj.positions.filter(quantity__gt=0).count() if p_obj else 0
        min_prune_capacity = 18

        if active_count >= min_prune_capacity and position.quantity > 0 and -2.0 <= pnl_float <= 2.5:
            created_dt = getattr(position, "created_at", None)
            holding_days = (calculation_date - created_dt.date()).days if created_dt and hasattr(created_dt, "date") else 0

            recent_bars = list(
                stock.price_data.filter(date__lte=calculation_date or timezone.now().date())
                .order_by("-date")[:25]
                .values("high", "low", "close", "volume")
            )
            cmf_val = 0.0
            if len(recent_bars) >= 10:
                h_b = [float(b["high"]) for b in reversed(recent_bars)]
                l_b = [float(b["low"]) for b in reversed(recent_bars)]
                c_b = [float(b["close"]) for b in reversed(recent_bars)]
                v_b = [float(b["volume"]) for b in reversed(recent_bars)]
                sq = detect_ttm_squeeze(h_b, l_b, c_b, v_b)
                cmf_val = sq.get("cmf_20", 0.0)

            stale_threshold_days = DEFAULT_V7_CONFIG["stale_prune_cmf_grace_days"] if cmf_val > 0.0 else DEFAULT_V7_CONFIG["stale_prune_base_days"]

            if holding_days >= stale_threshold_days:
                recent_closes = [float(b["close"]) for b in recent_bars[:20]]
                sma_20_val = Decimal(str(round(float(np.mean(recent_closes)), 4))) if len(recent_closes) >= 10 else cur_p
                if cur_p < sma_20_val:
                    _safe_cache_delete(peak_cache_key)
                    _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                    return {
                        "action": "SELL",
                        "trigger_type": "STALE_CAPITAL_ROTATION",
                        "order_type": "MARKET",
                        "current_price": cur_p,
                        "shares_to_sell": position.quantity,
                        "reason": (
                            f"V7 Stale Capital Rotation: pruning flat position ({pnl_pct:+.1f}% after {holding_days}d "
                            f"[CMF {cmf_val:.3f}, grace {stale_threshold_days}d] below 20-SMA) to redeploy capital into apex leader."
                        ),
                    }

    def _calculate_position_atr_pct(
        self, stock: Stock, calculation_date: Optional[date], current_price: Decimal
    ) -> Decimal:
        recent_bars = list(
            stock.price_data.filter(date__lte=calculation_date or timezone.now().date())
            .order_by("-date")[:20]
            .values("high", "low", "close")
        )
        if len(recent_bars) >= 14:
            tr_list = []
            for i in range(len(recent_bars) - 1):
                h = float(recent_bars[i]["high"])
                l = float(recent_bars[i]["low"])
                c_prev = float(recent_bars[i + 1]["close"])
                tr_list.append(max(h - l, abs(h - c_prev), abs(l - c_prev)))
            atr_val = float(np.mean(tr_list[:14]))
            return Decimal(str(round(atr_val / float(current_price), 4)))
        return Decimal("0.025")

    def generate_trading_signals(
        self, portfolio: Portfolio, calculation_date: Optional[date] = None
    ) -> Tuple[List[TradingSignal], List[TradingSignal]]:
        """Generates Strategy V7 buy and sell signals."""
        p = portfolio or self.portfolio
        if calculation_date is None:
            calculation_date = timezone.now().date()

        regime_health = self.calculate_regime(calculation_date)
        total_equity, available_capital = self.calculate_available_capital(p, regime_health)

        target_pos = self.custom_target_positions or regime_health.target_positions

        buy_signals: List[TradingSignal] = []
        sell_signals: List[TradingSignal] = []

        active_positions = list(p.positions.exclude(quantity=0).select_related("stock")) if p else []

        freed_capital = Decimal("0.00")
        for pos in active_positions:
            exit_plan = self.evaluate_v7_position_risk(pos, calculation_date, regime_health)
            if exit_plan:
                act = exit_plan.get("action", "SELL")
                sig = TradingSignal(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type=act,
                    target_quantity=exit_plan.get("shares_to_sell", abs(pos.quantity)),
                    order_type=exit_plan.get("order_type", "MARKET"),
                    stop_price=exit_plan.get("stop_price"),
                    limit_price=exit_plan.get("limit_price"),
                    trail_percent=exit_plan.get("trail_percent"),
                    reason=exit_plan.get("reason", "V7 Risk Exit"),
                )
                if act == "BUY":
                    buy_signals.append(sig)
                else:
                    sell_signals.append(sig)
                    if pos.quantity > 0:
                        freed_capital += (pos.current_price or pos.average_cost) * Decimal(str(pos.quantity))

        effective_available = available_capital + freed_capital

        # Step 2: Convex Asymmetric Pyramiding (Longs & Short Alpha)
        if self.enable_pyramiding and effective_available >= Decimal("500.00"):
            for pos in active_positions:
                if any(s.stock_id == pos.stock_id for s in sell_signals) or any(s.stock_id == pos.stock_id for s in buy_signals):
                    continue

                cur_p = pos.current_price or pos.average_cost
                cost = pos.average_cost
                if not cur_p or not cost or cost <= Decimal("0"):
                    continue

                # A. Long Position Pyramiding (quantity > 0)
                if pos.quantity > 0:
                    gain_pct = ((cur_p - cost) / cost) * Decimal("100")
                    adds_done, base_notional = self.get_pyramid_state(p, pos.stock, pos)

                    if adds_done < DEFAULT_V7_CONFIG["pyramid_max_adds"]:
                        if adds_done == 0 and gain_pct >= DEFAULT_V7_CONFIG["pyramid_tier1_gain_pct"]:
                            add_mult = DEFAULT_V7_CONFIG["pyramid_tranche_2_mult"]
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.35"))
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                stop_target = (cost * (Decimal("1.00") + (DEFAULT_V7_CONFIG["pyramid_tranche_2_stop_buffer_pct"] / Decimal("100.0")))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="BUY",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"V7 Pyramid Tranche 2 (+{gain_pct:.1f}% gain runner compounding, "
                                        f"collective stop locked at avg_cost + 1.0% [${stop_target:.2f}])"
                                    ),
                                )
                                buy_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

                        elif adds_done == 1 and gain_pct >= DEFAULT_V7_CONFIG["pyramid_tier2_gain_pct"]:
                            add_mult = DEFAULT_V7_CONFIG["pyramid_tranche_3_mult"]
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.30"))
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                stop_target = (cost * (Decimal("1.00") + (DEFAULT_V7_CONFIG["pyramid_tranche_3_floor_pct"] / Decimal("100.0")))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="BUY",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"V7 Pyramid Tranche 3 (+{gain_pct:.1f}% gain runner compounding, "
                                        f"collective stop moved to +15% floor [${stop_target:.2f}])"
                                    ),
                                )
                                buy_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

                # B. Short Alpha Position Pyramiding (quantity < 0, 2-tier compounding)
                elif pos.quantity < 0 and DEFAULT_V7_CONFIG.get("enable_short_alpha", True):
                    gain_pct = ((cost - cur_p) / cost) * Decimal("100")
                    adds_done, base_notional = self.get_pyramid_state(p, pos.stock, pos)
                    short_max_adds = DEFAULT_V7_CONFIG.get("short_pyramid_max_adds", 2)

                    if adds_done < short_max_adds:
                        tier1_hurdle = DEFAULT_V7_CONFIG.get("short_pyramid_gain_pct", Decimal("15.00"))
                        tier2_hurdle = DEFAULT_V7_CONFIG.get("short_pyramid_tier2_gain_pct", Decimal("25.00"))

                        if adds_done == 0 and gain_pct >= tier1_hurdle:
                            add_mult = DEFAULT_V7_CONFIG.get("short_pyramid_tranche_2_mult", Decimal("0.35"))
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.35"))
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                stop_target = (cost * Decimal("0.98")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="SELL",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"[SHORT PYRAMID] V7 Short Pyramid Tranche 2 (+{gain_pct:.1f}% short profit compounding, "
                                        f"collective stop lowered to [${stop_target:.2f}])"
                                    ),
                                )
                                pyr_sig.is_short_authorized = True
                                sell_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

                        elif adds_done == 1 and gain_pct >= tier2_hurdle:
                            add_mult = DEFAULT_V7_CONFIG.get("short_pyramid_tranche_3_mult", Decimal("0.25"))
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.30"))
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                stop_target = (cost * Decimal("0.85")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="SELL",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"[SHORT PYRAMID] V7 Short Pyramid Tranche 3 (+{gain_pct:.1f}% short profit compounding, "
                                        f"collective stop locked at +15% floor [${stop_target:.2f}])"
                                    ),
                                )
                                pyr_sig.is_short_authorized = True
                                sell_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

        # Step 3: Screen and Size New Entries
        is_crash_regime = getattr(regime_health, "is_bear_crash", False) or (regime_health.regime == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION)
        can_short = getattr(regime_health, "can_short", False) or (is_crash_regime and not getattr(regime_health, "is_rebound", False))

        if is_crash_regime and DEFAULT_V7_CONFIG.get("enable_short_alpha", True) and can_short:
            # =================================================================
            # BI-DIRECTIONAL SHORT ALPHA ENGINE (BEAR / CRASH HARVESTER)
            # =================================================================
            # 1. Freeze all long entries (0 longs).
            # 2. Deploy up to 3 Short Alpha slots on technical breakdown stocks.
            active_shorts = sum(1 for pos in active_positions if pos.quantity < 0 and not any(s.stock_id == pos.stock_id for s in buy_signals))
            max_shorts = DEFAULT_V7_CONFIG.get("max_short_positions", 3)
            open_short_slots = max(0, max_shorts - active_shorts)

            if open_short_slots > 0 and effective_available >= Decimal("2000.00"):
                short_candidates = self.screen_v7_short_candidates(
                    portfolio=p,
                    calculation_date=calculation_date,
                    open_slots=open_short_slots,
                    available_capital=effective_available,
                )
                for sc in short_candidates:
                    if len([s for s in sell_signals if "[SHORT]" in (s.reason or "")]) >= open_short_slots:
                        break
                    if sc["target_value"] > effective_available:
                        cand_qty = int(effective_available // sc["current_price"])
                        if cand_qty <= 0:
                            continue
                        sc["target_quantity"] = cand_qty
                        sc["target_value"] = (Decimal(str(cand_qty)) * sc["current_price"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                    short_sig = TradingSignal(
                        stock=sc["stock"],
                        signal_date=calculation_date,
                        signal_type="SELL",
                        target_value=sc["target_value"],
                        target_quantity=sc["target_quantity"],
                        stop_price=sc["stop_price"],
                        order_type="MARKET",
                        reason=sc["reason"],
                    )
                    sell_signals.append(short_sig)
                    effective_available -= short_sig.target_value
        else:
            # =================================================================
            # CONCENTRATED LONG ALPHA ENGINE (BULL / RECOVERY REGIMES)
            # =================================================================
            current_long_count = sum(1 for pos in active_positions if pos.quantity > 0 and not any(s.stock_id == pos.stock_id for s in sell_signals))
            open_slots = max(0, target_pos - current_long_count)

            if open_slots > 0 and effective_available >= Decimal("1000.00"):
                candidates = self.screen_v7_candidates(
                    portfolio=p,
                    calculation_date=calculation_date,
                    regime_health=regime_health,
                    open_slots=open_slots,
                    available_capital=effective_available,
                )

                for cand in candidates:
                    if len(buy_signals) >= (open_slots + len([s for s in buy_signals if "Pyramid" in s.reason])):
                        break
                    if cand.target_value > effective_available:
                        cand_qty = int(effective_available // cand.current_price)
                        if cand_qty <= 0:
                            continue
                        cand.target_quantity = cand_qty
                        cand.target_value = (Decimal(str(cand_qty)) * cand.current_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                    sig = TradingSignal(
                        stock=cand.stock,
                        signal_date=calculation_date,
                        signal_type="BUY",
                        target_value=cand.target_value,
                        target_quantity=cand.target_quantity,
                        stop_price=cand.stop_price,
                        trail_percent=cand.trail_percent,
                        order_type=cand.order_type,
                        limit_price=cand.limit_price,
                        reason=cand.reason,
                    )
                    buy_signals.append(sig)
                    effective_available -= cand.target_value

        return buy_signals, sell_signals

    def execute_v7_rebalance(
        self,
        portfolio: Portfolio,
        buy_signals: List[TradingSignal],
        sell_signals: List[TradingSignal],
    ) -> Dict[str, Any]:
        """Executes Strategy V7 rebalance with duplicate prevention and rate limiting."""
        p = portfolio or self.portfolio
        router = get_order_router(p)
        sold_trades = []
        bought_trades = []

        def _persist_sig(s: TradingSignal, update_fields: Optional[List[str]] = None) -> None:
            try:
                if s.pk:
                    if update_fields:
                        s.save(update_fields=update_fields)
                    else:
                        s.save()
                else:
                    s.save()
            except Exception:
                pass

        # Step 1: Execute Sells First (Includes long liquidations and short entries)
        for sig in sell_signals:
            try:
                is_short_entry = "[SHORT]" in (sig.reason or "") or getattr(sig, "is_short_authorized", False)
                if is_short_entry:
                    has_pending_sell = Trade.objects.filter(
                        portfolio=p,
                        stock=sig.stock,
                        trade_type="SELL",
                        status__in=["PENDING", "SUBMITTED", "TRIGGERED", "ACCEPTED", "NEW", "HELD"],
                        is_settled=False,
                    ).exists()
                    if has_pending_sell:
                        logger.info(f"[StrategyV7] Active short sell already pending for {sig.stock.ticker}. Skipping duplicate.")
                        sig.is_executed = True
                        _persist_sig(sig, ["is_executed"])
                        continue

                    qty = sig.target_quantity or 1
                    price = sig.limit_price or sig.stop_price or getattr(sig.stock, "latest_close_price", None) or Decimal("100.00")
                    trade = router.route_order(
                        portfolio=p,
                        stock=sig.stock,
                        action="SELL",
                        order_type=sig.order_type or "MARKET",
                        quantity=qty,
                        price=price,
                        stop_price=sig.stop_price,
                        is_short_authorized=True,
                        time_in_force="DAY",
                    )
                    if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                        sold_trades.append(trade)
                        sig.is_executed = True
                        sig.executed_at = timezone.now()
                        _persist_sig(sig, ["is_executed", "executed_at"])
                        trough_key = f"v7_trough_{p.id}_{sig.stock.id}"
                        _safe_cache_set(trough_key, price, timeout=86400 * 90)
                        if "[SHORT PYRAMID]" in (sig.reason or ""):
                            pyr_key = f"v7_pyr_{p.id}_{sig.stock.id}"
                            cur_cnt = _safe_cache_get(pyr_key, 0)
                            _safe_cache_set(pyr_key, cur_cnt + 1, timeout=86400 * 30)
                    else:
                        sig.is_executed = True
                        _persist_sig(sig, ["is_executed"])
                    continue

                pos = p.positions.filter(stock=sig.stock, quantity__gt=0).first()
                if not pos:
                    sig.is_executed = True
                    _persist_sig(sig, ["is_executed"])
                    continue

                has_pending_sell = Trade.objects.filter(
                    portfolio=p,
                    stock=sig.stock,
                    trade_type="SELL",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED", "ACCEPTED", "NEW", "HELD"],
                    is_settled=False,
                ).exists()
                if has_pending_sell:
                    logger.info(f"[StrategyV7] Active sell already pending for {sig.stock.ticker}. Skipping duplicate.")
                    sig.is_executed = True
                    _persist_sig(sig, ["is_executed"])
                    continue

                qty = sig.target_quantity or pos.quantity
                trade = router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="SELL",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=sig.limit_price or sig.stop_price or getattr(pos, "current_price", None),
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=sig.trail_percent,
                    time_in_force="DAY",
                )
                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    sold_trades.append(trade)
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    _persist_sig(sig, ["is_executed", "executed_at"])
            except Exception as e:
                logger.error(f"[StrategyV7] Error executing sell for {sig.stock.ticker}: {e}")

        # Step 2: Refresh Portfolio Capital
        p.refresh_from_db()

        # Step 3: Rate Limiting Guardrail (Max 25 orders/min)
        sixty_secs_ago = timezone.now() - timedelta(seconds=60)
        recent_orders = Trade.objects.filter(
            portfolio=p,
            created_at__gte=sixty_secs_ago,
            parent_trade__isnull=True,
        ).count()
        max_rate = DEFAULT_V7_CONFIG["max_orders_per_minute"]

        # Step 4: Execute Buys
        for idx, sig in enumerate(buy_signals):
            try:
                if recent_orders >= max_rate:
                    logger.warning(
                        f"[StrategyV7] Self-throttling: {recent_orders} orders in last 60s. "
                        "Halting buy execution to eliminate runaway loop risk."
                    )
                    for rem_sig in buy_signals[idx:]:
                        rem_sig.is_executed = True
                        rem_sig.executed_at = timezone.now()
                        rem_sig.reason = f"Throttled by V7 rate limiter ({recent_orders}/{max_rate} orders/min)"
                        _persist_sig(rem_sig, ["is_executed", "executed_at", "reason"])
                    break

                is_short_cover = "[SHORT COVER]" in (sig.reason or "") or p.positions.filter(stock=sig.stock, quantity__lt=0).exists()
                is_pyramid = "Pyramid" in (sig.reason or "") or "pyramid" in (sig.reason or "")

                current_active_positions = p.positions.filter(quantity__gt=0).count()
                current_pending_buys = p.trades.filter(
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).count()
                regime_health = self.calculate_regime()
                reg_max = self.custom_max_positions or regime_health.max_positions

                if not is_short_cover and not is_pyramid and (current_active_positions + current_pending_buys) >= reg_max:
                    logger.info(f"[StrategyV7] Reached max capacity ceiling ({reg_max}). Skipping buy for {sig.stock.ticker}.")
                    for rem_sig in buy_signals[idx:]:
                        rem_sig.is_executed = True
                        rem_sig.executed_at = timezone.now()
                        rem_sig.reason = f"Exceeded max capacity ceiling ({reg_max} holdings)"
                        _persist_sig(rem_sig, ["is_executed", "executed_at", "reason"])
                    break

                has_pos = p.positions.filter(stock=sig.stock, quantity__gt=0).exists()
                has_pending = p.trades.filter(
                    stock=sig.stock,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exists()
                inflight_lock_key = f"v7_inflight_{p.id}_{sig.stock.id}"

                if not is_short_cover and ((not is_pyramid and has_pos) or has_pending):
                    logger.info(f"[StrategyV7] Skipping buy for {sig.stock.ticker}: already in-flight or held.")
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    _persist_sig(sig, ["is_executed", "executed_at"])
                    continue

                if not cache.add(inflight_lock_key, True, timeout=60):
                    logger.info(f"[StrategyV7] Skipping buy for {sig.stock.ticker}: in-flight lock held.")
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    _persist_sig(sig, ["is_executed", "executed_at"])
                    continue

                price = sig.limit_price or getattr(sig.stock, "latest_close_price", None) or Decimal("100.00")
                price = Decimal(str(price)) if not isinstance(price, Decimal) else price
                qty = sig.target_quantity or 1

                trade = router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="BUY",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=price,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    stop_loss_price=sig.stop_price,
                    time_in_force="DAY",
                )
                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    bought_trades.append(trade)
                    recent_orders += 1
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    _persist_sig(sig, ["is_executed", "executed_at"])

                    if is_pyramid:
                        pyr_key = f"v7_pyr_{p.id}_{sig.stock.id}"
                        cur_cnt = _safe_cache_get(pyr_key, 0)
                        _safe_cache_set(pyr_key, cur_cnt + 1, timeout=86400 * 30)

                    trade.peak_price = price
                    trade.save(update_fields=["peak_price"])
                else:
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.reason = f"Order not accepted by router (status: {getattr(trade, 'status', 'None')})"
                    _persist_sig(sig, ["is_executed", "executed_at", "reason"])
                    cache.delete(inflight_lock_key)
            except Exception as e:
                logger.error(f"[StrategyV7] Error executing buy for {sig.stock.ticker}: {e}")
                cache.delete(f"v7_inflight_{p.id}_{sig.stock.id}")
                sig.is_executed = True
                sig.executed_at = timezone.now()
                sig.reason = f"Execution error: {e}"
                _persist_sig(sig, ["is_executed", "executed_at", "reason"])

        p.calculate_total_value()
        p.save(update_fields=["total_value", "updated_at"])

        return {
            "success": True,
            "sold_count": len(sold_trades),
            "bought_count": len(bought_trades),
            "sold_trades": sold_trades,
            "bought_trades": bought_trades,
        }

    def execute_v7_cycle(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Runs an end-to-end Strategy V7 cycle with mutex locking and automation logging."""
        p = portfolio or self.portfolio
        if not p:
            return {"success": False, "message": "No portfolio configured for Strategy V7."}

        if calculation_date is None:
            calculation_date = timezone.now().date()

        cycle_lock_key = f"v7_cycle_lock_{p.id}"
        if not _safe_cache_add(cycle_lock_key, True, timeout=180):
            logger.info(f"[StrategyV7] Cycle already in progress for portfolio '{p.name}'. Skipping concurrent execution.")
            return {"success": False, "message": "Cycle already in progress."}

        try:
            router = get_order_router(p)
            try:
                router.evaluate_pending_orders()
            except Exception as pe:
                logger.debug(f"[StrategyV7] Note evaluating pending orders: {pe}")

            buy_signals, sell_signals = self.generate_trading_signals(p, calculation_date)

            for s in buy_signals + sell_signals:
                if not s.id:
                    s.save()

            exec_res = self.execute_v7_rebalance(p, buy_signals, sell_signals)

            regime_health = self.calculate_regime(calculation_date)
            res = {
                "success": exec_res.get("success", True),
                "regime": regime_health.regime,
                "rhi_score": regime_health.rhi_score,
                "message": (
                    f"V7 Cycle complete: {exec_res['sold_count']} sold, "
                    f"{exec_res['bought_count']} bought. Regime: {regime_health.regime} (RHI {regime_health.rhi_score:.1f})."
                ),
                "bought": [t.stock.ticker for t in exec_res.get("bought_trades", [])],
                "sold": [t.stock.ticker for t in exec_res.get("sold_trades", [])],
                "total_executed": exec_res["sold_count"] + exec_res["bought_count"],
            }

            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="SUCCESS" if res["success"] else "ERROR",
                details=f"[StrategyV7 Titan] {res['message']}",
                signals_count=len(buy_signals) + len(sell_signals),
                trades_count=res["total_executed"],
                total_value=p.total_value,
            )

            return res
        finally:
            _safe_cache_delete(cycle_lock_key)

    def run_strategy_cycle(self, calculation_date: Optional[date] = None) -> Dict[str, Any]:
        """Convenience method / alias executing Strategy V7 cycle."""
        return self.execute_v7_cycle(portfolio=self.portfolio, calculation_date=calculation_date)


def get_strategy_v7_engine(
    settings: Optional[SystemSettings] = None,
    portfolio: Optional[Portfolio] = None,
    target_positions: Optional[int] = None,
) -> StrategyV7Engine:
    """Factory function returning configured StrategyV7Engine."""
    return StrategyV7Engine(
        portfolio_or_settings=portfolio or settings,
        settings=settings,
        target_positions=target_positions,
    )


def get_top_candidates(*args, **kwargs) -> List[V7Candidate]:
    """Module-level helper returning top candidates from StrategyV7Engine."""
    return get_strategy_v7_engine().screen_v7_candidates(*args, **kwargs)


def get_top_short_candidates(*args, **kwargs) -> List[Dict[str, Any]]:
    """Module-level helper returning top short candidates from StrategyV7Engine."""
    return get_strategy_v7_engine().screen_v7_short_candidates(*args, **kwargs)

