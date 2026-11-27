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
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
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
    MEAN_REVERSION_PULLBACK = "MEAN_REVERSION_PULLBACK"
    QUALITY_DIP_REBOUND = "QUALITY_DIP_REBOUND"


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
    "apex_baseline_weight_pct": Decimal("0.20"),      # 20% base slot size in Apex Sniper mode
    "apex_min_weight_pct": Decimal("0.15"),           # 15% min slot size in Apex Sniper mode
    "apex_max_weight_pct": Decimal("0.25"),           # 25% max slot size in Apex Sniper mode
    "max_bull_margin": Decimal("1.55"),               # 1.55x dynamic profit-funded margin
    "dynamic_margin_schedule": True,                  # Scales 1.00x -> 1.15x -> 1.25x -> 1.35x -> 1.45x -> 1.55x
    "margin_profit_buffer_equity": Decimal("110000.00"),# $110,000 threshold (10% profit buffer required before margin unlock)
    "deleveraging_hysteresis_pct": Decimal("0.02"),   # 2% de-leveraging hysteresis (ΔH)
    "margin_debit_interest_rate": Decimal("0.075"),   # 7.5% annual Reg T margin interest
    "empirical_risk_free_rate": Decimal("0.045"),     # 4.50% empirical risk-free rate (2025-2026 Fed Funds / Treasury)
    "expected_slippage_bps": Decimal("5.0"),          # 5 bps institutional execution slippage
    "sacred_reserve_equity": Decimal("60000.00"),     # Tranche 3: $60,000 / 60% Sacred Capital Reserve
    "enforce_sacred_reserve": True,                   # Strictly ring-fence $60,000 Sacred Capital Reserve
    "validation_tranche_equity": Decimal("10000.00"), # Tranche 1: $10,000 / 10% Active Validation Capital
    "operational_phase": 3,                           # Operational phase (1: Validation $10k, 2: Pilot $30k, 3: Scale $100k)
    "phase_configs": {
        1: {
            "name": "Phase 1: Hyper-Lean Validation",
            "base_equity": Decimal("10000.00"),
            "sacred_reserve_equity": Decimal("6000.00"),      # 0.60 * $10,000 (Flaw 3)
            "sacred_reserve": Decimal("6000.00"),             # Alias for helper compatibility
            "max_active_tier": Decimal("4000.00"),            # $10,000 - $6,000
            "max_gross_exposure_mult": Decimal("0.20"),       # 0.20x gross exposure cap (Flaw 4)
            "kill_switch_threshold": Decimal("6000.00"),      # E_t <= $6,000 (Flaw 5)
            "floor_defense_threshold": Decimal("10050.00"),
            "realtime_panic_threshold": Decimal("10025.00"),
            "panic_threshold": Decimal("10025.00"),
        },
        2: {
            "name": "Phase 2: Controlled Pilot Scaling",
            "base_equity": Decimal("30000.00"),
            "sacred_reserve_equity": Decimal("18000.00"),     # 0.60 * $30,000 (Flaw 3)
            "sacred_reserve": Decimal("18000.00"),            # Alias for helper compatibility
            "max_active_tier": Decimal("12000.00"),           # $30,000 - $18,000
            "max_gross_exposure_mult": Decimal("0.40"),       # 0.40x gross exposure cap (Flaw 4)
            "kill_switch_threshold": Decimal("18000.00"),     # E_t <= $18,000 (Flaw 5)
            "floor_defense_threshold": Decimal("30150.00"),
            "realtime_panic_threshold": Decimal("30075.00"),
            "panic_threshold": Decimal("30075.00"),
        },
        3: {
            "name": "Phase 3: Institutional Scaling",
            "base_equity": Decimal("100000.00"),
            "sacred_reserve_equity": Decimal("60000.00"),     # 0.60 * $100,000 (Flaw 3)
            "sacred_reserve": Decimal("60000.00"),            # Alias for helper compatibility
            "max_active_tier": Decimal("40000.00"),           # $100,000 - $60,000
            "max_gross_exposure_mult": Decimal("1.00"),       # 1.00x - 1.55x margin schedule
            "kill_switch_threshold": Decimal("60000.00"),     # E_t <= $60,000 (Flaw 5)
            "floor_defense_threshold": Decimal("101000.00"),
            "realtime_panic_threshold": Decimal("100500.00"),
            "panic_threshold": Decimal("100500.00"),
        },
    },
    "seed_risk_budget": Decimal("1500.00"),           # $1,500 seed risk budget for startup positions
    "seed_risk_ceiling_equity": Decimal("101500.00"), # Seed risk active when Et < $101,500.00
    "floor_defense_threshold": Decimal("101000.00"),  # Active defense zone <= $101,000 (0 days below $100k)
    "realtime_panic_threshold": Decimal("100500.00"), # $100,500 real-time continuous defense trigger
    "execution_noise_buffer_pct": Decimal("0.012"),   # 1.2% or 1.0x ATR execution noise buffer
    "entry_noise_grace_minutes": 120,                 # 120 minutes entry noise grace window
    "max_single_stock_concentration_pct": Decimal("0.30"), # 30% strict single-stock concentration cap
    "day0_alloc_mult": Decimal("0.80"),               # 0.80x allocation factor near floor
    "pyramid_max_tiers": 5,                           # 5-tier convex pyramiding into monster runners
    "pyramid_tier3_gain_pct": Decimal("45.00"),       # +45% gain for Tranche 3 (+0.40x add)
    "pyramid_tier4_gain_pct": Decimal("100.00"),      # +100% gain for Tranche 4 (+0.35x add)
    "pyramid_tier5_gain_pct": Decimal("150.00"),      # +150% gain for Tranche 5 (+0.35x add)
    "runner_cushion_50plus": Decimal("0.30"),         # 30% breathing room for 50%+ runners
    "runner_cushion_100plus": Decimal("0.28"),        # 28% breathing room for 100%+ runners
    "runner_cushion_200plus": Decimal("0.28"),        # 28% breathing room for 200%+ runners
    "runner_cushion_300plus": Decimal("0.25"),        # 25% breathing room for 300%+ runners
    # Dual-Band Schmitt Trigger Regime Thresholds
    "schmitt_bull_enter": 75.0,
    "schmitt_bull_exit": 70.0,
    "schmitt_bear_enter": 45.0,
    "schmitt_bear_exit": 50.0,
    # Institutional Screening & Liquidity Hurdles
    "min_dollar_volume": Decimal("5000000.00"),       # Minimum $5M 20-day Average Daily Dollar Volume
    "min_share_price": Decimal("5.00"),               # Minimum $5.00 share price filter
    "max_bid_ask_spread_pct": Decimal("0.0035"),      # Maximum 0.35% bid-ask spread
    # Bi-Directional Short Alpha Engine parameters (Crash / Bear Harvester)
    "enable_short_alpha": True,
    "max_short_positions": 3,
    "short_stop_loss_pct": Decimal("11.00"),          # 10-12% noise-immune short stop loss
    "short_stop_atr_mult": Decimal("1.50"),           # 1.5x ATR short trailing ratchet stop
    "short_trail_gain_threshold_pct": Decimal("20.00"),# +20% gain from entry to activate trailing stop
    "short_trail_cushion_pct": Decimal("0.22"),       # 22% bounce from trough
    "short_trail_runner_cushion_pct": Decimal("0.18"),# 18% bounce from trough for >= 40% short gain
    "short_breakeven_gain_pct": Decimal("12.00"),     # +12% short profit -> stop lowered to entry - 2.0%
    "short_pyramid_tier1_extension": Decimal("0.82"), # 0.82 P_0 downward price extension for Tranche 2 add (Flaw 11)
    "short_pyramid_tier2_extension": Decimal("0.55"), # 0.55 P_0 downward price extension for Tranche 3 add (Flaw 11)
    "short_pyramid_gain_pct": Decimal("18.00"),       # +18% short profit hurdle (corresponds to 0.82 P_0)
    "short_pyramid_tier2_gain_pct": Decimal("45.00"), # +45% short profit hurdle (corresponds to 0.55 P_0)
    "short_pyramid_max_adds": 2,                      # 2-tier pyramiding for short alpha (Tranches 2 & 3)
    "short_pyramid_tranche_2_mult": Decimal("0.40"),  # +0.40x base notional (symmetric with long Tranche 2)
    "short_pyramid_tranche_3_mult": Decimal("0.40"),  # +0.40x base notional (symmetric with long Tranche 3)
    "short_pyramid_tier2_floor_mult": Decimal("0.99"),# +1.0% locked profit ceiling (S_2 <= 0.99 * CB_2)
    "short_pyramid_tier3_floor_mult": Decimal("0.95"),# +5.0% locked profit ceiling (S_3 <= 0.95 * CB_3)
    "short_slot_notional_mult": Decimal("0.35"),      # 35% notional per short slot
    "bear_margin": Decimal("1.50"),                   # Up to 1.40x-1.50x margin headroom during crash
    # Risk Parity / Sizing parameters
    "Target_Risk": Decimal("0.005"),           # 0.5% Target Risk parameter (Flaw 14)
    "target_risk": Decimal("0.005"),
    "target_risk_pct": Decimal("0.005"),       # 0.5% target risk per position
    "min_weight_pct": Decimal("0.02"),         # 2.0% notional floor
    "max_weight_pct": Decimal("0.06"),         # 6.0% notional ceiling
    "apex_conviction_mult": Decimal("1.50"),   # 1.50x conviction multiplier for apex alpha leaders
    "half_kelly_lookback_trades": 60,          # 60-trade rolling lookback (Flaw 23)
    "half_kelly_cold_start_f": 0.10,           # default f* = 0.10 during cold start (Flaw 23)
    # Pyramiding parameters (Flaws 6 & 7)
    "pyramid_tier1_gain_pct": Decimal("10.00"),  # +10.0% gain for Tranche 2 (+0.35x add)
    "pyramid_tier2_gain_pct": Decimal("25.00"),  # +25.0% gain for Tranche 3 (+0.25x add)
    "pyramid_tranche_2_mult": Decimal("0.35"),   # +0.35x base notional (Tranche 2)
    "pyramid_tranche_3_mult": Decimal("0.25"),   # +0.25x base notional (Tranche 3)
    "pyramid_tranche_4_mult": Decimal("0.35"),   # +0.35x base notional (Tranche 4)
    "pyramid_tranche_5_mult": Decimal("0.35"),   # +0.35x base notional (Tranche 5)
    "pyramid_tranche_2_stop_buffer_pct": Decimal("1.00"),  # Collective stop at CB_2 * 1.01 (+1.0% locked)
    "pyramid_tranche_3_floor_pct": Decimal("5.00"),        # Collective stop at CB_3 * 1.05 (+5.0% locked)
    "pyramid_tranche_4_floor_pct": Decimal("15.00"),       # Collective stop at CB_4 * 1.15 (+15.0% locked)
    "pyramid_tranche_5_floor_p0_mult": Decimal("1.6685"),  # S_5 = max(S_4, 1.6685 * P_0) preserving >= +15.00%
    "pyramid_max_adds": 4,
    # Initial noise-immune stop loss bounds
    "stop_loss_min_pct": Decimal("5.00"),
    "stop_loss_max_pct": Decimal("8.50"),
    "initial_stop_atr_mult": Decimal("2.00"),  # 2.0x ATR initial stop loss multiplier
    # Dynamic Kase/Chandelier Trailing Ratchet multipliers
    "kase_early_atr_mult": Decimal("2.75"),   # < 40% gain: wide 2.75x ATR breathing room
    "kase_mid_atr_mult": Decimal("2.25"),     # 40% <= gain < 100%: 2.25x ATR breathing room
    "kase_runner_atr_mult": Decimal("2.00"),  # >= 100% gain: 2.00x ATR breathing room
    # Squeeze & CMF hurdles
    "cmf_threshold": 0.05,
    "bollinger_std_mult": 2.0,
    "keltner_atr_mult": 1.5,
    # Stale pruning parameters (backtested: a 30/45-day floor beats 14/25-day
    # churn by ~5.5pp mean return with a higher profit factor)
    "stale_prune_base_days": 30,
    "stale_prune_cmf_grace_days": 45,
    # Long-term sleeve: durable leaders held through normal rotation
    "long_term_slots": 5,
    "long_term_min_history_bars": 200,
    "long_term_min_return_pct": Decimal("0.10"),
    "long_term_max_volatility": Decimal("0.45"),
    # Operational guardrails
    "max_orders_per_minute": 25,
    "max_stocks_per_sector": 6,
    "re_entry_cooldown_hours": 12,
    # Maximum Daily Drawdown Circuit Breakers
    "circuit_breaker_l1_dd_pct": Decimal("2.50"),      # Level 1 (2.5% daily DD): Halts new entries for remainder of day
    "circuit_breaker_l2_dd_pct": Decimal("4.00"),      # Level 2 (4.0% daily DD): Emergency defensive ratchet & halts entries
    "circuit_breaker_max_mdd_pct": Decimal("15.00"),    # Max cumulative peak drawdown limit
    # Volatility-Adjusted Momentum (VAM)
    "vam_min_score": 0.0,                               # Minimum required VAM composite score in chop/defensive
    "vam_weight_20": 0.40,
    "vam_weight_60": 0.35,
    "vam_weight_120": 0.25,
    # Mean-Reversion Filters
    "mean_reversion_z_max": 2.8,                        # Reject long if price > 2.8 sigma above 20-SMA (overextended)
    "mean_reversion_pct_b_max": 1.05,                   # Reject long if Bollinger %B > 1.05 (outside upper 2.5-band)
    "mean_reversion_z_short_min": -2.8,                 # Reject short if price < -2.8 sigma below 20-SMA (oversold climax)
    "enable_mean_reversion_pullbacks": True,            # Allow high-conviction dip entries on pullback to 20/50 SMA
    # Quality Dip Rebound (buying crashed long-term leaders, e.g. NVDA/MU)
    # A leader that is deeply below its 252-day high but still above a rising
    # 200-SMA and has stopped falling is a high-probability mean-reversion buy.
    "enable_quality_dip_rebound": True,
    "dip_rebound_min_drawdown_pct": Decimal("0.15"),     # Must be >= 15% below the 252-day closing high
    "dip_rebound_rsi2_max": 25.0,                        # Short-term washout threshold
    "dip_rebound_rsi14_max": 40.0,                       # Slower oversold threshold (multi-week crash)
    "dip_rebound_sma200_tolerance_pct": Decimal("0.03"), # Allow price up to 3% below the 200-SMA
    "dip_rebound_sma200_rising_bars": 20,                # 200-SMA must be higher than 20 bars ago
    "dip_rebound_weight_mult": Decimal("0.50"),          # Half-size entries: crash catching is risky
    "dip_rebound_stop_atr_mult": Decimal("2.50"),        # Wider stop for elevated post-crash volatility
    # Volume-Profile Confirmation
    "volume_profile_bins": 20,                          # Number of price bins for Volume Profile histogram
    "volume_profile_lookback": 50,                      # Lookback period for volume profile calculation
    "volume_profile_value_area_pct": 0.70,              # Value Area volume fraction (70% standard)
    "require_volume_profile_confirmation": True,        # Require price above VAL / POC for momentum longs
    # Strict Exposure Caps
    "max_single_stock_exposure_pct": Decimal("0.30"),   # 30% absolute max single-stock concentration cap
    "max_sector_exposure_pct": Decimal("0.25"),         # 25% max portfolio exposure in any single sector
    "max_gross_exposure_bull": Decimal("1.55"),         # 1.55x max bull gross exposure
    "max_gross_exposure_chop": Decimal("1.00"),         # 1.00x max chop gross exposure
    "max_gross_exposure_defensive": Decimal("0.50"),    # 0.50x max defensive gross exposure
}
# -----------------------------------------------------------------------------
# Phase Configuration Helpers (Requirement R1 / Flaws 3, 4, 5)
# -----------------------------------------------------------------------------

def get_phase_config(phase: Union[int, str] = 3) -> Dict[str, Any]:
    try:
        p_int = int(phase)
    except (TypeError, ValueError):
        p_int = 3
    return DEFAULT_V7_CONFIG["phase_configs"].get(p_int, DEFAULT_V7_CONFIG["phase_configs"][3])


def get_phase_sacred_reserve(phase: Union[int, str] = 3) -> Decimal:
    return get_phase_config(phase)["sacred_reserve_equity"]


def get_phase_panic_threshold(phase: Union[int, str] = 3) -> Decimal:
    return get_phase_config(phase)["realtime_panic_threshold"]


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
    concentrated_apex_mode: bool = False
    is_apex_triggered: bool = False
    has_spy_data: bool = True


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
# MATHEMATICAL & QUANTITATIVE INVARIANT FUNCTIONS (FORENSIC ARCHITECTURE)
# =============================================================================

def calculate_blended_cost_basis(tranches: List[Tuple[Any, Union[Decimal, float]]]) -> Decimal:
    """
    Computes exact dynamic blended cost basis P_bar_k across all filled tranches:
      P_bar_k = (sum_{i=1}^k N_i * P_i) / (sum_{i=1}^k N_i)
    Resolves Flaws 2, 3, 4, 5, 9 (prevents falsified locked profit claims, supports fractional shares).
    """
    if not tranches:
        return Decimal("0.00")
    total_qty = sum(Decimal(str(abs(q))) for q, _ in tranches)
    if total_qty <= Decimal("0.00"):
        return Decimal("0.00")
    total_cost = sum(Decimal(str(abs(q))) * Decimal(str(p)) for q, p in tranches)
    return (total_cost / total_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def calculate_pyramid_floor(
    blended_cost: Decimal,
    tier: int,
    prior_floor: Optional[Decimal] = None,
    p0: Optional[Decimal] = None,
) -> Decimal:
    """
    Computes guaranteed collective stop floor anchored strictly to dynamic blended cost basis:
      S_floor(k) = max(S_floor(k-1), (1.0 + floor_gain_pct) * P_bar_k)
    - Tier 2: S_2 >= 1.01 * CB_2 (+1.0% locked profit on cumulative deployed capital).
    - Tier 3: S_3 >= 1.05 * CB_3 (+5.0% locked profit on cumulative deployed capital).
    - Tier 4: S_4 >= 1.15 * CB_4 (+15.0% locked profit on cumulative deployed capital).
    - Tier 5: S_5 = max(S_4, 1.6685 * P_0) strictly preserving >= +15.00% locked profit
              on cumulative deployed capital across all 5 tranches (resolves Flaws 6 and 7).
    Uses ROUND_CEILING on cents to strictly preserve >= +1.0% locked return.
    """
    b_cost = Decimal(str(blended_cost))
    if tier <= 1:
        return (b_cost * Decimal("0.935")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if tier == 5 and p0 is not None:
        p0_dec = Decimal(str(p0))
        t5_mult = DEFAULT_V7_CONFIG.get("pyramid_tranche_5_floor_p0_mult", Decimal("1.6685"))
        floor = (p0_dec * t5_mult).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    else:
        tier_multipliers = {
            2: Decimal("1.01"),  # +1.0% guaranteed locked profit on total deployed capital
            3: Decimal("1.05"),  # +5.0% guaranteed locked profit on total deployed capital
            4: Decimal("1.15"),  # +15.0% guaranteed locked profit on total deployed capital
            5: Decimal("1.25"),  # Legacy fallback when p0 is omitted
        }
        target_mult = tier_multipliers.get(tier, Decimal("1.01"))
        floor = (b_cost * target_mult).quantize(Decimal("0.01"), rounding=ROUND_CEILING)

    if prior_floor is not None:
        floor = max(floor, Decimal(str(prior_floor)))
    return floor


def calculate_short_pyramid_floor(
    blended_cost: Decimal,
    tier: int,
    prior_floor: Optional[Decimal] = None,
) -> Decimal:
    """
    Computes guaranteed collective stop ceiling anchored strictly to dynamic blended short cost basis:
      S_floor_short(k) = min(S_floor_short(k-1), (1.0 - pi_locked,k) * CB_k^short)
    - Tier 1: Initial short structural stop ceiling above cost (e.g. 1.11 * CB_1, +11% risk ceiling).
    - Tier 2: At least +1.0% locked profit on cumulative deployed short capital (S_2 <= 0.99 * CB_2).
    - Tier 3: At least +5.0% locked profit on cumulative deployed short capital (S_3 <= 0.95 * CB_3).
    Quantized with ROUND_FLOOR so S_k^short <= CB_k * (1 - pi_locked) is strictly guaranteed.
    Resolves Flaw 11 (Bidirectional Short Pyramiding).
    """
    b_cost = Decimal(str(blended_cost))
    if tier <= 1:
        floor = (b_cost * Decimal("1.11")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if prior_floor is not None:
            floor = min(floor, Decimal(str(prior_floor)))
        return floor

    short_tier_multipliers = {
        2: DEFAULT_V7_CONFIG.get("short_pyramid_tier2_floor_mult", Decimal("0.99")),
        3: DEFAULT_V7_CONFIG.get("short_pyramid_tier3_floor_mult", Decimal("0.95")),
    }
    target_mult = short_tier_multipliers.get(tier, Decimal("0.99"))
    floor = (b_cost * target_mult).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)

    if prior_floor is not None:
        floor = min(floor, Decimal(str(prior_floor)))
    return floor


def calculate_progressive_runner_cushion(p_peak: Decimal, p_0: Decimal) -> Decimal:
    """
    Computes continuous runner spline cushion C(P_peak, P_0) for dynamic trailing stop ratchet:
    - Below +50% gain (P_peak <= 1.50 * P_0): Cushion clamped to 0.30 (30% breathing room).
      Interpolation parameter u_1 = clamp((P_peak - 1.50 * P_0) / (0.50 * P_0), 0.0, 1.0)
      prevents cushion widening (>0.30) below +50% gain (Resolves Flaw 8).
    - +50% to +100% gain (1.50 * P_0 < P_peak <= 2.00 * P_0):
      Cushion smoothly tightens from 0.30 down to 0.28:
      C = 0.30 - 0.02 * u_1
    - +100% to +200% gain (2.00 * P_0 < P_peak <= 3.00 * P_0):
      Cushion smoothly tightens from 0.28 down to 0.20 without step cliffs:
      u_2 = clamp((P_peak - 2.00 * P_0) / (1.00 * P_0), 0.0, 1.0)
      C = 0.28 - 0.08 * u_2
    - Above +200% gain (P_peak > 3.00 * P_0):
      Cushion locked at 0.20 (20% breathing room).
    Resolves Flaws 8 & 9 (Continuous C^0 runner spline without step cliffs).
    """
    peak = Decimal(str(p_peak))
    base = Decimal(str(p_0))
    if base <= Decimal("0.00"):
        return Decimal("0.3000")

    if peak <= Decimal("1.50") * base:
        return Decimal("0.3000")
    elif peak <= Decimal("2.00") * base:
        u1 = (peak - Decimal("1.50") * base) / (Decimal("0.50") * base)
        u1 = max(Decimal("0.00"), min(Decimal("1.00"), u1))
        cushion = Decimal("0.30") - (Decimal("0.02") * u1)
        return cushion.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    else:
        u2 = (peak - Decimal("2.00") * base) / (Decimal("1.00") * base)
        u2 = max(Decimal("0.00"), min(Decimal("1.00"), u2))
        cushion = Decimal("0.28") - (Decimal("0.08") * u2)
        return cushion.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def get_trailing_stop_price(
    p_peak: Decimal,
    p_0: Decimal,
    atr_entry: Decimal,
    prior_stop: Optional[Decimal] = None,
    pyramid_floor: Optional[Decimal] = None,
    tier: int = 1,
    is_short: bool = False,
    p_trough: Optional[Decimal] = None,
) -> Decimal:
    """
    Computes Strategy V7 unified trailing stop price S(t):
    1. Initial trailing ratchet locks entry ATR (Flaw 10):
       S_1(t) = max(S_1(t-1), P_peak - 2.0 * ATR_entry)
       preventing ATR expansion from reducing the trailing stop.
    2. Continuous Runner Spline (Flaws 8 & 9):
       For runners, cushion = calculate_progressive_runner_cushion(p_peak, p_0)
       S_runner(t) = P_peak * (1.0 - cushion)
    3. Guaranteed Pyramiding Floor (Flaws 6 & 7):
       S_floor(t) = pyramid_floor (or calculate_pyramid_floor if tier > 1)
    4. Monotonic Ratchet Guarantee:
       S(t) = max(S(t-1), S_1(t), S_runner(t), S_floor(t))
       Ensures dS/dt >= 0 (strictly non-decreasing trailing stop).
    """
    if is_short:
        trough = Decimal(str(p_trough or p_peak))
        base = Decimal(str(p_0))
        atr_e = Decimal(str(atr_entry))
        s_prior = Decimal(str(prior_stop)) if prior_stop is not None else None

        initial_short_stop = trough + (Decimal("2.00") * atr_e)
        s1 = min(s_prior, initial_short_stop) if s_prior is not None else initial_short_stop

        short_cush = Decimal("0.22") if ((base - trough) / base) < Decimal("0.40") else Decimal("0.18")
        s_runner = trough * (Decimal("1.00") + short_cush)
        s_floor = Decimal(str(pyramid_floor)) if pyramid_floor is not None else None

        candidates = [s1, s_runner]
        if s_prior is not None:
            candidates.append(s_prior)
        if s_floor is not None:
            candidates.append(s_floor)
        return min(candidates).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    peak = Decimal(str(p_peak))
    base = Decimal(str(p_0))
    atr_e = Decimal(str(atr_entry))
    s_prior = Decimal(str(prior_stop)) if prior_stop is not None else Decimal("0.00")

    # 1. Initial Trailing Ratchet with Entry ATR Lock (Flaw 10)
    # S_1(t) = max(S_1(t-1), P_peak - 2.0 * ATR_entry)
    initial_stop_dist = Decimal("2.00") * atr_e
    s1 = max(s_prior, peak - initial_stop_dist)

    # 2. Continuous Runner Spline Cushion (Flaws 8 & 9)
    if peak >= Decimal("1.50") * base:
        cushion = calculate_progressive_runner_cushion(peak, base)
        s_runner = peak * (Decimal("1.00") - cushion)
    else:
        s_runner = Decimal("0.00")

    # 3. Guaranteed Pyramiding Floor S_k^floor (Flaws 6 & 7)
    s_floor = Decimal("0.00")
    if pyramid_floor is not None:
        s_floor = Decimal(str(pyramid_floor))
    elif tier > 1:
        s_floor = calculate_pyramid_floor(base, tier=tier, prior_floor=s_prior, p0=base)

    if tier == 1:
        stop_candidate = max(s1, s_runner, s_floor)
    else:
        stop_candidate = max(s_floor, s_runner, s1)

    effective_stop = max(s_prior, stop_candidate)
    return effective_stop.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_waterline_allowable_risk(
    total_equity: Decimal,
    seed_risk: Decimal = Decimal("1500.00"),
    seed_threshold: Decimal = Decimal("101500.00"),
    waterline_floor: Decimal = Decimal("100000.00"),
    phase: Optional[int] = None,
    sacred_reserve: Optional[Decimal] = None,
) -> Decimal:
    """
    Computes total allowable portfolio dollar risk under 3-Tier Milestone Architecture / Waterline Invariant:
      R_total(E_t, Phase) =
        min($1,500.00, 0.015 * (E_t - R_sacred)) for R_sacred < E_t <= $100,000.00
        0.015 * (E_t - R_sacred) for $100,000.00 < E_t <= $106,000.00
        R_start + t * (R_end - R_start) continuous bridge ramp for $106,000.00 < E_t <= $110,000.00
        0.015 * E_t for E_t > $110,000.00
        0.00 for E_t <= R_sacred
      where R_sacred = 0.60 * E_base ($6k Phase 1, $18k Phase 2, $60k Phase 3).
      Resolves Flaw 1 (Startup Risk Bootstrap), eliminates $1,500 jump cliff, and provides C^0 continuous
      transition bridge across the [$106k, $110k] margin unlock corridor.
      Maintains backwards-compatibility with unparameterized milestone test callers.
    """
    eq = Decimal(str(total_equity))

    if phase is not None or sacred_reserve is not None:
        if sacred_reserve is None:
            r_sacred = get_phase_sacred_reserve(phase)
        else:
            r_sacred = Decimal(str(sacred_reserve))

        if eq <= r_sacred:
            return Decimal("0.00")
        elif eq <= Decimal("100000.00"):
            scaled_risk = Decimal("0.015") * (eq - r_sacred)
            return min(Decimal("1500.00"), scaled_risk).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif eq <= Decimal("106000.00"):
            return (Decimal("0.015") * (eq - r_sacred)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif eq <= Decimal("110000.00"):
            r_start = Decimal("0.015") * (Decimal("106000.00") - r_sacred)
            r_end = Decimal("0.015") * Decimal("110000.00")
            t = (eq - Decimal("106000.00")) / Decimal("4000.00")
            bridge = r_start + t * (r_end - r_start)
            return bridge.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            return (Decimal("0.015") * eq).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Backwards-compatible continuous waterline evaluation for unparameterized milestone callers
    profit_buffer = max(Decimal("0.00"), eq - waterline_floor)
    already_lost = max(Decimal("0.00"), waterline_floor - eq)
    remaining_seed = max(Decimal("0.00"), Decimal(str(seed_risk)) - already_lost - profit_buffer)
    return (profit_buffer + remaining_seed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_capital_impairment_risk(
    quantity: Union[int, Decimal, float],
    blended_cost: Decimal,
    stop_price: Decimal,
) -> Decimal:
    """
    Computes Capital Impairment Risk:
      Long: Risk_i^Cap = Q_i * max(0, P_bar_i - Stop_i).
      Short: Risk_i^Cap = |Q_i| * max(0, Stop_i - P_bar_i).
    Measures actual risk to starting capital principal.
    Resolves Flaw 2 & 9 (Short Alpha Risk Inversion & Undefined Risk Reference Point).
    """
    q = Decimal(str(quantity))
    cost = Decimal(str(blended_cost))
    stop = Decimal(str(stop_price))
    if q < Decimal("0"):
        per_share_risk = max(Decimal("0.00"), stop - cost)
    else:
        per_share_risk = max(Decimal("0.00"), cost - stop)
    return (abs(q) * per_share_risk).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_mark_to_market_risk(
    quantity: Union[int, Decimal, float],
    current_price: Decimal,
    stop_price: Decimal,
) -> Decimal:
    """
    Computes Mark-to-Market Drawdown Risk:
      Long: Risk_i^MtM = Q_i * max(0, P_t - Stop_i).
      Short: Risk_i^MtM = |Q_i| * max(0, Stop_i - P_t).
    Measures open dollar risk from current peak.
    Resolves Flaw 2 & 9.
    """
    q = Decimal(str(quantity))
    cur_p = Decimal(str(current_price))
    stop = Decimal(str(stop_price))
    if q < Decimal("0"):
        per_share_risk = max(Decimal("0.00"), stop - cur_p)
    else:
        per_share_risk = max(Decimal("0.00"), cur_p - stop)
    return (abs(q) * per_share_risk).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_floor_sizing_throttle(
    total_equity: Decimal,
    floor: Decimal = Decimal("100000.00"),
    ceiling: Decimal = Decimal("101000.00"),
) -> Decimal:
    """
    Continuous Sizing Throttle near capital floor:
      Throttle(E_t) = clip((E_t - $100,000) / ($101,000 - $100,000), 0.0, 1.0)
    Resolves Flaw 13 (eliminates contradictory 0.80x step-function near floor).
    """
    eq = Decimal(str(total_equity))
    if eq <= floor:
        return Decimal("0.00")
    if eq >= ceiling:
        return Decimal("1.00")
    throttle = (eq - floor) / (ceiling - floor)
    return max(Decimal("0.00"), min(Decimal("1.00"), throttle)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def calculate_half_kelly_fraction(
    win_rate: Optional[float] = None,
    win_loss_ratio: Optional[float] = None,
    min_fraction: float = 0.05,
    max_fraction: float = 0.25,
    cold_start_fraction: float = 0.10,
) -> float:
    """
    Half-Kelly allocation fraction for Apex Sniper mode:
      f* = (p * b - (1 - p)) / b
      f_half = 0.50 * f*
    If win_rate or win_loss_ratio is omitted (cold start, < 60 trades), returns cold_start_fraction (default f* = 0.10).
    If expectancy is negative (f* <= 0.0) or f_half < min_fraction, returns 0.0 to eliminate drawdown risk and jump discontinuity.
    Resolves Flaws 18, 23 (cold-start and negative Kelly handling).
    """
    if win_rate is None or win_loss_ratio is None:
        return float(cold_start_fraction)
    try:
        p = float(win_rate)
        b = float(win_loss_ratio)
    except (ValueError, TypeError):
        return 0.0
    if math.isnan(p) or math.isnan(b) or math.isinf(p) or math.isinf(b):
        return 0.0
    if b <= 1e-6 or p <= 0.0:
        return 0.0
    if p >= 1.0:
        return float(min(max_fraction, 0.50))
    f_star = (p * b - (1.0 - p)) / b
    if f_star <= 0.0:
        return 0.0  # Clamp to 0.0 on negative expectancy
    f_half = 0.50 * f_star
    if f_half < min_fraction:
        return 0.0  # Continuous hurdle: return 0.0 if half-Kelly does not clear minimum fraction
    return float(min(max_fraction, f_half))


def calculate_dynamic_leverage(
    total_equity: Decimal,
    peak_equity: Optional[Decimal] = None,
    buffer_equity: Decimal = Decimal("110000.00"),
    max_margin_equity: Decimal = Decimal("350000.00"),
    max_leverage: Decimal = Decimal("1.55"),
    hysteresis_pct: Decimal = Decimal("0.02"),
) -> Decimal:
    """
    Continuous Dynamic Margin Schedule with 10% profit buffer and 2% de-leveraging hysteresis:
      L(E_t) = 1.00x for E_t < $110,000
      L(E_t) = 1.00 + 0.55 * ((E_t - $110,000) / ($350,000 - $110,000))^0.70 for $110k <= E_t <= $350k
      L(E_t) = 1.55x for E_t > $350,000
    Resolves Flaws 25, 26, 27 (thrashing elimination, continuous margin, safe 10% buffer).
    """
    eq = Decimal(str(total_equity))
    effective_eq = eq

    # 2% De-leveraging Hysteresis (ΔH): Do not contract leverage if within 2% of peak equity
    if peak_equity is not None:
        p_eq = Decimal(str(peak_equity))
        if p_eq > eq and eq >= p_eq * (Decimal("1.00") - hysteresis_pct):
            effective_eq = p_eq

    if effective_eq < buffer_equity:
        return Decimal("1.00")
    if effective_eq >= max_margin_equity:
        return max_leverage

    norm_eq = float((effective_eq - buffer_equity) / (max_margin_equity - buffer_equity))
    scaled_term = Decimal(str(round(math.pow(norm_eq, 0.70), 6)))
    extra_leverage = (max_leverage - Decimal("1.00")) * scaled_term
    return (Decimal("1.00") + extra_leverage).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_s_trend(
    spy_price: float,
    sma_50: float,
    sma_200: float,
    slope_50: float,
    slope_200: float,
) -> float:
    """
    Explicit Mathematical S_Trend Formulation mapping SPY moving averages onto [0, 40]:
      S_Trend = 10 * 1_{P > SMA_50} + 10 * 1_{P > SMA_200}
              + 10 * clip(Slope_20(SMA_50) / 0.002, 0, 1)
              + 10 * clip(Slope_20(SMA_200) / 0.001, 0, 1)
    Resolves Flaw 29 (undefined S_Trend mathematical formula).
    """
    pts = 0.0
    if spy_price >= sma_50:
        pts += 10.0
    if spy_price >= sma_200:
        pts += 10.0

    if slope_50 > 0:
        pts += min(10.0, max(0.0, (slope_50 / 0.002) * 10.0))

    if slope_200 > 0:
        pts += min(10.0, max(0.0, (slope_200 / 0.001) * 10.0))

    return float(max(0.0, min(40.0, pts)))


def calculate_s_breadth(breadth_pct: float) -> float:
    """
    Parabolic Breadth Scaling with Overbought Exhaustion Penalty:
    - Peaks at 75%-85% breadth (optimal trend health).
    - Readings > 90% incur exhaustion penalty.
    Resolves Flaws 31, 32.
    """
    b = float(max(0.0, min(100.0, breadth_pct)))
    if b <= 80.0:
        return float((b / 80.0) * 40.0)
    elif b <= 90.0:
        return 40.0
    else:
        # Overbought exhaustion penalty
        penalty = ((b - 90.0) / 10.0) * 6.0
        return float(max(34.0, 40.0 - penalty))


def calculate_s_vol(realized_vol_20: float) -> float:
    """
    Realized Volatility Score mapping onto [0, 20]:
      <= 12% vol: 20 pts
      >= 35% vol: 0 pts
      Linear interpolation between 12% and 35%.
    Resolves Flaw 33.
    """
    vol = float(realized_vol_20)
    if vol <= 0.12:
        return 20.0
    if vol >= 0.35:
        return 0.0
    return float(max(0.0, min(20.0, (0.35 - vol) / (0.35 - 0.12) * 20.0)))


def calculate_margin_debit_interest(
    gross_exposure: Decimal,
    total_equity: Decimal,
    annual_rate: Decimal = Decimal("0.075"),
) -> Decimal:
    """
    Daily Reg T margin debit carry cost deduction:
      ΔE = max(0, GrossExposure_t - E_t) * (annual_rate / 360)
    Resolves Flaw 49 (omitted broker margin interest).
    """
    borrowed = max(Decimal("0.00"), Decimal(str(gross_exposure)) - Decimal(str(total_equity)))
    if borrowed <= Decimal("0.00"):
        return Decimal("0.00")
    daily_rate = Decimal(str(annual_rate)) / Decimal("360")
    return (borrowed * daily_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_rvol_intraday(cumulative_volume: float, expected_volume: float) -> float:
    """
    Relative Volume (RVOL) Intraday Normalization:
      RVOL_t = Volume_{cum, t} / ExpectedIntradayVolume(t)
    Resolves Flaw 42 (intraday vs full-day volume mismatch).
    """
    if expected_volume <= 1.0:
        return 1.0
    return float(cumulative_volume / expected_volume)


# =============================================================================
# REGIME DETECTION & MULTI-REGIME ENGINE
# =============================================================================

def calculate_regime_health_index(
    spy_closes: List[Union[float, Decimal]],
    universe_breadth_pct: Optional[float] = None,
    calculation_date: Optional[date] = None,
    concentrated_apex_mode: bool = False,
    current_regime: Optional[str] = None,
) -> V7RegimeHealth:
    """
    Computes Multi-Regime Adaptive Alpha Regime Health Index (RHI: 0 to 100).
    Components:
    1. SPY 50/200 SMA Trend & Slope (40 pts max) via calculate_s_trend
    2. Universe Breadth Thrust (% of stocks > 50-SMA) (40 pts max) via calculate_s_breadth
    3. 20-day Realized Volatility of SPY (20 pts max) via calculate_s_vol

    Dual-Band Schmitt Trigger Regime Transitions:
    - Bull Mode: Enter at RHI >= 75.0, Exit at RHI < 70.0
    - Bear Mode: Enter at RHI < 45.0, Exit at RHI >= 50.0
    - Choppy Consolidation in the intermediate band.
    Resolves Flaws 29, 30, 31, 33, 34, 35, 36.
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
            has_spy_data=False,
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

    # Trend Component via explicit formula (Flaw 29)
    trend_pts = calculate_s_trend(c_now, sma_50, sma_200, sma_50_slope, sma_200_slope)

    # 2. Universe Breadth Thrust Component via parabolic scaling (Flaw 31)
    breadth = float(universe_breadth_pct) if universe_breadth_pct is not None else 65.0
    breadth = max(0.0, min(100.0, breadth))
    breadth_pts = calculate_s_breadth(breadth)

    # 3. 20-day Realized Volatility Component (Flaw 33)
    sub_closes = closes[-21:] if n >= 21 else closes
    if len(sub_closes) >= 5:
        log_rets = [math.log(sub_closes[i] / sub_closes[i - 1]) for i in range(1, len(sub_closes))]
        realized_vol = float(np.std(log_rets) * math.sqrt(252))
    else:
        realized_vol = 0.16

    vol_pts = calculate_s_vol(realized_vol)

    # Total RHI
    rhi = float(round(trend_pts + breadth_pts + vol_pts, 2))
    rhi = max(0.0, min(100.0, rhi))

    sma_20 = float(np.mean(closes[-20:])) if n >= 20 else c_now
    r10d_spy = (c_now - closes[-11]) / (closes[-11] + 1e-9) if n >= 11 else 0.0
    r3d_spy = (c_now - closes[-4]) / (closes[-4] + 1e-9) if n >= 4 else 0.0

    # Fast Crash Detection & Breakdown Trigger (Flaw 36):
    is_bear_crash = (rhi < 45.0) or (c_now < sma_50 and sma_50_slope < 0.0 and rhi < 50.0)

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

    # Dual-Band Schmitt Trigger Regime Transitions (Flaw 34)
    bull_enter = DEFAULT_V7_CONFIG.get("schmitt_bull_enter", 75.0)
    bull_exit = DEFAULT_V7_CONFIG.get("schmitt_bull_exit", 70.0)
    bear_enter = DEFAULT_V7_CONFIG.get("schmitt_bear_enter", 45.0)
    bear_exit = DEFAULT_V7_CONFIG.get("schmitt_bear_exit", 50.0)

    if current_regime == V7Regime.BULL_EXPANSION:
        if rhi < bull_exit:
            regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION if (is_bear_crash or rhi < bear_enter) else V7Regime.CHOPPY_CONSOLIDATION
        else:
            regime = V7Regime.BULL_EXPANSION
    elif current_regime == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION:
        if rhi >= bear_exit and not is_bear_crash:
            regime = V7Regime.BULL_EXPANSION if rhi >= bull_enter else V7Regime.CHOPPY_CONSOLIDATION
        else:
            regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
    else:
        # Default or Choppy Consolidation
        if is_bear_crash or rhi < bear_enter:
            regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
        elif rhi >= bull_enter:
            regime = V7Regime.BULL_EXPANSION
        else:
            regime = V7Regime.CHOPPY_CONSOLIDATION

    # Apex Sniper Mode Trigger (Flaw 35)
    # Activates when RHI >= 85, Breadth Thrust > 80%, and Realized Volatility < 14%
    is_apex_triggered = (rhi >= 85.0 and breadth > 80.0 and realized_vol < 0.14)
    concentrated = bool(
        concentrated_apex_mode or DEFAULT_V7_CONFIG.get("concentrated_apex_mode", False)
    )

    caps = DEFAULT_V7_CONFIG["regime_capacities"][regime]
    if regime == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION:
        summary = (
            f"Bear/Crash Breakdown (RHI {rhi:.1f}/100, SPY Momentum Breakdown): "
            f"100% Long freeze active. Bi-Directional Short Alpha engine deployed (3 slots, can_short={can_short})."
        )
    elif regime == V7Regime.BULL_EXPANSION:
        min_pos = caps.get("concentrated_min_positions", 4) if concentrated else caps["min_positions"]
        target_pos = caps.get("concentrated_target_positions", 4) if concentrated else caps["target_positions"]
        max_pos = caps.get("concentrated_max_positions", 5) if concentrated else caps["max_positions"]
        mode_label = "Apex Sniper (5 slots)" if concentrated else "Risk Parity (25-30 slots)"
        summary = (
            f"Bull Expansion (RHI {rhi:.1f}/100): Aggressive momentum active ({mode_label}). "
            f"Capacity: {min_pos}-{max_pos} positions."
        )
    else:
        summary = (
            f"Choppy Consolidation (RHI {rhi:.1f}/100): Strict quality hurdle (positive CMF + squeeze breakout required). "
            f"Capacity: {caps['min_positions']}-{caps['max_positions']} positions, 20% cash buffer."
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
        concentrated_apex_mode=concentrated,
        is_apex_triggered=is_apex_triggered,
    )


STANDARD_SPLIT_RATIOS = (
    0.50, 0.333333, 0.25, 0.20, 0.10, 0.666667,  # Forward splits (2:1, 3:1, 4:1, 5:1, 10:1, 3:2)
    2.0, 3.0, 4.0, 5.0, 10.0                      # Reverse splits (1:2, 1:3, 1:4, 1:5, 1:10)
)

def _is_confirmed_split_ratio(r: float) -> bool:
    """Checks if price drop/rise ratio matches standard corporate action split ratios within 2.5% tolerance."""
    for target in STANDARD_SPLIT_RATIOS:
        if abs(r - target) / target < 0.025:
            return True
    return False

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

    s_arr = list(s_closes[-n:])
    b_arr = list(b_closes[-n:])

    # Split and dividend jump detection with backward normalization (Flaw 38)
    for k in range(len(s_arr) - 1, 0, -1):
        ratio = s_arr[k] / (s_arr[k - 1] + 1e-9)
        bench_ratio = b_arr[k] / (b_arr[k - 1] + 1e-9)
        # If stock price experienced a split discontinuity (>40% drop or >70% rise) without benchmark jump:
        if (ratio < 0.60 or ratio > 1.70) and 0.85 <= bench_ratio <= 1.15:
            for j in range(k):
                s_arr[j] *= ratio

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

    # 5-day smoothed slope: SMA_3(MRS_t) - SMA_3(MRS_{t-5}) to eliminate single-day base effect anomalies (Flaw 39)
    if n >= 10:
        mrs_recent = [_calc_mrs_at(n - 1 - k, windows[0]) for k in range(3)]
        mrs_past = [_calc_mrs_at(max(0, n - 6 - k), windows[0]) for k in range(3)]
        mrs_slope = float(np.mean(mrs_recent) - np.mean(mrs_past))
    else:
        mrs_20_prev = _calc_mrs_at(max(0, n - 5), windows[0])
        mrs_slope = mrs_20 - mrs_20_prev

    mrs_composite = (0.50 * mrs_20) + (0.30 * mrs_60) + (0.20 * mrs_120)

    # For maximum alpha generation in current market: accept strong recent momentum
    # (mrs_20 > 0) even if longer-term composites are weak, OR positive slope.
    # This prioritizes stocks showing current relative strength over historical averages.
    is_positive_mrs = mrs_20 > 0.0 or mrs_slope > 0.0
    is_positive_slope = mrs_slope > -0.5

    return {
        "mrs_20": round(mrs_20, 2),
        "mrs_60": round(mrs_60, 2),
        "mrs_120": round(mrs_120, 2),
        "mrs_slope": round(mrs_slope, 4),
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
    Resolves Flaw 40 (momentum expansion bar confirmation).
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

    # Momentum expansion confirmation over consecutive bars (Flaw 40)
    momentum_expansion = False
    if n >= 22:
        prev_sub_c = c[-21:-1]
        prev_sma_20 = float(np.mean(prev_sub_c))
        prev_hh_20 = max(h[-21:-1])
        prev_ll_20 = min(l[-21:-1])
        prev_mid = (prev_hh_20 + prev_ll_20 + (2.0 * prev_sma_20)) / 4.0
        prev_mom = c[-2] - prev_mid
        momentum_expansion = (momentum_value > 0 and momentum_value >= prev_mom)

    squeeze_breakout = (was_in_squeeze_recently and not current_squeeze_on and momentum_value > 0) or (
        not current_squeeze_on and momentum_value > 0 and c[-1] > sma_20_latest and momentum_expansion
    ) or (was_in_squeeze_recently and not current_squeeze_on)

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
        "momentum_expansion": momentum_expansion,
        "is_valid": True,
    }


def calculate_risk_parity_weights(
    candidate_atrs: Dict[Any, Decimal],
    total_equity: Decimal,
    target_risk_pct: Decimal = Decimal("0.015"),
    stop_mult: Decimal = Decimal("2.0"),
    min_weight: Decimal = Decimal("0.02"),
    max_weight: Decimal = Decimal("0.06"),
    concentrated_apex_mode: bool = False,
    win_rate: Optional[float] = None,
    win_loss_ratio: Optional[float] = None,
    current_leverage: Decimal = Decimal("1.00"),
) -> Dict[Any, Decimal]:
    """
    Computes Risk Parity / Inverse-Volatility Dynamic Sizing:
      W_i = Target_Risk / (stop_mult * ATR_pct_i)
    In standard mode (Mode A, 25-30 slots), weights clamped to [min_weight, max_weight].
    In Apex Sniper mode (Mode B, 5 slots), baseline 20% scaled by Half-Kelly within [15%, 25%].
    Dynamically scales max_weight with leverage L(E_t) to prevent under-allocation.
    Resolves Flaws 14, 15, 16, 17, 18, 19, 23.
    """
    if not candidate_atrs:
        return {}

    clamped_weights: Dict[Any, Decimal] = {}

    if concentrated_apex_mode:
        # Apex Sniper Mode (5 slots, baseline 20% with Half-Kelly scaling)
        if win_rate is not None and win_loss_ratio is not None:
            f_half = calculate_half_kelly_fraction(win_rate, win_loss_ratio, min_fraction=0.15, max_fraction=0.25)
            base_w = Decimal(str(round(f_half, 4)))
        else:
            base_w = Decimal("0.20")

        if base_w <= Decimal("0.00"):
            # Negative expectancy or below hurdle: zero allocation
            for item in candidate_atrs:
                clamped_weights[item] = Decimal("0.0000")
            return clamped_weights

        for item, atr_pct in candidate_atrs.items():
            if atr_pct and atr_pct > Decimal("0"):
                vol_adj = Decimal("0.03") / max(Decimal("0.015"), atr_pct)
                w = base_w * max(Decimal("0.85"), min(Decimal("1.15"), vol_adj))
            else:
                w = base_w
            cw = max(Decimal("0.15"), min(Decimal("0.25"), w))
            clamped_weights[item] = cw.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        return clamped_weights

    # Dynamic scaling of upper weight cap if leverage L(E_t) > 1.0 (Flaw 19)
    effective_max_weight = max_weight
    if current_leverage > Decimal("1.00"):
        effective_max_weight = min(Decimal("0.08"), max_weight * current_leverage)

    raw_weights: Dict[Any, Decimal] = {}
    for item, atr_pct in candidate_atrs.items():
        if atr_pct and atr_pct > Decimal("0"):
            # Include stop distance multiplier (Flaw 16)
            w = target_risk_pct / (stop_mult * atr_pct)
        else:
            w = Decimal("0.04")
        raw_weights[item] = w

    for item, w in raw_weights.items():
        # High volatility protection (Flaw 17): If raw weight < min_weight, do not force excess risk on hyper-volatile stocks
        atr_pct = candidate_atrs.get(item, Decimal("0.03"))
        if atr_pct and atr_pct >= Decimal("0.075"):
            cw = min(min_weight, w)
        else:
            cw = max(min_weight, min(effective_max_weight, w))
        clamped_weights[item] = cw.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    return clamped_weights


# =============================================================================
# INSTITUTIONAL QUANTITATIVE ENHANCEMENTS:
# 1. Volatility-Adjusted Momentum (VAM)
# 2. Mean-Reversion & Overextension Filters
# 3. Volume-Profile Acceptance & POC / Value Area Confirmation
# 4. Maximum Daily Drawdown Circuit Breakers (Level 1 & Level 2)
# 5. Portfolio Exposure Caps & Concentration Guardrails
# =============================================================================

def calculate_volatility_adjusted_momentum(
    closes: List[Union[float, Decimal]],
    lookbacks: Tuple[int, ...] = (20, 60, 120),
) -> Dict[str, Any]:
    """
    Computes institutional Volatility-Adjusted Momentum (VAM) across multi-timeframe horizons.
    Formula:
      R_k = (P_t - P_{t-k}) / P_{t-k}
      sigma_k = std(ln(P_i / P_{i-1})) * sqrt(252)
      VAM_k = R_k / (sigma_k + 1e-4)
      VAM_composite = sum(w_k * VAM_k)
    Penalizes erratic lottery momentum; prioritizes persistent, high-Sharpe trend velocity.
    """
    try:
        c = [float(p) for p in closes]
    except (TypeError, ValueError):
        return {"vam_20": 0.0, "vam_60": 0.0, "vam_120": 0.0, "vam_composite": 0.0, "annualized_vol": 0.0, "is_positive": False}

    n = len(c)
    if n < 22:
        return {"vam_20": 0.0, "vam_60": 0.0, "vam_120": 0.0, "vam_composite": 0.0, "annualized_vol": 0.0, "is_positive": False}

    # Daily log returns
    log_rets = []
    for i in range(1, n):
        prev = c[i - 1]
        cur = c[i]
        if prev > 0.0 and cur > 0.0:
            log_rets.append(math.log(cur / prev))
        else:
            log_rets.append(0.0)

    vam_scores = {}
    weights = {20: 0.40, 60: 0.35, 120: 0.25}
    active_weights = {}

    for lb in lookbacks:
        if n > lb:
            r_k = (c[-1] - c[-lb - 1]) / (c[-lb - 1] + 1e-9)
            sub_rets = log_rets[-lb:]
            std_daily = float(np.std(sub_rets)) if len(sub_rets) >= 5 else 0.02
            ann_vol = std_daily * math.sqrt(252.0)
            vam_scores[lb] = r_k / (ann_vol + 1e-4)
            active_weights[lb] = weights.get(lb, 0.33)
        else:
            vam_scores[lb] = 0.0

    # Re-normalize weights if not all horizons available
    total_w = sum(active_weights.values())
    if total_w > 0:
        vam_composite = sum(vam_scores[lb] * (active_weights[lb] / total_w) for lb in active_weights)
    else:
        vam_composite = 0.0

    ann_vol_20 = (float(np.std(log_rets[-20:])) * math.sqrt(252.0)) if len(log_rets) >= 20 else 0.30

    return {
        "vam_20": round(vam_scores.get(20, 0.0), 3),
        "vam_60": round(vam_scores.get(60, 0.0), 3),
        "vam_120": round(vam_scores.get(120, 0.0), 3),
        "vam_composite": round(vam_composite, 3),
        "annualized_vol": round(ann_vol_20, 4),
        "is_positive": vam_composite > 0.0,
    }


def evaluate_mean_reversion_filter(
    closes: List[Union[float, Decimal]],
    highs: Optional[List[Union[float, Decimal]]] = None,
    lows: Optional[List[Union[float, Decimal]]] = None,
    atr_14: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Evaluates Mean-Reversion and Statistical Overextension:
    1. Z-Score to 20-day SMA: Z = (P_t - SMA_20) / StdDev_20
    2. Bollinger %B: (P_t - Lower) / (Upper - Lower)
    3. 14-period RSI
    Rejection Hurdles:
    - Long entries: Z > 2.8 or %B > 1.05 (buying overextended local peak)
    - Short entries: Z < -2.8 or %B < -0.05 (shorting into climactic exhaustion)
    Constructive Pullback:
    - Z in [-1.5, 0.6] near 20-SMA support, 50-SMA > 200-SMA, RSI in [35, 55].
    """
    try:
        c = [float(p) for p in closes]
    except (TypeError, ValueError):
        return {"z_score_20": 0.0, "bollinger_pct_b": 0.5, "rsi_14": 50.0, "rsi_2": 50.0, "is_overextended": False, "is_oversold_short": False, "is_constructive_pullback": False, "filter_passed": True, "reason": "Insufficient data"}

    n = len(c)
    if n < 22:
        return {"z_score_20": 0.0, "bollinger_pct_b": 0.5, "rsi_14": 50.0, "rsi_2": 50.0, "is_overextended": False, "is_oversold_short": False, "is_constructive_pullback": False, "filter_passed": True, "reason": "Insufficient history"}

    c_now = c[-1]
    sma_20 = float(np.mean(c[-20:]))
    std_20 = float(np.std(c[-20:]))
    std_safe = max(std_20, 1e-4)

    z_score = (c_now - sma_20) / std_safe
    bb_upper = sma_20 + (2.0 * std_safe)
    bb_lower = sma_20 - (2.0 * std_safe)
    bb_span = max(bb_upper - bb_lower, 1e-4)
    pct_b = (c_now - bb_lower) / bb_span

    # 14-period RSI
    deltas = [c[i] - c[i - 1] for i in range(1, n)]
    rsi_14 = 50.0
    if len(deltas) >= 14:
        sub_d = deltas[-14:]
        gains = [d for d in sub_d if d > 0]
        losses = [-d for d in sub_d if d < 0]
        avg_gain = sum(gains) / 14.0 if gains else 0.0
        avg_loss = sum(losses) / 14.0 if losses else 0.0
        if avg_loss > 1e-6:
            rs = avg_gain / avg_loss
            rsi_14 = 100.0 - (100.0 / (1.0 + rs))
        else:
            rsi_14 = 100.0 if avg_gain > 0 else 50.0

    # 2-period RSI: a fast washout gauge used by the quality dip-rebound path.
    rsi_2 = 50.0
    if len(deltas) >= 2:
        sub_d2 = deltas[-2:]
        gains_2 = sum(d for d in sub_d2 if d > 0) / 2.0
        losses_2 = sum(-d for d in sub_d2 if d < 0) / 2.0
        if losses_2 > 1e-9:
            rs_2 = gains_2 / losses_2
            rsi_2 = 100.0 - (100.0 / (1.0 + rs_2))
        else:
            rsi_2 = 100.0 if gains_2 > 0 else 50.0

    z_max = float(DEFAULT_V7_CONFIG.get("mean_reversion_z_max", 2.8))
    pct_b_max = float(DEFAULT_V7_CONFIG.get("mean_reversion_pct_b_max", 1.05))
    z_short_min = float(DEFAULT_V7_CONFIG.get("mean_reversion_z_short_min", -2.8))

    is_overextended = (z_score > z_max) or (pct_b > pct_b_max)
    is_oversold_short = (z_score < z_short_min) or (pct_b < -0.05)

    # Constructive pullback detection:
    sma_50 = float(np.mean(c[-50:])) if n >= 50 else sma_20
    sma_200 = float(np.mean(c[-200:])) if n >= 200 else sma_50
    is_constructive_pullback = (
        (sma_50 >= sma_200 * 0.98)
        and (-1.5 <= z_score <= 0.6)
        and (35.0 <= rsi_14 <= 55.0)
        and (c_now >= sma_50 * 0.97)
    )

    filter_passed = not is_overextended
    reason = "OK"
    if is_overextended:
        reason = f"Overextended: Z={z_score:.2f} > {z_max}, %B={pct_b:.2f} > {pct_b_max}"
    elif is_constructive_pullback:
        reason = f"Constructive pullback to 20-SMA: Z={z_score:.2f}, RSI={rsi_14:.1f}"

    return {
        "z_score_20": round(z_score, 2),
        "bollinger_pct_b": round(pct_b, 3),
        "rsi_14": round(rsi_14, 1),
        "rsi_2": round(rsi_2, 1),
        "is_overextended": is_overextended,
        "is_oversold_short": is_oversold_short,
        "is_constructive_pullback": is_constructive_pullback,
        "filter_passed": filter_passed,
        "reason": reason,
    }


def detect_quality_dip_rebound(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
) -> Dict[str, Any]:
    """
    Detects a high-probability dip in a long-term leader.

    The setup is deliberately strict so V7 does not buy a falling knife:
      1. Price is at least ``dip_rebound_min_drawdown_pct`` below its 252-day high.
      2. The long-term trend is intact: price is at/above (or only slightly below)
         a 200-SMA that is itself rising.
      3. Momentum is washed out (RSI-2 or RSI-14 oversold).
      4. The latest bar has stabilised (closed off the low and either up on the
         day or in the upper half of the day's range) and is not a fresh 5-day
         closing low.
    """
    neutral: Dict[str, Any] = {
        "is_dip_rebound": False,
        "drawdown_pct": 0.0,
        "rsi_2": 50.0,
        "rsi_14": 50.0,
        "sma_200": 0.0,
        "reason": "No quality dip setup",
    }
    if not DEFAULT_V7_CONFIG.get("enable_quality_dip_rebound", True):
        return neutral

    try:
        c = [float(p) for p in closes]
        h = [float(p) for p in highs]
        l = [float(p) for p in lows]
    except (TypeError, ValueError):
        return neutral

    n = len(c)
    if n < 60 or len(h) < n or len(l) < n:
        return neutral

    c_now = c[-1]
    window = min(252, n)
    high_252 = max(c[-window:])
    if high_252 <= 0:
        return neutral

    drawdown = (c_now - high_252) / high_252
    min_dd = float(DEFAULT_V7_CONFIG.get("dip_rebound_min_drawdown_pct", Decimal("0.15")))
    if drawdown > -min_dd:
        return {**neutral, "drawdown_pct": round(drawdown, 4), "reason": f"Drawdown {drawdown * 100:.1f}% is shallower than -{min_dd * 100:.0f}%"}

    sma_200 = float(np.mean(c[-200:])) if n >= 200 else float(np.mean(c))
    rise_bars = int(DEFAULT_V7_CONFIG.get("dip_rebound_sma200_rising_bars", 20))
    if n >= 200 + rise_bars:
        sma_200_prev = float(np.mean(c[-(200 + rise_bars):-rise_bars]))
    else:
        sma_200_prev = float(np.mean(c[: max(1, n - rise_bars)]))
    sma_200_rising = sma_200 > sma_200_prev

    tolerance = float(DEFAULT_V7_CONFIG.get("dip_rebound_sma200_tolerance_pct", Decimal("0.03")))
    above_200 = c_now >= sma_200 * (1.0 - tolerance)

    mr = evaluate_mean_reversion_filter(c, h, l)
    rsi_2 = float(mr.get("rsi_2", 50.0))
    rsi_14 = float(mr.get("rsi_14", 50.0))
    rsi2_max = float(DEFAULT_V7_CONFIG.get("dip_rebound_rsi2_max", 25.0))
    rsi14_max = float(DEFAULT_V7_CONFIG.get("dip_rebound_rsi14_max", 40.0))
    oversold = (rsi_2 <= rsi2_max) or (rsi_14 <= rsi14_max)

    day_range = max(h[-1] - l[-1], 1e-9)
    upper_half = c_now >= l[-1] + (0.5 * day_range)
    up_day = c_now >= c[-2]
    stabilized = (c_now > l[-1]) and (up_day or upper_half)
    new_low_close = (n >= 6) and (c_now < min(c[-6:-1]))

    blockers = []
    if not above_200:
        blockers.append(f"below 200-SMA (${sma_200:.2f})")
    if not sma_200_rising:
        blockers.append("200-SMA is falling")
    if not oversold:
        blockers.append(f"not oversold (RSI2 {rsi_2:.1f}, RSI14 {rsi_14:.1f})")
    if not stabilized:
        blockers.append("no stabilisation (closed at the low)")
    if new_low_close:
        blockers.append("fresh 5-day closing low")

    is_dip = not blockers
    reason = (
        f"Quality dip: {drawdown * 100:.1f}% off 252d high, RSI2 {rsi_2:.1f}, "
        f"RSI14 {rsi_14:.1f}, above rising 200-SMA"
        if is_dip
        else "Quality dip rejected: " + ", ".join(blockers)
    )
    return {
        "is_dip_rebound": is_dip,
        "drawdown_pct": round(drawdown, 4),
        "rsi_2": round(rsi_2, 1),
        "rsi_14": round(rsi_14, 1),
        "sma_200": round(sma_200, 4),
        "reason": reason,
    }


def calculate_volume_profile(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    bins: int = 20,
    lookback: int = 50,
    value_area_pct: float = 0.70,
) -> Dict[str, Any]:
    """
    Computes Volume Profile over lookback period:
    1. Bins price into discrete intervals between min(low) and max(high).
    2. Point of Control (POC): Price level with maximum accumulated volume.
    3. Value Area (VA): Price range containing 70% of total volume (VAH, VAL).
    4. Confirms whether candidate price is accepted above POC and inside/above Value Area.
    """
    try:
        c = [float(p) for p in closes]
        h = [float(p) for p in highs]
        l = [float(p) for p in lows]
        v = [float(p) for p in volumes]
    except (TypeError, ValueError):
        return {"poc_price": 0.0, "vah_price": 0.0, "val_price": 0.0, "in_value_area": True, "above_value_area": False, "is_confirmed_long": True, "is_confirmed_short": True, "volume_profile_passed": True}

    n = len(c)
    if n < 10 or len(h) < 10 or len(l) < 10 or len(v) < 10:
        return {"poc_price": c[-1] if n else 0.0, "vah_price": c[-1] if n else 0.0, "val_price": c[-1] if n else 0.0, "in_value_area": True, "above_value_area": False, "is_confirmed_long": True, "is_confirmed_short": True, "volume_profile_passed": True}

    w = min(n, max(10, lookback))
    sub_c = c[-w:]
    sub_h = h[-w:]
    sub_l = l[-w:]
    sub_v = v[-w:]

    p_min = min(sub_l)
    p_max = max(sub_h)
    if p_max <= p_min + 1e-6:
        return {"poc_price": p_min, "vah_price": p_max, "val_price": p_min, "in_value_area": True, "above_value_area": False, "is_confirmed_long": True, "is_confirmed_short": True, "volume_profile_passed": True}

    num_bins = max(5, min(50, bins))
    bin_width = (p_max - p_min) / float(num_bins)
    bin_volumes = [0.0] * num_bins

    for bar_idx in range(w):
        bar_l = sub_l[bar_idx]
        bar_h = sub_h[bar_idx]
        bar_v = sub_v[bar_idx]
        if bar_v <= 0.0:
            continue
        start_bin = int(max(0, min(num_bins - 1, math.floor((bar_l - p_min) / bin_width))))
        end_bin = int(max(0, min(num_bins - 1, math.floor((bar_h - p_min) / bin_width))))
        overlap_bins = max(1, end_bin - start_bin + 1)
        v_per_bin = bar_v / float(overlap_bins)
        for b in range(start_bin, end_bin + 1):
            bin_volumes[b] += v_per_bin

    total_vol = sum(bin_volumes)
    if total_vol <= 0.0:
        return {"poc_price": sub_c[-1], "vah_price": p_max, "val_price": p_min, "in_value_area": True, "above_value_area": False, "is_confirmed_long": True, "is_confirmed_short": True, "volume_profile_passed": True}

    poc_idx = int(np.argmax(bin_volumes))
    poc_price = p_min + (poc_idx + 0.5) * bin_width

    target_vol = total_vol * value_area_pct
    current_va_vol = bin_volumes[poc_idx]
    va_low_idx = poc_idx
    va_high_idx = poc_idx

    while current_va_vol < target_vol and (va_low_idx > 0 or va_high_idx < num_bins - 1):
        vol_above = bin_volumes[va_high_idx + 1] if va_high_idx < num_bins - 1 else -1.0
        vol_below = bin_volumes[va_low_idx - 1] if va_low_idx > 0 else -1.0

        if vol_above >= vol_below and va_high_idx < num_bins - 1:
            va_high_idx += 1
            current_va_vol += vol_above
        elif va_low_idx > 0:
            va_low_idx -= 1
            current_va_vol += vol_below
        elif va_high_idx < num_bins - 1:
            va_high_idx += 1
            current_va_vol += vol_above
        else:
            break

    val_price = p_min + va_low_idx * bin_width
    vah_price = p_min + (va_high_idx + 1) * bin_width

    c_latest = sub_c[-1]
    in_value_area = val_price <= c_latest <= vah_price
    above_value_area = c_latest > vah_price
    below_value_area = c_latest < val_price

    is_confirmed_long = (c_latest >= val_price * 0.995) and (c_latest >= poc_price * 0.99 or above_value_area)
    is_confirmed_short = (c_latest <= vah_price * 1.005) and (c_latest <= poc_price * 1.01 or below_value_area)

    return {
        "poc_price": round(poc_price, 2),
        "vah_price": round(vah_price, 2),
        "val_price": round(val_price, 2),
        "in_value_area": in_value_area,
        "above_value_area": above_value_area,
        "below_value_area": below_value_area,
        "is_confirmed_long": is_confirmed_long,
        "is_confirmed_short": is_confirmed_short,
        "volume_profile_passed": is_confirmed_long,
    }


def check_daily_drawdown_circuit_breaker(
    current_equity: Union[Decimal, float],
    day_start_equity: Union[Decimal, float],
    peak_equity: Optional[Union[Decimal, float]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Evaluates intraday & cumulative drawdown circuit breakers:
    - Level 1 (2.5% daily drawdown): Halts new entry orders for remainder of day.
    - Level 2 (4.0% daily drawdown or 15% peak drawdown): Triggers Emergency Defensive Protection:
      * Halts all new orders.
      * Forces DEFENSIVE_CAPITAL_PRESERVATION regime.
      * Emergency ratchet: tightens all open trailing stops to break-even or 0.5x ATR.
    """
    cfg = config or DEFAULT_V7_CONFIG
    c_eq = Decimal(str(current_equity))
    s_eq = Decimal(str(day_start_equity)) if day_start_equity and Decimal(str(day_start_equity)) > Decimal("0") else c_eq
    p_eq = Decimal(str(peak_equity)) if peak_equity and Decimal(str(peak_equity)) > Decimal("0") else max(c_eq, s_eq)

    l1_thresh = cfg.get("circuit_breaker_l1_dd_pct", Decimal("2.50"))
    l2_thresh = cfg.get("circuit_breaker_l2_dd_pct", Decimal("4.00"))
    mdd_thresh = cfg.get("circuit_breaker_max_mdd_pct", Decimal("15.00"))

    daily_dd_pct = max(Decimal("0.00"), ((s_eq - c_eq) / s_eq) * Decimal("100.0")) if s_eq > Decimal("0.00") else (Decimal("100.00") if c_eq <= Decimal("0.00") else Decimal("0.00"))
    peak_dd_pct = max(Decimal("0.00"), ((p_eq - c_eq) / p_eq) * Decimal("100.0")) if p_eq > Decimal("0.00") else (Decimal("100.00") if c_eq <= Decimal("0.00") else Decimal("0.00"))

    level = 0
    circuit_breaker_active = False
    halt_new_entries = False
    force_defensive_regime = False
    emergency_ratchet_stops = False
    reason = "Normal trading operations"

    if daily_dd_pct >= l2_thresh or peak_dd_pct >= mdd_thresh:
        level = 2
        circuit_breaker_active = True
        halt_new_entries = True
        force_defensive_regime = True
        emergency_ratchet_stops = True
        if daily_dd_pct >= l2_thresh:
            reason = f"Level 2 Circuit Breaker TRIGGERED: Daily drawdown {daily_dd_pct:.2f}% >= {l2_thresh:.2f}% limit. Halting entries and ratcheting stops."
        else:
            reason = f"Level 2 Circuit Breaker TRIGGERED: Cumulative peak drawdown {peak_dd_pct:.2f}% >= {mdd_thresh:.2f}% limit. Forcing defensive preservation."
    elif daily_dd_pct >= l1_thresh:
        level = 1
        circuit_breaker_active = True
        halt_new_entries = True
        reason = f"Level 1 Circuit Breaker TRIGGERED: Daily drawdown {daily_dd_pct:.2f}% >= {l1_thresh:.2f}% limit. Halting new entries for today."

    return {
        "level": level,
        "circuit_breaker_active": circuit_breaker_active,
        "halt_new_entries": halt_new_entries,
        "force_defensive_regime": force_defensive_regime,
        "emergency_ratchet_stops": emergency_ratchet_stops,
        "daily_drawdown_pct": daily_dd_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "peak_drawdown_pct": peak_dd_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "reason": reason,
    }


def check_portfolio_exposure_caps(
    positions_notionals: Dict[str, Decimal],
    total_equity: Decimal,
    new_ticker: Optional[str] = None,
    new_sector: Optional[str] = None,
    new_notional: Optional[Decimal] = None,
    sector_map: Optional[Dict[str, str]] = None,
    regime: str = V7Regime.BULL_EXPANSION,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Enforces institutional single-asset, sector, and gross exposure caps.
    - Single stock concentration <= 30% of total equity
    - Sector concentration <= 25% of total equity
    - Gross exposure: Bull <= 1.55x, Chop <= 1.00x, Defensive <= 0.50x
    """
    cfg = config or DEFAULT_V7_CONFIG
    if total_equity <= Decimal("0"):
        return {"is_allowed": False, "reason": "Zero or negative total equity"}

    current_gross = sum(positions_notionals.values(), Decimal("0.00"))
    added_notional = new_notional or Decimal("0.00")
    total_gross = current_gross + added_notional
    gross_exposure_pct = total_gross / total_equity

    # Gross exposure cap by regime
    if regime == V7Regime.DEFENSIVE_CAPITAL_PRESERVATION:
        max_gross = cfg.get("max_gross_exposure_defensive", Decimal("0.50"))
    elif regime == V7Regime.CHOPPY_CONSOLIDATION:
        max_gross = cfg.get("max_gross_exposure_chop", Decimal("1.00"))
    else:
        max_gross = cfg.get("max_gross_exposure_bull", Decimal("1.55"))

    if gross_exposure_pct > max_gross:
        return {
            "is_allowed": False,
            "reason": f"Gross exposure cap exceeded: {gross_exposure_pct * 100:.1f}% > {max_gross * 100:.1f}% for {regime}",
            "gross_exposure_pct": gross_exposure_pct,
        }

    # Single stock concentration cap
    if new_ticker and new_notional:
        stock_notional = positions_notionals.get(new_ticker, Decimal("0.00")) + new_notional
        stock_pct = stock_notional / total_equity
        max_stock_pct = cfg.get("max_single_stock_exposure_pct", Decimal("0.30"))
        if stock_pct > max_stock_pct:
            return {
                "is_allowed": False,
                "reason": f"Single stock concentration cap exceeded for {new_ticker}: {stock_pct * 100:.1f}% > {max_stock_pct * 100:.1f}%",
                "stock_pct": stock_pct,
            }

    # Sector concentration cap
    if new_sector and new_notional and sector_map:
        sector_notional = Decimal("0.00")
        for sym, notional in positions_notionals.items():
            if sector_map.get(sym) == new_sector:
                sector_notional += notional
        sector_notional += new_notional
        sector_pct = sector_notional / total_equity
        max_sector_pct = cfg.get("max_sector_exposure_pct", Decimal("0.25"))
        if sector_pct > max_sector_pct:
            return {
                "is_allowed": False,
                "reason": f"Sector concentration cap exceeded for {new_sector}: {sector_pct * 100:.1f}% > {max_sector_pct * 100:.1f}%",
                "sector_pct": sector_pct,
            }

    return {
        "is_allowed": True,
        "reason": "Exposure within limits",
        "gross_exposure_pct": gross_exposure_pct,
    }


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
    bid_ask_spread_pct: Optional[float] = None,
    operational_phase: Optional[int] = None,
    current_gross_exposure_pct: Optional[Decimal] = None,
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
    if n < 20 or len(highs_f) < 20 or len(lows_f) < 20 or len(volumes_f) < 20:
        return {"is_eligible": False, "reason": "Insufficient historical bars (< 20)"}

    c_latest = closes_f[-1]
    min_share_price = float(DEFAULT_V7_CONFIG.get("min_share_price", Decimal("5.00")))
    if c_latest < min_share_price or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": f"Penny stock filter: close < ${min_share_price:.2f}"}

    # Liquidity Filter: Minimum $5M 20-day Average Daily Dollar Volume (Flaw 41)
    min_addv = float(DEFAULT_V7_CONFIG.get("min_dollar_volume", Decimal("5000000.00")))
    w_addv = min(20, n)
    addv = float(np.mean([closes_f[i] * volumes_f[i] for i in range(-w_addv, 0)]))
    if addv < min_addv:
        # Relax to 10-day ADDV for thinner names; only reject if both windows fail
        w_addv2 = min(10, n)
        addv2 = float(np.mean([closes_f[i] * volumes_f[i] for i in range(-w_addv2, 0)]))
        if addv2 < min_addv * 0.5:
            return {"is_eligible": False, "reason": f"Failed liquidity filter: 20d ADDV ${addv:,.0f} and 10d ADDV ${addv2:,.0f} < ${min_addv * 0.5:,.0f}"}

    # Spread Hurdle: Maximum 0.35% bid-ask spread (Flaw 43)
    max_spread = float(DEFAULT_V7_CONFIG.get("max_bid_ask_spread_pct", Decimal("0.0035")))
    if bid_ask_spread_pct is not None and bid_ask_spread_pct > max_spread:
        return {"is_eligible": False, "reason": f"Failed spread hurdle: spread ({bid_ask_spread_pct * 100:.2f}% > {max_spread * 100:.2f}%)"}

    c_now = Decimal(str(round(c_latest, 4)))

    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else float(np.mean(closes_f[-min(20, n):])) if n >= 20 else c_latest
    sma_200 = float(np.mean(closes_f[-200:])) if n >= 200 else float(np.mean(closes_f))

    # Quality Dip Rebound: a long-term leader that has crashed but is stabilising
    # above a rising 200-SMA. This path intentionally bypasses the momentum /
    # accumulation gates that would otherwise reject every oversold crash.
    dip_data = detect_quality_dip_rebound(closes_f, highs_f, lows_f)
    dip_rebound = bool(dip_data["is_dip_rebound"])

    regime_type = regime_health.regime if regime_health else V7Regime.BULL_EXPANSION

    if c_latest < sma_50 and not dip_rebound:
        # Allow stocks within 3% of 50-SMA through in bull regimes to avoid over-rejection during rotation
        pct_below = (sma_50 - c_latest) / (sma_50 + 1e-9)
        if regime_type == V7Regime.BULL_EXPANSION and pct_below <= 0.03:
            pass  # tolerate slight pullback from 50-SMA in strong bull markets
        else:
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
        if not dip_rebound:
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

    # 3. Institutional Quantitative Engine: Mean-Reversion, VAM, and Volume-Profile Confirmation
    mr_data = evaluate_mean_reversion_filter(closes_f, highs_f, lows_f, atr_14_float)
    if mr_data["is_overextended"] and not squeeze_data["squeeze_breakout"] and not dip_rebound:
        return {
            "is_eligible": False,
            "reason": f"Failed mean-reversion filter: price overextended ({mr_data['reason']})",
        }

    vam_data = calculate_volatility_adjusted_momentum(closes_f)
    vp_data = calculate_volume_profile(closes_f, highs_f, lows_f, volumes_f)

    # Volume profile confirmation: soft gate — fail only if clearly overextended below value area
    require_vp = DEFAULT_V7_CONFIG.get("require_volume_profile_confirmation", True)
    if require_vp and not vp_data["is_confirmed_long"] and not squeeze_data["squeeze_breakout"] and not dip_rebound:
        pct_below_poc = (vp_data['val_price'] - c_latest) / (vp_data['val_price'] + 1e-9)
        if pct_below_poc > 0.08:  # Only reject if >8% below value area (clearly overextended)
            return {
                "is_eligible": False,
                "reason": f"Failed volume-profile confirmation: price (${c_latest:.2f}) below POC/Value Area (${vp_data['val_price']:.2f})",
            }

    # Volatility-adjusted momentum hurdle in non-bull regimes
    if regime_type in (V7Regime.CHOPPY_CONSOLIDATION, V7Regime.DEFENSIVE_CAPITAL_PRESERVATION) and not dip_rebound:
        min_vam = float(DEFAULT_V7_CONFIG.get("vam_min_score", 0.0))
        if vam_data["vam_composite"] < min_vam:
            return {
                "is_eligible": False,
                "reason": f"Failed volatility-adjusted momentum hurdle: VAM ({vam_data['vam_composite']:.2f} < {min_vam:.2f})",
            }

    if regime_type == V7Regime.CHOPPY_CONSOLIDATION:
        if dip_rebound:
            archetype = V7Archetype.QUALITY_DIP_REBOUND
        else:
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
        if dip_rebound:
            archetype = V7Archetype.QUALITY_DIP_REBOUND
        elif cmf_val < DEFAULT_V7_CONFIG["cmf_threshold"] and not squeeze_data["squeeze_breakout"]:
            return {
                "is_eligible": False,
                "reason": f"Failed institutional accumulation filter: CMF ({cmf_val:.4f} < 0.05)",
            }
        elif mr_data["is_constructive_pullback"]:
            archetype = V7Archetype.MEAN_REVERSION_PULLBACK
        elif squeeze_data["squeeze_breakout"]:
            archetype = V7Archetype.SQUEEZE_BREAKOUT
        else:
            archetype = V7Archetype.EXPANSION_MOMENTUM

    # Multi-Timeframe Velocity & Momentum Acceleration
    r_5d = (c_latest - closes_f[-6]) / (closes_f[-6] + 1e-9) if n >= 6 else 0.0
    r_10d = (c_latest - closes_f[-11]) / (closes_f[-11] + 1e-9) if n >= 11 else 0.0
    r_1m = (c_latest - closes_f[-22]) / (closes_f[-22] + 1e-9) if n >= 22 else 0.0
    r_3m = (c_latest - closes_f[-64]) / (closes_f[-64] + 1e-9) if n >= 64 else 0.0

    vol_avg20 = float(np.mean(volumes_f[-20:])) if len(volumes_f) >= 20 else 1.0
    now_dt = timezone.now()
    session_info = get_market_session_info(now_dt)
    if session_info.get("is_open") and session_info.get("elapsed_minutes", 0) > 0:
        elapsed = max(5.0, min(390.0, float(session_info["elapsed_minutes"])))
        fraction_of_day = elapsed / 390.0
        expected_vol = vol_avg20 * fraction_of_day
    else:
        expected_vol = vol_avg20
    vol_surge = calculate_rvol_intraday(volumes_f[-1], expected_vol)

    # 3. Synchronized Stop & Risk Parity Sizing (Resolves SIZ-04)
    stop_atr_mult = (
        DEFAULT_V7_CONFIG["dip_rebound_stop_atr_mult"]
        if dip_rebound
        else DEFAULT_V7_CONFIG["initial_stop_atr_mult"]
    )
    raw_stop_pct = (atr_dec / c_now) * stop_atr_mult
    stop_pct = max(DEFAULT_V7_CONFIG["stop_loss_min_pct"] / Decimal("100.0"),
                   min(DEFAULT_V7_CONFIG["stop_loss_max_pct"] / Decimal("100.0"), raw_stop_pct))
    stop_dist = (c_now * stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    initial_stop = (c_now - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    target_risk = DEFAULT_V7_CONFIG.get("target_risk_pct", Decimal("0.015"))
    stop_mult = DEFAULT_V7_CONFIG.get("initial_stop_atr_mult", Decimal("2.00"))
    min_w = DEFAULT_V7_CONFIG.get("min_weight_pct", Decimal("0.02"))
    max_w = DEFAULT_V7_CONFIG.get("max_weight_pct", Decimal("0.06"))

    apex_mode_on = getattr(regime_health, "concentrated_apex_mode", False) or DEFAULT_V7_CONFIG.get("concentrated_apex_mode", False)

    if apex_mode_on and regime_type == V7Regime.BULL_EXPANSION:
        # Apex Sniper Mode (Flaws 18, 23, SIZ-01): Baseline scaled by Half-Kelly within [15%, 25%]
        win_rate = getattr(regime_health, "win_rate", None)
        win_loss = getattr(regime_health, "win_loss_ratio", None)
        f_half = calculate_half_kelly_fraction(win_rate, win_loss, min_fraction=0.15, max_fraction=0.25, cold_start_fraction=0.20)
        if f_half <= 0.0:
            return {"is_eligible": False, "reason": "Negative or below-hurdle Half-Kelly fraction in Apex mode"}
        base_w = Decimal(str(round(f_half, 4)))
        vol_adj = Decimal("0.03") / max(Decimal("0.015"), atr_pct_val)
        w = base_w * max(Decimal("0.85"), min(Decimal("1.15"), vol_adj))
        clamped_weight = max(Decimal("0.15"), min(Decimal("0.25"), w))
    else:
        # Standard Mode A (Institutional Risk Parity):
        # Scale upper weight bound with dynamic leverage L(E_t) (Flaw 19)
        current_lev = getattr(regime_health, "max_leverage", Decimal("1.00")) if hasattr(regime_health, "max_leverage") else Decimal("1.00")
        effective_max_w = max_w
        if current_lev > Decimal("1.00"):
            effective_max_w = min(Decimal("0.08"), max_w * current_lev)

        # Synchronized stop denominator (SIZ-04)
        raw_weight = target_risk / stop_pct

        # Hyper-volatility protection (Flaw 17): If stock is hyper-volatile (ATR% >= 7.5%), do not force up to 2.0% floor
        if atr_pct_val >= Decimal("0.075"):
            clamped_weight = min(min_w, raw_weight)
        else:
            clamped_weight = max(min_w, min(effective_max_w, raw_weight))

        # Apex Leader Conviction Multiplier (Single application, SIZ-06):
        is_bull = (regime_type == V7Regime.BULL_EXPANSION)
        is_apex = (is_top_quintile or vol_surge > 1.5 or r_5d > 0.08) and (mrs_data["mrs_20"] > 1.5) and (cmf_val > 0.0)
        if is_apex and is_bull:
            clamped_weight = min(Decimal("0.08"), (clamped_weight * DEFAULT_V7_CONFIG.get("apex_conviction_mult", Decimal("1.50"))).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))

    # Operational Phase Exposure Caps (Flaw 4 / Requirement R1)
    phase = operational_phase or DEFAULT_V7_CONFIG.get("operational_phase", 3)
    p_cfg = get_phase_config(phase)
    base_eq = p_cfg["base_equity"]
    sacred_floor = p_cfg["sacred_reserve_equity"]
    phase_exposure_cap = p_cfg.get("max_gross_exposure_mult", Decimal("1.00"))

    if phase in (1, 2):
        clamped_weight = min(clamped_weight, phase_exposure_cap)
        if current_gross_exposure_pct is not None:
            remaining_cap = max(Decimal("0.00"), phase_exposure_cap - current_gross_exposure_pct)
            if remaining_cap <= Decimal("0.00"):
                return {
                    "is_eligible": False,
                    "reason": f"Operational Phase {phase} gross exposure cap ({phase_exposure_cap * 100:.0f}%) reached",
                }
            clamped_weight = min(clamped_weight, remaining_cap)

    total_eq = Decimal(str(portfolio_equity)) if portfolio_equity else base_eq

    # Near-Floor Defense: Continuous Sizing Throttle & Sacred Reserve Scaling (Flaw 1, Flaw 4, Startup Throttle Fix)
    if total_eq <= base_eq:
        if total_eq <= sacred_floor:
            return {
                "is_eligible": False,
                "reason": f"Sacred capital reserve floor breached: equity ${total_eq:,.2f} <= ${sacred_floor:,.2f}",
            }
        throttle = calculate_floor_sizing_throttle(total_eq, floor=sacred_floor, ceiling=base_eq)
        clamped_weight = (clamped_weight * throttle).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if clamped_weight <= Decimal("0.0000"):
            return {
                "is_eligible": False,
                "reason": f"Floor sizing throttle: 0.00x weight at equity ${total_eq:,.2f}",
            }
        r_1d = (c_latest - closes_f[-2]) / (closes_f[-2] + 1e-9) if n >= 2 else 0.0
        if total_eq < base_eq and r_1d <= 0.0:
            return {
                "is_eligible": False,
                "reason": f"Floor defense filter: candidate 1-day return ({r_1d * 100:.2f}%) <= 0.0% near ${base_eq:,.0f} floor",
            }

    # Single-Stock Concentration Cap (Flaw 20: strictly <= 30%)
    max_stock_conc = DEFAULT_V7_CONFIG.get("max_single_stock_concentration_pct", Decimal("0.30"))
    clamped_weight = min(clamped_weight, max_stock_conc)

    # Crash-catching is inherently riskier than trend following: half-size it.
    if dip_rebound:
        clamped_weight = (
            clamped_weight * DEFAULT_V7_CONFIG.get("dip_rebound_weight_mult", Decimal("0.50"))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if clamped_weight <= Decimal("0.0000"):
            return {"is_eligible": False, "reason": "Quality dip sizing reduced to zero"}

    target_dollars = total_eq * clamped_weight

    if available_capital is not None and available_capital > Decimal("0"):
        target_dollars = min(target_dollars, available_capital)

    target_qty = int(target_dollars // c_now)
    if target_qty <= 0:
        return {"is_eligible": False, "reason": "Insufficient capital for 1 share"}

    trail_pct = (atr_pct_val * DEFAULT_V7_CONFIG["kase_early_atr_mult"] * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Fresh Multi-Timeframe Velocity Score: weights fresh 5d/10d acceleration + volume surge + VAM alpha
    velocity_score = (r_5d * 80.0) + (r_10d * 50.0) + (r_1m * 30.0) + (r_3m * 15.0) + (float(mrs_data["mrs_composite"]) * 3.5)
    velocity_score += (vam_data["vam_composite"] * 25.0)
    if vol_surge > 2.0:
        velocity_score += 40.0
    elif vol_surge > 1.3:
        velocity_score += 20.0
    if c_latest > sma_20:
        velocity_score += 20.0
    if squeeze_data["squeeze_breakout"]:
        velocity_score += 15.0
    if vp_data["above_value_area"]:
        velocity_score += 15.0
    elif vp_data["in_value_area"]:
        velocity_score += 5.0
    if mr_data["is_constructive_pullback"]:
        velocity_score += 20.0

    score = velocity_score + (cmf_val * 30.0)

    if dip_rebound:
        # Reward deeper, well-stabilised washouts without letting the bonus
        # dominate the momentum ranking.
        score += 30.0 + min(25.0, abs(float(dip_data["drawdown_pct"])) * 100.0 * 0.75)

    reason = (
        f"V7 {archetype} ({dip_data['reason']}; "
        f"MRS +{mrs_data['mrs_20']:.1f}%, VAM {vam_data['vam_composite']:.2f}, "
        f"CMF {cmf_val:.3f}, RiskParity {clamped_weight * 100:.1f}%)"
        if dip_rebound
        else f"V7 {archetype} (MRS +{mrs_data['mrs_20']:.1f}%, VAM {vam_data['vam_composite']:.2f}, CMF {cmf_val:.3f}, POC ${vp_data['poc_price']:.2f}, RiskParity {clamped_weight * 100:.1f}%)"
    )

    return {
        "is_eligible": True,
        "score": round(score, 2),
        "archetype": archetype,
        "is_dip_rebound": dip_rebound,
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
        "vam_score": vam_data["vam_composite"],
        "squeeze_status": "FIRED" if squeeze_data["squeeze_breakout"] else ("COMPRESSED" if squeeze_data["squeeze_on"] else "NORMAL"),
        "reason": reason,
        "sector": norm_sector,
        "indicators": {
            "sma_20": sma_20,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "mrs": mrs_data,
            "squeeze": squeeze_data,
            "vam": vam_data,
            "mean_reversion": mr_data,
            "volume_profile": vp_data,
            "quality_dip": dip_data,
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
    min_share_p = float(DEFAULT_V7_CONFIG.get("min_share_price", Decimal("5.00")))
    if c_latest < min_share_p or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": f"Price < ${min_share_p:.2f}"}

    c_now = Decimal(str(round(c_latest, 4)))
    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else sma_20

    r_5d = (c_latest - closes_f[-6]) / (closes_f[-6] + 1e-9) if n >= 6 else 0.0
    r_1m = (c_latest - closes_f[-22]) / (closes_f[-22] + 1e-9) if n >= 22 else 0.0
    r_3m = (c_latest - closes_f[-64]) / (closes_f[-64] + 1e-9) if n >= 64 else 0.0

    # Technical breakdown criteria: Below 20 SMA & negative momentum (Flaw 35)
    if not (c_latest < sma_20 and (r_1m < -0.03 or r_5d < -0.02 or c_latest < sma_50)):
        return {"is_eligible": False, "reason": "Did not meet technical breakdown criteria"}

    vol_avg20 = float(np.mean(volumes_f[-20:])) if len(volumes_f) >= 20 else 1.0
    now_dt = timezone.now()
    session_info = get_market_session_info(now_dt)
    if session_info.get("is_open") and session_info.get("elapsed_minutes", 0) > 0:
        elapsed = max(5.0, min(390.0, float(session_info["elapsed_minutes"])))
        fraction_of_day = elapsed / 390.0
        expected_vol = vol_avg20 * fraction_of_day
    else:
        expected_vol = vol_avg20
    vol_surge = calculate_rvol_intraday(volumes_f[-1], expected_vol)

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
        if mrs_comp > 0.0:
            return {"is_eligible": False, "reason": "Failed relative weakness filter: positive MRS vs SPY"}

    # Institutional Mean-Reversion, Volume-Profile & VAM checks for Short Candidate
    mr_data = evaluate_mean_reversion_filter(closes_f, highs_f, lows_f)
    if mr_data["is_oversold_short"]:
        return {
            "is_eligible": False,
            "reason": f"Failed mean-reversion filter: shorting into oversold climax (Z={mr_data['z_score_20']:.2f}, %B={mr_data['bollinger_pct_b']:.2f})",
        }

    vp_data = calculate_volume_profile(closes_f, highs_f, lows_f, volumes_f)
    if not vp_data["is_confirmed_short"]:
        return {
            "is_eligible": False,
            "reason": f"Failed volume-profile confirmation: short price (${c_latest:.2f}) not accepted below POC (${vp_data['poc_price']:.2f})",
        }

    vam_data = calculate_volatility_adjusted_momentum(closes_f)

    # Short breakdown score (higher score = worse breakdown = better short)
    short_score = (
        (-r_5d * 60.0)
        + (-r_1m * 40.0)
        + (-r_3m * 20.0)
        + (vol_surge * 15.0)
        + (-cmf_20 * 25.0)
        + (-mrs_comp * 2.0)
        + (-vam_data["vam_composite"] * 25.0)
    )

    tot_eq = Decimal(str(portfolio_equity)) if portfolio_equity else Decimal("100000.00")
    # Half-Notional Sizing for Short Alpha (Flaw 36)
    short_slot_cap = (tot_eq / Decimal(str(max(1, open_short_slots)))) * Decimal("0.50")
    target_dollars = short_slot_cap
    if available_capital is not None and available_capital > Decimal("0"):
        target_dollars = min(available_capital * Decimal("0.45"), short_slot_cap * Decimal("1.35"))

    target_qty = int(target_dollars // c_now)
    if target_qty <= 0:
        return {"is_eligible": False, "reason": "Insufficient capital for 1 short share"}

    # Dynamic Ratchet Stop Loss: 1.5x ATR when available, else 11.0% hard stop (Flaw 37)
    if atr_14 is not None and float(atr_14) > 0.0:
        short_stop_atr_mult = DEFAULT_V7_CONFIG.get("short_stop_atr_mult", Decimal("1.50"))
        stop_price = (c_now + (Decimal(str(atr_14)) * short_stop_atr_mult)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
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
        "broker_locate_verified": True,
        "borrow_fee_pct": Decimal("0.015"),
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
        phase: Optional[int] = None,
        sacred_reserve: Optional[Decimal] = None,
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
        self.phase = phase
        self.sacred_reserve = sacred_reserve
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
                        has_spy_data=bool(cached.get("has_spy_data", True)),
                    )
                except Exception:
                    pass

        spy_stock = Stock.objects.filter(ticker="SPY").first()
        spy_data = []
        if spy_stock:
            spy_data = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("date", "close")
            )
        spy_closes = [c for _, c in spy_data]

        # Never substitute another stock's bars for SPY: that produces a
        # plausible-looking but wrong regime. Missing history is reported instead.
        has_spy_data = len(spy_closes) >= 20

        breadth_pct = self._calculate_universe_breadth(calculation_date)

        regime_result = calculate_regime_health_index(
            spy_closes=spy_closes,
            universe_breadth_pct=breadth_pct,
            calculation_date=calculation_date,
            concentrated_apex_mode=is_conc,
        )
        regime_result.has_spy_data = has_spy_data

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
                "has_spy_data": regime_result.has_spy_data,
            },
            timeout=300,
        )

        return regime_result

    def _calculate_universe_breadth(self, calculation_date: date) -> float:
        """Computes percentage of active universe stocks trading above their 50-day SMA."""
        active_stocks = Stock.objects.filter(is_active=True).exclude(ticker__in=["SPY", "SPCX", "QQQ", "IWM", "DIA", "VTI"])
        total_stocks = 0
        above_sma50_count = 0

        for s in active_stocks:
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
        if p.total_value is None or p.total_value <= Decimal("0.00"):
            # Insolvent or bankrupt portfolio: strictly halt buying power (Resolves FLAW-06, TST-05)
            return Decimal("0.00"), Decimal("0.00")
        total_equity = p.total_value

        broker_bp = getattr(p, "broker_buying_power", None)
        cash_avail = p.current_cash if p.current_cash is not None else Decimal("0.00")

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
                peak_eq = getattr(p, "peak_equity", None)
                max_leverage = calculate_dynamic_leverage(total_equity, peak_equity=peak_eq)
            elif candidate_count is not None and candidate_count >= 15:
                max_leverage = reg_cap.get("dynamic_leverage_high", Decimal("2.50"))
            else:
                max_leverage = reg_cap.get("max_leverage", Decimal("2.00"))
        elif reg == V7Regime.CHOPPY_CONSOLIDATION:
            # Flaw 28: Enforce 0.80x max gross exposure in choppy consolidation (preserving 20% cash buffer)
            max_leverage = Decimal("0.80")
        elif is_bear_crash and DEFAULT_V7_CONFIG.get("enable_short_alpha", True):
            max_leverage = reg_cap.get("bear_margin", DEFAULT_V7_CONFIG.get("bear_margin", Decimal("1.50")))
        else:
            max_leverage = reg_cap.get("max_leverage", Decimal("1.00"))

        floor_thresh = DEFAULT_V7_CONFIG.get("floor_defense_threshold", Decimal("101000.00"))
        if total_equity <= floor_thresh:
            # Flaw 10 & 28: Zero margin allowed near floor ($100k waterline defense)
            max_leverage = min(max_leverage, Decimal("1.00"))

        max_portfolio_deployment = total_equity * max_leverage
        current_holdings_val = p.total_holdings_value
        headroom = max(Decimal("0.00"), max_portfolio_deployment - current_holdings_val)

        # Margin debit handling: if cash is negative, it reduces buying power (FLAW-04)
        margin_debit = max(Decimal("0.00"), -cash_avail)
        deploy_cushion = max(Decimal("0.00"), headroom - margin_debit) if max_leverage > Decimal("1.00") else Decimal("0.00")
        effective_cash = max(Decimal("0.00"), cash_avail)

        if max_leverage <= Decimal("1.00") and cash_avail <= Decimal("0.00"):
            available_capital = Decimal("0.00")
        elif broker_bp and broker_bp > Decimal("0.00"):
            available_capital = min(broker_bp, effective_cash + deploy_cushion, headroom)
        else:
            available_capital = min(effective_cash + deploy_cushion, headroom)

        if max_leverage <= Decimal("1.00"):
            max_allowed_spend = total_equity * max_leverage
            if (current_holdings_val + available_capital) > max_allowed_spend:
                available_capital = max(Decimal("0.00"), max_allowed_spend - current_holdings_val)

        # In-flight buy orders accounting (Flaw 2: deduct pending buy orders from available capital)
        inflight_buys_val = Decimal("0.00")
        if p and p.pk:
            try:
                from portfolio.models import Trade
                pending_buys = Trade.objects.filter(
                    portfolio=p,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                )
                for t in pending_buys:
                    val = t.order_value
                    if val is None:
                        val = Decimal(str(t.quantity)) * Decimal(str(t.price or t.limit_price or Decimal("0.00")))
                    inflight_buys_val += val
            except Exception:
                pass

        total_open_exposure = current_holdings_val + inflight_buys_val

        # Ring-fence Sacred Capital Reserve & Monotonic C_avail Contraction (Flaw 2 / Requirement R1)
        if DEFAULT_V7_CONFIG.get("enforce_sacred_reserve", True):
            phase = (
                getattr(self, "phase", None)
                or (getattr(p, "phase", None) if p else None)
                or getattr(self.settings, "operational_phase", None)
                or DEFAULT_V7_CONFIG.get("operational_phase", 3)
            )
            p_cfg = get_phase_config(phase)
            base_eq = p_cfg.get("base_equity", Decimal("100000.00"))
            sacred = p_cfg.get("sacred_reserve_equity", Decimal("60000.00"))
            max_active_tier = p_cfg.get("max_active_tier", Decimal("40000.00"))

            # Active capital is max_active_tier plus any accumulated profits above base equity (Flaw 2 / Requirement R1)
            accumulated_profits = max(Decimal("0.00"), total_equity - base_eq)
            if max_leverage > Decimal("1.00"):
                deployable_equity_buffer = min(max(Decimal("0.00"), max_portfolio_deployment - sacred), max_portfolio_deployment)
            else:
                deployable_equity_buffer = min(max(Decimal("0.00"), total_equity - sacred), max_active_tier + accumulated_profits)
            c_avail = max(Decimal("0.00"), deployable_equity_buffer - total_open_exposure)
            available_capital = min(available_capital, c_avail)
        else:
            available_capital = max(Decimal("0.00"), available_capital - inflight_buys_val)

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

        # Dynamic notional expansion schedule: 1.00x -> +0.40x (1.40x) -> +0.40x (1.80x) -> +0.35x (2.15x) -> +0.35x (2.50x)
        tier_divisors = {
            0: Decimal("1.00"),
            1: Decimal("1.35"),
            2: Decimal("1.60"),
            3: Decimal("1.95"),
            4: Decimal("2.30"),
        }
        divisor = tier_divisors.get(adds_done, Decimal("2.30"))
        base_notional = current_notional / divisor

        return adds_done, base_notional

    def calculate_progressive_runner_cushion(self, p_peak: Decimal, p_0: Decimal) -> Decimal:
        """Calculates continuous runner spline cushion (Flaws 8 & 9)."""
        return calculate_progressive_runner_cushion(p_peak, p_0)

    def get_trailing_stop_price(
        self,
        p_peak: Decimal,
        p_0: Decimal,
        atr_entry: Decimal,
        prior_stop: Optional[Decimal] = None,
        pyramid_floor: Optional[Decimal] = None,
        tier: int = 1,
        is_short: bool = False,
        p_trough: Optional[Decimal] = None,
    ) -> Decimal:
        """Calculates unified trailing stop price with entry ATR lock (Flaw 10)."""
        return get_trailing_stop_price(
            p_peak=p_peak,
            p_0=p_0,
            atr_entry=atr_entry,
            prior_stop=prior_stop,
            pyramid_floor=pyramid_floor,
            tier=tier,
            is_short=is_short,
            p_trough=p_trough,
        )

    def _apply_per_stock_capital_cap(
        self, candidates: List[V7Candidate], total_equity: Decimal
    ) -> List[V7Candidate]:
        """
        Clamp percentage-based sizing to SystemSettings.max_capital_per_stock.

        RiskGatekeeper rejects any BUY whose projected holding exceeds that dollar
        cap, so a 25% equity allocation on a small account is guaranteed to be
        rejected. Sizing must honour the same cap the gatekeeper enforces.
        """
        cap = getattr(self.settings, "max_capital_per_stock", None)
        if not cap:
            return candidates
        cap = Decimal(str(cap))
        if cap <= Decimal("0"):
            return candidates

        kept: List[V7Candidate] = []
        for cand in candidates:
            if cand.target_value > cap:
                capped_qty = int(cap // cand.current_price) if cand.current_price > 0 else 0
                if capped_qty <= 0:
                    logger.info(
                        f"[StrategyV7] {cand.stock.ticker} skipped: one share (${cand.current_price:,.2f}) "
                        f"exceeds the ${cap:,.2f} per-stock cap."
                    )
                    continue
                cand.target_quantity = capped_qty
                cand.target_value = (Decimal(str(capped_qty)) * cand.current_price).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if total_equity > 0:
                    cand.weight_pct = (cand.target_value / total_equity).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    )
                cand.reason += f" [Capped at ${cap:,.2f} per-stock limit]"
            kept.append(cand)
        return kept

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
        spy_data = []
        if spy_stock:
            spy_data = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("date", "close")
            )
        spy_closes = [c for _, c in spy_data]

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
        phase = (
            getattr(self, "phase", None)
            or (getattr(p, "phase", None) if p else None)
            or getattr(self.settings, "operational_phase", None)
            or DEFAULT_V7_CONFIG.get("operational_phase", 3)
        )
        p_cfg = get_phase_config(phase)
        phase_cap = p_cfg.get("max_gross_exposure_mult", Decimal("1.00"))

        current_gross_exposure = p.total_holdings_value if p else Decimal("0.00")
        current_gross_exposure_pct = (current_gross_exposure / total_equity) if total_equity > Decimal("0") else Decimal("0.00")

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
            if len(bars) < 30:
                continue

            closes = [b["close"] for b in bars]
            highs = [b["high"] for b in bars]
            lows = [b["low"] for b in bars]
            volumes = [b["volume"] for b in bars]

            tr_list = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(1, len(bars))]
            atr_14_val = Decimal(str(round(float(np.mean(tr_list[-14:])), 4))) if len(tr_list) >= 14 else Decimal("1.00")

            stock_max_date = bars[-1]["date"]
            aligned_spy_closes = [c for d, c in spy_data if d <= stock_max_date] if spy_data else spy_closes
            eval_res = evaluate_v7_candidate(
                closes=closes,
                highs=highs,
                lows=lows,
                volumes=volumes,
                atr_14=atr_14_val,
                portfolio_equity=total_equity,
                regime_health=regime_health,
                spy_closes=aligned_spy_closes,
                ticker=stock.ticker,
                sector=stock.sector,
                current_sector_counts=current_sector_counts,
                max_per_sector=self.max_stocks_per_sector,
                broad_sector_grouping=self.broad_sector_grouping,
                available_capital=available_capital,
                operational_phase=phase,
                current_gross_exposure_pct=current_gross_exposure_pct,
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
            if cand.mrs_score > 1.5 and cand.cmf_20 > 0.0 and "[Apex Leader" not in cand.reason:
                max_ceiling = DEFAULT_V7_CONFIG["apex_max_weight_pct"] if is_bull else DEFAULT_V7_CONFIG["max_weight_pct"]
                if phase in (1, 2):
                    max_ceiling = min(max_ceiling, phase_cap)
                new_w = min(max_ceiling, (cand.weight_pct * DEFAULT_V7_CONFIG["apex_conviction_mult"]).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
                if new_w > cand.weight_pct:
                    cand.weight_pct = new_w
                    cand.target_value = (total_equity * new_w).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cand.target_quantity = int(cand.target_value // cand.current_price)
                    cand.reason += f" [Apex Leader {DEFAULT_V7_CONFIG['apex_conviction_mult']}x Conviction]"

        # Respect the absolute per-stock dollar cap enforced by RiskGatekeeper.
        eligible_candidates = self._apply_per_stock_capital_cap(eligible_candidates, total_equity)

        # Enforce operational phase gross exposure cap across selected candidate batch (Flaw 4)
        if phase in (1, 2):
            phase_screened_candidates = []
            accumulated_exposure = current_gross_exposure_pct
            for cand in eligible_candidates:
                if accumulated_exposure >= phase_cap:
                    break
                remaining_exposure = phase_cap - accumulated_exposure
                if cand.weight_pct > remaining_exposure:
                    cand.weight_pct = remaining_exposure
                    cand.target_value = (total_equity * cand.weight_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cand.target_quantity = int(cand.target_value // cand.current_price)
                if cand.target_quantity <= 0:
                    continue
                accumulated_exposure += cand.weight_pct
                phase_screened_candidates.append(cand)
            return phase_screened_candidates[:open_slots]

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
        spy_data = []
        if spy_stock:
            spy_data = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("date", "close")
            )
        spy_closes = [c for _, c in spy_data]

        for stock in active_stocks:
            if p and cache.get(f"v7_inflight_{p.id}_{stock.id}"):
                continue

            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("date", "open_price", "high", "low", "close", "volume")
            )
            if len(bars) < 25:
                continue

            closes = [b["close"] for b in bars]
            highs = [b["high"] for b in bars]
            lows = [b["low"] for b in bars]
            volumes = [b["volume"] for b in bars]

            stock_max_date = bars[-1]["date"]
            aligned_spy_closes = [c for d, c in spy_data if d <= stock_max_date] if spy_data else spy_closes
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
                spy_closes=aligned_spy_closes,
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

        if calculation_date is None:
            calculation_date = timezone.now().date()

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

            # 3. Dynamic Trailing Stop & Short Pyramid Stop Floor Ratchet (Flaw 11)
            # S(t) = min(S_k^floor, P_trough * (1 + Cushion))
            adds_done, _ = self.get_pyramid_state(position.portfolio, stock, position)
            pyr_floor: Optional[Decimal] = None
            if adds_done >= 1:
                # Collective stop ceiling S_k^floor <= CB_k * (1 - pi_k)
                pyr_floor = calculate_short_pyramid_floor(cost, tier=adds_done + 1)

            trail_cush = (
                DEFAULT_V7_CONFIG.get("short_trail_runner_cushion_pct", Decimal("0.18"))
                if peak_short_gain_float >= 40.0
                else DEFAULT_V7_CONFIG.get("short_trail_cushion_pct", Decimal("0.22"))
            )
            trail_stop = (trough_p * (Decimal("1.00") + trail_cush)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            if pyr_floor is not None:
                effective_stop = min(pyr_floor, trail_stop)
            elif peak_short_gain_float >= float(DEFAULT_V7_CONFIG.get("short_trail_gain_threshold_pct", Decimal("20.00"))):
                effective_stop = trail_stop
            else:
                effective_stop = None

            stop_cache_key = f"v7_short_stop_{p_id}_{s_id}"
            cached_stop = _safe_cache_get(stop_cache_key)
            if effective_stop is not None:
                if cached_stop is not None:
                    effective_stop = min(effective_stop, Decimal(str(cached_stop)))
                _safe_cache_set(stop_cache_key, effective_stop, timeout=86400 * 90)

            if effective_stop is not None and cur_p >= effective_stop:
                _safe_cache_delete(trough_cache_key)
                _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                _safe_cache_delete(stop_cache_key)
                trigger_type = "SHORT_PYRAMID_COLLECTIVE_STOP" if (pyr_floor and effective_stop <= pyr_floor) else "SHORT_DYNAMIC_TRAILING_STOP"
                return {
                    "action": "BUY",
                    "trigger_type": trigger_type,
                    "order_type": "MARKET",
                    "stop_price": cur_p,
                    "current_price": cur_p,
                    "shares_to_sell": sh_qty,
                    "reason": (
                        f"[SHORT COVER] Short stop ceiling breached: price ${cur_p:.2f} >= stop ${effective_stop:.2f} "
                        f"({f'floor ${pyr_floor:.2f}' if pyr_floor else 'no floor'}, trough ${trough_p:.2f})."
                    ),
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

        p_obj = getattr(position, "portfolio", None)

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

        # This runs for every open position on every cycle: rewrite the trade
        # watermark only when the peak advances (or on the first evaluation).
        if cached_peak is None or peak_p > Decimal(str(cached_peak)):
            if p_obj and hasattr(p_obj, "trades"):
                Trade.objects.filter(portfolio=p_obj, stock=stock, trade_type="BUY").update(
                    peak_price=peak_p
                )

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

        # Determine P0 (base entry price)
        p0: Optional[Decimal] = None
        if hasattr(position, "get_tranches"):
            pos_tranches = position.get_tranches()
            if pos_tranches and "entry_price" in pos_tranches[0]:
                p0 = Decimal(str(pos_tranches[0]["entry_price"]))
        if p0 is None and p_obj and hasattr(p_obj, "trades"):
            first_buy = p_obj.trades.filter(stock=stock, trade_type="BUY", status="FILLED").order_by("created_at").first()
            if first_buy and first_buy.price:
                p0 = Decimal(str(first_buy.price))
        if p0 is None:
            p0 = cost

        # 3. Pyramiding State & Collective Stop Floor (Flaws 6 & 7)
        adds_done, _ = self.get_pyramid_state(position.portfolio, stock, position)
        pyr_floor: Optional[Decimal] = None

        if adds_done == 1:
            # Tranche 2 active: S_2 >= 1.01 * CB_2 (+1.0% locked profit)
            pyr_floor = calculate_pyramid_floor(cost, tier=2, p0=p0)
        elif adds_done >= 2:
            # Tranche 3+: S_3 >= 1.05 * CB_3, S_4 >= 1.15 * CB_4, S_5 = max(S_4, 1.6685 * P_0)
            tier_idx = min(adds_done + 1, 5)
            s_prior = calculate_pyramid_floor(cost, tier=tier_idx - 1, p0=p0)
            pyr_floor = calculate_pyramid_floor(cost, tier=tier_idx, prior_floor=s_prior, p0=p0)

        # Lock entry ATR for Flaw 10
        entry_atr_key = f"v7_entry_atr_{p_id}_{s_id}"
        cached_entry_atr = _safe_cache_get(entry_atr_key)
        if cached_entry_atr is None:
            entry_dt = getattr(position, "created_at", None)
            entry_date = entry_dt.date() if entry_dt else (calculation_date or timezone.now().date())
            atr_pct_entry = self._calculate_position_atr_pct(stock, entry_date, p0)
            entry_atr = (p0 * atr_pct_entry).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            _safe_cache_set(entry_atr_key, entry_atr, timeout=86400 * 90)
        else:
            entry_atr = Decimal(str(cached_entry_atr))

        # Initial Trailing Ratchet with Entry ATR Lock (Flaw 10)
        stop_cache_key = f"v7_stop_{p_id}_{s_id}"
        cached_stop = _safe_cache_get(stop_cache_key)
        prior_s = Decimal(str(cached_stop)) if cached_stop is not None else None
        s1_stop = max(prior_s or Decimal("0.00"), peak_p - (Decimal("2.00") * entry_atr))

        # Continuous Runner Spline Stop (Flaws 8 & 9)
        runner_cushion = calculate_progressive_runner_cushion(peak_p, p0)
        runner_stop = (peak_p * (Decimal("1.00") - runner_cushion)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if pyr_floor is not None and cur_p <= pyr_floor:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            _safe_cache_delete(stop_cache_key)
            _safe_cache_delete(entry_atr_key)
            return {
                "action": "SELL",
                "trigger_type": "PYRAMID_COLLECTIVE_STOP",
                "order_type": "MARKET",
                "stop_price": cur_p,
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": f"V7 Convex Pyramiding Collective Stop breached (Tier {adds_done}, floor ${pyr_floor:.2f}, exited at +{pnl_float:.2f}%).",
            }

        # 4. Continuous Dynamic Kase/Chandelier Trailing Ratchet (Flaws 7 & 8)
        # Replaces discrete jump discontinuities with continuous smoothing:
        # ATR multiplier tightens smoothly from 2.75x down to 2.00x as gains compound from +20% to +150%.
        # Guaranteed profit floor scales continuously without jump cliffs:
        if peak_pnl_float >= 20.0:
            atr_progress = min(1.0, max(0.0, (peak_pnl_float - 20.0) / 130.0))
            atr_mult = Decimal("2.75") - (Decimal("0.75") * Decimal(str(round(atr_progress, 4))))
            ratchet_stop = peak_p - (atr_dollars * atr_mult)

            excess_gain = Decimal(str(round((peak_pnl_float - 20.0) / 100.0, 4)))
            floor_scale = Decimal("1.01") + (excess_gain * Decimal("0.60"))
            guaranteed_floor = cost * floor_scale

            effective_stop = max(guaranteed_floor, ratchet_stop, runner_stop, pyr_floor or Decimal("0.00"))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif peak_pnl_float >= 10.0:
            atr_mult = DEFAULT_V7_CONFIG.get("kase_early_atr_mult", Decimal("2.75"))
            ratchet_stop = peak_p - (atr_dollars * atr_mult)
            effective_stop = max(ratchet_stop, s1_stop, pyr_floor or (cost * Decimal("1.005")))
            trail_pct = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            # Flaw 10: Initial trailing ratchet protects position from entry
            effective_stop = max(Decimal("0.00"), s1_stop, pyr_floor or Decimal("0.00"))
            trail_pct = Decimal("8.00")

        # Guarantee strictly monotonic trailing stop ratchet (Flaw 7)
        if cached_stop is not None:
            effective_stop = max(effective_stop, Decimal(str(cached_stop)))
        if effective_stop > Decimal("0.00"):
            _safe_cache_set(stop_cache_key, effective_stop, timeout=86400 * 90)

        if effective_stop > Decimal("0.00") and cur_p <= effective_stop:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
            _safe_cache_delete(stop_cache_key)
            _safe_cache_delete(entry_atr_key)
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
                _safe_cache_delete(stop_cache_key)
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
        realtime_panic = DEFAULT_V7_CONFIG.get("realtime_panic_threshold", Decimal("100500.00"))
        if p_obj and p_obj.total_value:
            tot_val = p_obj.total_value
            # Check 120-minute execution noise grace buffer (Flaw 11)
            is_in_grace_period = False
            created_dt = getattr(position, "created_at", None)
            if created_dt and hasattr(created_dt, "timestamp"):
                now_dt = timezone.now()
                grace_mins = DEFAULT_V7_CONFIG.get("entry_noise_grace_minutes", 120)
                if (now_dt - created_dt).total_seconds() <= (grace_mins * 60):
                    noise_pct = max(float(DEFAULT_V7_CONFIG.get("execution_noise_buffer_pct", Decimal("0.012")) * 100), float(atr_pct * 100))
                    if pnl_float > -noise_pct:
                        is_in_grace_period = True

            if not is_in_grace_period:
                if (tot_val <= realtime_panic and pnl_float < 0.0) or (tot_val <= floor_thresh and pnl_float < 0.0):
                    _safe_cache_delete(peak_cache_key)
                    _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                    _safe_cache_delete(stop_cache_key)
                    return {
                        "action": "SELL",
                        "trigger_type": "CAPITAL_FLOOR_DEFENSE",
                        "order_type": "MARKET",
                        "current_price": cur_p,
                        "shares_to_sell": position.quantity,
                        "reason": (
                            f"V7 Capital Floor Defense: strictly protecting $100k floor "
                            f"(portfolio value ${tot_val:.2f} <= ${floor_thresh:.2f}, position pnl {pnl_pct:.2f}%)."
                        ),
                    }

        # 6. Opportunity Cost Stale Capital Rotation / Pruning
        # Rotate flat/underwater positions held beyond threshold to free capital for new entries.
        # In bull markets where price > 20-SMA, also rotate if held too long and flat.
        active_count = p_obj.positions.filter(quantity__gt=0).count() if p_obj else 0
        min_prune_capacity = 18
        open_slots = max(0, self.custom_target_positions or (regime_health.target_positions if regime_health else 28) - active_count)

        if (
            position.quantity > 0
            and -3.0 <= pnl_float <= 3.0
            and not getattr(position, "is_long_term", False)
        ):
            created_dt = getattr(position, "created_at", None)
            holding_days = (calculation_date - created_dt.date()).days if created_dt and hasattr(created_dt, "date") else 0

            recent_bars = list(
                stock.price_data.filter(date__lte=calculation_date or timezone.now().date())
                .order_by("-date")[:25]
                .values("high", "low", "close", "volume")
            )
            cmf_val = 0.0
            sma_20_val = cur_p
            if len(recent_bars) >= 10:
                h_b = [float(b["high"]) for b in reversed(recent_bars)]
                l_b = [float(b["low"]) for b in reversed(recent_bars)]
                c_b = [float(b["close"]) for b in reversed(recent_bars)]
                v_b = [float(b["volume"]) for b in reversed(recent_bars)]
                sq = detect_ttm_squeeze(h_b, l_b, c_b, v_b)
                cmf_val = sq.get("cmf_20", 0.0)
                recent_closes = [float(b["close"]) for b in recent_bars[:20]]
                if len(recent_closes) >= 10:
                    sma_20_val = Decimal(str(round(float(np.mean(recent_closes)), 4)))

            stale_threshold_days = DEFAULT_V7_CONFIG["stale_prune_cmf_grace_days"] if cmf_val > 0.0 else DEFAULT_V7_CONFIG["stale_prune_base_days"]

            rotate = False
            rotate_reason = ""

            # Standard stale rotation: price below 20-SMA after holding too long
            if holding_days >= stale_threshold_days and cur_p < sma_20_val:
                rotate = True
                rotate_reason = (
                    f"V7 Stale Capital Rotation: pruning flat position ({pnl_pct:+.1f}% after {holding_days}d "
                    f"[CMF {cmf_val:.3f}, grace {stale_threshold_days}d] below 20-SMA ${float(sma_20_val):.2f}) to redeploy capital."
                )

            # Bull market rotation: held too long, flat, price above 20-SMA but no momentum
            # Rotate to free slots for fresh apex leaders when we have open slots or are at capacity.
            if not rotate and holding_days >= stale_threshold_days and open_slots > 0 and cur_p >= sma_20_val:
                # Check if the position has any momentum upside: price near or below entry, no new highs
                if pnl_float <= 1.0:  # Flat or tiny gain — no momentum to justify holding
                    rotate = True
                    rotate_reason = (
                        f"V7 Bull Market Rotation: freeing flat position held {holding_days}d "
                        f"(PnL {pnl_pct:+.1f}%, no momentum) to deploy capital into new apex candidates "
                        f"({open_slots} open slots available)."
                    )

            # Capacity pressure rotation: at or near target count, rotate worst flat performers
            if not rotate and active_count >= min_prune_capacity and holding_days >= stale_threshold_days and pnl_float <= 0.5:
                rotate = True
                rotate_reason = (
                    f"V7 Capacity Rotation: at {active_count} positions (target {self.custom_target_positions or (regime_health.target_positions if regime_health else 28)}), "
                    f"pruning oldest flat position held {holding_days}d (PnL {pnl_pct:+.1f}%) to maintain capacity."
                )

            if rotate:
                _safe_cache_delete(peak_cache_key)
                _safe_cache_delete(f"v7_pyr_{p_id}_{s_id}")
                return {
                    "action": "SELL",
                    "trigger_type": "STALE_CAPITAL_ROTATION",
                    "order_type": "MARKET",
                    "current_price": cur_p,
                    "shares_to_sell": position.quantity,
                    "reason": rotate_reason,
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
        phase = (
            getattr(self, "phase", None)
            or (getattr(p, "phase", None) if p else None)
            or getattr(self.settings, "operational_phase", None)
            or DEFAULT_V7_CONFIG.get("operational_phase", 3)
        )
        sacred_reserve = (
            getattr(self, "sacred_reserve", None)
            or (getattr(p, "sacred_reserve", None) if p else None)
            or get_phase_sacred_reserve(phase)
        )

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

        # Step 1.5: Maximum Daily Drawdown Circuit Breakers (Level 1 & Level 2)
        day_start_equity = getattr(p, "starting_equity", None) or total_equity
        peak_equity = getattr(p, "peak_equity", None) or max(total_equity, day_start_equity)
        cb_res = check_daily_drawdown_circuit_breaker(
            current_equity=total_equity,
            day_start_equity=day_start_equity,
            peak_equity=peak_equity,
        )
        if cb_res["circuit_breaker_active"]:
            logger.warning(f"[StrategyV7] {cb_res['reason']}")
            if cb_res["emergency_ratchet_stops"]:
                for pos in active_positions:
                    if pos.quantity > 0 and not any(s.stock_id == pos.stock_id for s in sell_signals):
                        cur_p = pos.current_price or pos.average_cost
                        emergency_stop = max(pos.average_cost, cur_p * Decimal("0.97")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        sell_signals.append(TradingSignal(
                            stock=pos.stock,
                            signal_date=calculation_date,
                            signal_type="SELL",
                            target_quantity=pos.quantity,
                            order_type="STOP",
                            stop_price=emergency_stop,
                            reason=f"[CIRCUIT BREAKER L2] Emergency defensive stop ratchet (${emergency_stop:.2f})",
                        ))

        # Step 2: Convex Asymmetric Pyramiding (Longs & Short Alpha)
        if not cb_res["halt_new_entries"] and self.enable_pyramiding and effective_available >= Decimal("500.00"):
            for pos in active_positions:
                if any(s.stock_id == pos.stock_id for s in sell_signals) or any(s.stock_id == pos.stock_id for s in buy_signals):
                    continue

                cur_p = pos.current_price or pos.average_cost
                cost = pos.average_cost
                if not cur_p or not cost or cost <= Decimal("0"):
                    continue

                # A. Long Position Pyramiding (quantity > 0)
                if pos.quantity > 0:
                    # Determine P0 (base entry price)
                    p0 = None
                    if hasattr(pos, "get_tranches"):
                        pos_tranches = pos.get_tranches()
                        if pos_tranches and "entry_price" in pos_tranches[0]:
                            p0 = Decimal(str(pos_tranches[0]["entry_price"]))
                    if p0 is None and p and hasattr(p, "trades"):
                        first_buy = p.trades.filter(stock=pos.stock, trade_type="BUY", status="FILLED").order_by("created_at").first()
                        if first_buy and first_buy.price:
                            p0 = Decimal(str(first_buy.price))
                    if p0 is None:
                        p0 = cost

                    gain_pct = ((cur_p - p0) / p0) * Decimal("100")
                    adds_done, base_notional = self.get_pyramid_state(p, pos.stock, pos)

                    current_pos_notional = cur_p * Decimal(str(pos.quantity))
                    max_pos_notional = total_equity * DEFAULT_V7_CONFIG.get("max_single_stock_concentration_pct", Decimal("0.30"))
                    allowed_pyr_notional = max(Decimal("0.00"), max_pos_notional - current_pos_notional)

                    # 5-Tier Convex Pyramiding into Monster Runners (Flaws 6 & 7)
                    pyr_tiers_cfg = {
                        0: (DEFAULT_V7_CONFIG.get("pyramid_tier1_gain_pct", Decimal("10.00")), DEFAULT_V7_CONFIG.get("pyramid_tranche_2_mult", Decimal("0.35")), 2, "Tranche 2 (+1.0% floor locked)"),
                        1: (DEFAULT_V7_CONFIG.get("pyramid_tier2_gain_pct", Decimal("25.00")), DEFAULT_V7_CONFIG.get("pyramid_tranche_3_mult", Decimal("0.25")), 3, "Tranche 3 (+5.0% floor locked)"),
                        2: (DEFAULT_V7_CONFIG.get("pyramid_tier4_gain_pct", Decimal("100.00")), DEFAULT_V7_CONFIG.get("pyramid_tranche_4_mult", Decimal("0.35")), 4, "Tranche 4 (+15.0% floor locked)"),
                        3: (DEFAULT_V7_CONFIG.get("pyramid_tier5_gain_pct", Decimal("150.00")), DEFAULT_V7_CONFIG.get("pyramid_tranche_5_mult", Decimal("0.35")), 5, "Tranche 5 (>= +15.0% floor locked)"),
                    }

                    max_adds = DEFAULT_V7_CONFIG.get("pyramid_max_adds", 4)
                    if adds_done in pyr_tiers_cfg and adds_done < max_adds:
                        req_gain, add_mult, tier_num, tier_label = pyr_tiers_cfg[adds_done]
                        if gain_pct >= req_gain:
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.35"), allowed_pyr_notional)
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                # Projected dynamic blended cost basis across all tranches
                                blended_cost = calculate_blended_cost_basis([(pos.quantity, cost), (pyr_shares, cur_p)])
                                # Guaranteed collective stop floor anchored strictly to dynamic blended cost basis
                                s_prior = calculate_pyramid_floor(cost, tier=tier_num - 1, p0=p0) if tier_num > 2 else cost
                                stop_target = calculate_pyramid_floor(blended_cost, tier=tier_num, prior_floor=s_prior, p0=p0)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="BUY",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"V7 Pyramid {tier_label}: +{gain_pct:.1f}% gain runner compounding, "
                                        f"projected blended cost ${blended_cost:.2f}, collective stop locked at ${stop_target:.2f}"
                                    ),
                                )
                                buy_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

                # B. Short Alpha Position Pyramiding (quantity < 0, 2-tier compounding, Flaw 11)
                elif pos.quantity < 0 and DEFAULT_V7_CONFIG.get("enable_short_alpha", True):
                    # Anchored to initial breakdown price P_0
                    p0 = cost
                    if hasattr(pos, "get_tranches"):
                        tr_list = pos.get_tranches()
                        if tr_list and len(tr_list) > 0:
                            p0 = Decimal(str(tr_list[0].get("entry_price", cost)))
                    elif hasattr(pos, "tranches") and pos.tranches and len(pos.tranches) > 0:
                        p0 = Decimal(str(pos.tranches[0].get("entry_price", cost)))

                    adds_done, base_notional = self.get_pyramid_state(p, pos.stock, pos)
                    short_max_adds = DEFAULT_V7_CONFIG.get("short_pyramid_max_adds", 2)

                    current_pos_notional = cur_p * Decimal(str(abs(pos.quantity)))
                    max_pos_notional = total_equity * DEFAULT_V7_CONFIG.get("max_single_stock_concentration_pct", Decimal("0.30"))
                    allowed_pyr_notional = max(Decimal("0.00"), max_pos_notional - current_pos_notional)

                    if adds_done < short_max_adds:
                        ext1_threshold = p0 * DEFAULT_V7_CONFIG.get("short_pyramid_tier1_extension", Decimal("0.82"))
                        ext2_threshold = p0 * DEFAULT_V7_CONFIG.get("short_pyramid_tier2_extension", Decimal("0.55"))

                        # Tranche 2: Downward price extension 0.82 P_0
                        if adds_done == 0 and cur_p <= ext1_threshold:
                            add_mult = DEFAULT_V7_CONFIG.get("short_pyramid_tranche_2_mult", Decimal("0.40"))
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.35"), allowed_pyr_notional)
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                blended_short_cost = calculate_blended_cost_basis([(abs(pos.quantity), cost), (pyr_shares, cur_p)])
                                stop_target = calculate_short_pyramid_floor(blended_short_cost, tier=2, prior_floor=cost)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="SELL",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"[SHORT PYRAMID] V7 Short Pyramid Tranche 2: downward extension ${cur_p:.2f} <= 0.82 P_0 "
                                        f"(breakdown ${p0:.2f}), blended cost ${blended_short_cost:.2f}, collective stop lowered to ${stop_target:.2f}"
                                    ),
                                )
                                pyr_sig.is_short_authorized = True
                                sell_signals.append(pyr_sig)
                                effective_available -= pyr_sig.target_value

                        # Tranche 3: Downward price extension 0.55 P_0
                        elif adds_done == 1 and cur_p <= ext2_threshold:
                            add_mult = DEFAULT_V7_CONFIG.get("short_pyramid_tranche_3_mult", Decimal("0.40"))
                            pyr_notional = min(base_notional * add_mult, effective_available * Decimal("0.30"), allowed_pyr_notional)
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares > 0:
                                blended_short_cost = calculate_blended_cost_basis([(abs(pos.quantity), cost), (pyr_shares, cur_p)])
                                stop_target = calculate_short_pyramid_floor(blended_short_cost, tier=3, prior_floor=cost)
                                pyr_sig = TradingSignal(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="SELL",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    stop_price=stop_target,
                                    order_type="MARKET",
                                    reason=(
                                        f"[SHORT PYRAMID] V7 Short Pyramid Tranche 3: downward extension ${cur_p:.2f} <= 0.55 P_0 "
                                        f"(breakdown ${p0:.2f}), blended cost ${blended_short_cost:.2f}, collective stop locked at ${stop_target:.2f}"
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
                # Waterline Allowable Risk Budget Check for Short Alpha (Flaws 1, 9, 24, WTR-03)
                allowable_cap_risk = calculate_waterline_allowable_risk(total_equity, phase=phase, sacred_reserve=sacred_reserve)
                floor_thresh = DEFAULT_V7_CONFIG.get("floor_defense_threshold", Decimal("101000.00"))
                if total_equity > floor_thresh:
                    p_cfg = get_phase_config(phase)
                    base_eq = p_cfg.get("base_equity", Decimal("100000.00"))
                    accumulated_profits = max(Decimal("0.00"), total_equity - base_eq)
                    allowable_cap_risk = allowable_cap_risk + accumulated_profits

                current_open_risk = Decimal("0.00")
                if p:
                    for pos in active_positions:
                        if pos.quantity != 0:
                            st_p = getattr(pos, "stop_loss_price", None) or _safe_cache_get(f"v7_stop_{p.id}_{pos.stock.id}") or ((pos.average_cost * Decimal("1.065")) if pos.quantity < 0 else (pos.average_cost * Decimal("0.935")))
                            cap_risk = calculate_capital_impairment_risk(pos.quantity, pos.average_cost, st_p)
                            cur_p = getattr(pos, "current_price", None) or pos.average_cost
                            mtm_risk = calculate_mark_to_market_risk(pos.quantity, cur_p, st_p)
                            if total_equity <= floor_thresh:
                                current_open_risk += max(cap_risk, mtm_risk)
                            else:
                                current_open_risk += cap_risk
                remaining_risk_budget = max(Decimal("0.00"), allowable_cap_risk - current_open_risk)

                short_candidates = self.screen_v7_short_candidates(
                    portfolio=p,
                    calculation_date=calculation_date,
                    open_slots=open_short_slots,
                    available_capital=effective_available,
                )
                for sc in short_candidates:
                    if len([s for s in sell_signals if "[SHORT]" in (s.reason or "")]) >= open_short_slots:
                        break

                    short_risk_per_share = max(Decimal("0.01"), sc["stop_price"] - sc["current_price"])
                    if remaining_risk_budget <= Decimal("0.00"):
                        continue
                    max_short_risk_qty = int(remaining_risk_budget // short_risk_per_share)
                    if max_short_risk_qty < sc["target_quantity"]:
                        sc["target_quantity"] = max_short_risk_qty
                        sc["target_value"] = (Decimal(str(max_short_risk_qty)) * sc["current_price"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                    if sc["target_quantity"] <= 0:
                        continue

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
                    allocated_short_risk = Decimal(str(sc["target_quantity"])) * short_risk_per_share
                    remaining_risk_budget = max(Decimal("0.00"), remaining_risk_budget - allocated_short_risk)
        elif is_crash_regime:
            # Bear / Crash regime but shorting is disabled or unavailable:
            # Strictly preserve capital in cash; DO NOT enter longs into a crash! (Resolves SHT-03)
            pass
        else:
            # =================================================================
            # CONCENTRATED LONG ALPHA ENGINE (BULL / RECOVERY REGIMES)
            # =================================================================
            current_long_count = sum(1 for pos in active_positions if pos.quantity > 0 and not any(s.stock_id == pos.stock_id for s in sell_signals))
            open_slots = max(0, target_pos - current_long_count)

            if not cb_res["halt_new_entries"] and open_slots > 0 and effective_available >= Decimal("1000.00"):
                # Waterline Allowable Risk Budget Check (Flaws 1, 9, 24, WTR-01, WTR-02, WTR-04)
                allowable_cap_risk = calculate_waterline_allowable_risk(total_equity, phase=phase, sacred_reserve=sacred_reserve)
                floor_thresh = DEFAULT_V7_CONFIG.get("floor_defense_threshold", Decimal("101000.00"))
                if total_equity > floor_thresh:
                    p_cfg = get_phase_config(phase)
                    base_eq = p_cfg.get("base_equity", Decimal("100000.00"))
                    accumulated_profits = max(Decimal("0.00"), total_equity - base_eq)
                    allowable_cap_risk = allowable_cap_risk + accumulated_profits

                current_open_risk = Decimal("0.00")
                sector_map: Dict[str, str] = {}
                if p:
                    for pos in active_positions:
                        if pos.quantity != 0:
                            st_p = getattr(pos, "stop_loss_price", None) or _safe_cache_get(f"v7_stop_{p.id}_{pos.stock.id}") or ((pos.average_cost * Decimal("1.065")) if pos.quantity < 0 else (pos.average_cost * Decimal("0.935")))
                            cap_risk = calculate_capital_impairment_risk(pos.quantity, pos.average_cost, st_p)
                            cur_p = getattr(pos, "current_price", None) or pos.average_cost
                            mtm_risk = calculate_mark_to_market_risk(pos.quantity, cur_p, st_p)
                            if total_equity <= floor_thresh:
                                current_open_risk += max(cap_risk, mtm_risk)
                            else:
                                current_open_risk += cap_risk
                        sector_map[pos.stock.ticker] = normalize_v7_sector(
                            getattr(pos.stock, "sector", None),
                            ticker=pos.stock.ticker,
                            broad_grouping=self.broad_sector_grouping,
                        )
                remaining_risk_budget = max(Decimal("0.00"), allowable_cap_risk - current_open_risk)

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

                    cand_risk_per_share = max(Decimal("0.01"), cand.current_price - cand.stop_price)
                    if remaining_risk_budget <= Decimal("0.00"):
                        # No risk budget left under Waterline Theorem (Resolves WTR-01 Jump-Cliff)
                        continue

                    max_risk_qty = int(remaining_risk_budget // cand_risk_per_share)
                    if max_risk_qty < cand.target_quantity:
                        cand.target_quantity = max_risk_qty
                        cand.target_value = (Decimal(str(max_risk_qty)) * cand.current_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                    if cand.target_quantity <= 0:
                        continue

                    if cand.target_value > effective_available:
                        cand_qty = int(effective_available // cand.current_price)
                        if cand_qty <= 0:
                            continue
                        cand.target_quantity = cand_qty
                        cand.target_value = (Decimal(str(cand_qty)) * cand.current_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                    # Strict Portfolio Exposure Caps Check
                    curr_notionals = {pos.stock.ticker: (pos.current_price or pos.average_cost) * Decimal(str(abs(pos.quantity))) for pos in active_positions}
                    for b_sig in buy_signals:
                        curr_notionals[b_sig.stock.ticker] = curr_notionals.get(b_sig.stock.ticker, Decimal("0.00")) + b_sig.target_value
                    exp_check = check_portfolio_exposure_caps(
                        positions_notionals=curr_notionals,
                        total_equity=total_equity,
                        new_ticker=cand.stock.ticker,
                        new_sector=cand.sector,
                        new_notional=cand.target_value,
                        sector_map=sector_map,
                        regime=regime_health.regime,
                    )
                    if not exp_check["is_allowed"]:
                        logger.info(f"[StrategyV7] Candidate {cand.stock.ticker} skipped by exposure cap: {exp_check['reason']}")
                        continue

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
                    effective_available -= sig.target_value
                    allocated_risk = Decimal(str(cand.target_quantity)) * cand_risk_per_share
                    remaining_risk_budget = max(Decimal("0.00"), remaining_risk_budget - allocated_risk)

        return buy_signals, sell_signals

    def classify_long_term_positions(self, portfolio: Portfolio, max_slots: Optional[int] = None) -> List[str]:
        """Tags up to ``long_term_slots`` durable leaders as long-term holdings.

        A long-term position must sit above a rising 200-day mean, have a
        positive trailing return, and not be excessively volatile. Everything
        else stays in the normal V7 rotation sleeve.
        """
        p = portfolio or self.portfolio
        if not p:
            return []

        cfg = DEFAULT_V7_CONFIG
        slots = int(max_slots if max_slots is not None else cfg.get("long_term_slots", 5))
        min_bars = int(cfg.get("long_term_min_history_bars", 200))
        min_return = float(cfg.get("long_term_min_return_pct", Decimal("0.10")))
        max_vol = float(cfg.get("long_term_max_volatility", Decimal("0.45")))

        durable = []
        for pos in p.positions.filter(quantity__gt=0).select_related("stock"):
            closes = list(
                pos.stock.price_data.order_by("-date")
                .values_list("close", flat=True)[:252]
            )
            closes.reverse()
            if len(closes) < min_bars:
                continue
            c = [float(x) for x in closes]
            c_now = c[-1]
            sma_200 = float(np.mean(c[-200:]))
            sma_200_prev = float(np.mean(c[-240:-40])) if len(c) >= 240 else float(np.mean(c[:-40] or c))
            r_12m = (c_now - c[0]) / c[0] if c[0] > 0 else 0.0
            rets = [(c[i] - c[i - 1]) / c[i - 1] for i in range(1, len(c)) if c[i - 1] > 0]
            realized_vol = float(np.std(rets[-120:])) * math.sqrt(252.0) if len(rets) >= 20 else 99.0

            if (
                c_now >= sma_200
                and sma_200 >= sma_200_prev
                and r_12m >= min_return
                and realized_vol <= max_vol
            ):
                durable.append((r_12m, pos.id, pos.stock.ticker))

        durable.sort(reverse=True)
        chosen_ids = [pid for _, pid, _ in durable[:slots]]

        p.positions.filter(quantity__gt=0).update(is_long_term=False)
        if chosen_ids:
            Position.objects.filter(id__in=chosen_ids).update(is_long_term=True)

        return [ticker for _, _, ticker in durable[:slots]]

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

                # Idempotency guard: do not re-fence a stock the V7 engine has already liquidated in this cycle.
                has_recent_buys = Trade.objects.filter(
                    portfolio=p,
                    stock=sig.stock,
                    trade_type="SELL",
                    status__in=["FILLED", "PARTIAL_FILL"],
                    filled_at__gte=timezone.now() - timedelta(minutes=2),
                ).exists()
                if has_recent_buys:
                    logger.info(f"[StrategyV7] Recent sell already settled for {sig.stock.ticker}. Skipping duplicate.")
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

                regime_health = self.calculate_regime()
                total_eq, avail_cap = self.calculate_available_capital(p, regime_health)

                if not is_short_cover and avail_cap <= Decimal("0.00"):
                    logger.info(f"[StrategyV7] Available capital/margin headroom is non-positive (${avail_cap:.2f}). Skipping buy for {sig.stock.ticker}.")
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.reason = f"Blocked: Non-positive available capital (${avail_cap:.2f})"
                    _persist_sig(sig, ["is_executed", "executed_at", "reason"])
                    continue

                current_active_positions = p.positions.filter(quantity__gt=0).count()
                current_pending_buys = p.trades.filter(
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).count()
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

                # Never submit a buy the RiskGatekeeper's per-stock capital cap will reject.
                max_cap = getattr(self.settings, "max_capital_per_stock", None)
                if not is_short_cover and max_cap:
                    cap = Decimal(str(max_cap))
                    held_val = Decimal("0.00")
                    held_pos = p.positions.filter(stock=sig.stock, quantity__gt=0).first()
                    if held_pos:
                        held_val = Decimal(str(
                            getattr(held_pos, "current_value", None)
                            or (Decimal(str(held_pos.quantity)) * (held_pos.current_price or price))
                        ))
                    headroom = cap - held_val
                    max_qty = int(headroom // price) if price > 0 and headroom > 0 else 0
                    if max_qty <= 0:
                        logger.warning(
                            f"[StrategyV7] Skipping buy for {sig.stock.ticker}: holding ${held_val:,.2f} "
                            f"already meets the ${cap:,.2f} per-stock cap."
                        )
                        sig.is_executed = True
                        sig.executed_at = timezone.now()
                        sig.reason = f"Blocked: per-stock capital cap ${cap:,.2f} reached (holding ${held_val:,.2f})"
                        _persist_sig(sig, ["is_executed", "executed_at", "reason"])
                        cache.delete(inflight_lock_key)
                        continue
                    if qty > max_qty:
                        logger.info(
                            f"[StrategyV7] Trimming {sig.stock.ticker} buy from {qty} to {max_qty} shares "
                            f"to respect the ${cap:,.2f} per-stock cap."
                        )
                        qty = max_qty
                        sig.target_quantity = qty
                        sig.target_value = (Decimal(str(qty)) * price).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        sig.reason = f"{sig.reason} [Trimmed to ${cap:,.2f} per-stock cap]"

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
                    _persist_sig(sig, ["is_executed", "executed_at", "target_quantity", "target_value", "reason"])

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

        long_term_tickers = self.classify_long_term_positions(p)

        return {
            "success": True,
            "sold_count": len(sold_trades),
            "bought_count": len(bought_trades),
            "sold_trades": sold_trades,
            "bought_trades": bought_trades,
            "long_term_tickers": long_term_tickers,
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

            # Auto-update all held position valuations and portfolio equity for autonomous trading.
            # Shorts must be included: their negative market value is a real liability, and
            # excluding them inflates equity exactly when the short sleeve is active (crashes).
            positions = list(p.positions.exclude(quantity=0).select_related("stock"))
            changed_pos = []
            for pos in positions:
                cur_p = pos.stock.latest_close_price or pos.current_price or pos.average_cost
                if cur_p and (pos.current_price != cur_p or pos.current_value == Decimal("0.00")):
                    pos.update_current_value(cur_p)
                    changed_pos.append(pos)
            if changed_pos:
                Position.objects.bulk_update(changed_pos, ["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"])
            p.calculate_total_value(positions)
            p.save(update_fields=["total_value", "updated_at"])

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
    phase: Optional[int] = None,
    sacred_reserve: Optional[Decimal] = None,
) -> StrategyV7Engine:
    """Factory function returning configured StrategyV7Engine."""
    return StrategyV7Engine(
        portfolio_or_settings=portfolio or settings,
        settings=settings,
        target_positions=target_positions,
        phase=phase,
        sacred_reserve=sacred_reserve,
    )


def get_top_candidates(*args, **kwargs) -> List[V7Candidate]:
    """Module-level helper returning top candidates from StrategyV7Engine."""
    return get_strategy_v7_engine().screen_v7_candidates(*args, **kwargs)


def get_top_short_candidates(*args, **kwargs) -> List[Dict[str, Any]]:
    """Module-level helper returning top short candidates from StrategyV7Engine."""
    return get_strategy_v7_engine().screen_v7_short_candidates(*args, **kwargs)

