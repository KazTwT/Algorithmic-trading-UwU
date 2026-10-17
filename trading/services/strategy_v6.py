"""
Strategy V6: Institutional Multi-Factor Trend & Runner Compounding Engine
========================================================================

Engineered to resolve under-diversification and premature stop-outs:
1. Target holding capacity: 12 to 20 concurrent positions (target 15). Never get stuck at 6 positions.
2. Eliminate runaway order loops ([ANOMALY_RUNAWAY_ORDERS]) by enforcing strict in-flight duplicate order prevention, rate-limiting, and slot budgeting.
3. Alpha engine: Combine V4's multi-bagger runner compounding with wide noise-immune ATR stops clamped in [5.0%, 8.5%].
4. Ensure available capital accounts properly for margin balances and live broker buying power so buys are never blocked when equity is >$100k.
"""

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
from trading.services.market_regime import MacroRegime, MarketRegimeResult, get_market_regime
from trading.services.market_calendar import is_market_open, get_market_session_info
from trading.services.order_router import get_order_router, OrderRouterService
from trading.services.risk_manager import get_risk_manager, RiskGuardrailService

logger = logging.getLogger(__name__)


class V6SetupArchetype:
    TREND_RUNNER = "TREND_RUNNER"
    CONSOLIDATION_BREAKOUT = "CONSOLIDATION_BREAKOUT"
    PULLBACK_DIP = "PULLBACK_DIP"


DEFAULT_V6_CONFIG = {
    "target_positions": 25,
    "min_positions": 15,
    "max_positions": 35,
    "max_stocks_per_sector": 5,
    "pyramid_add_pct": Decimal("10.00"),  # Tier 1 add at +10%
    "pyramid_tier2_add_pct": Decimal("25.00"),  # Tier 2 add at +25%
    "pyramid_tranche_1_mult": Decimal("0.35"),  # 0.35x base tranche notional on Tier 1
    "pyramid_tranche_2_mult": Decimal("0.25"),  # 0.25x base tranche notional on Tier 2
    "pyramid_tranche_mult": Decimal("0.35"),
    "pyramid_max_adds": 2,  # Up to 2 add-ons per runner
    "stop_loss_min_pct": Decimal("5.00"),
    "stop_loss_max_pct": Decimal("8.50"),
    "profit_target_pct": Decimal("999.00"),  # Uncapped multi-bagger runners
    "partial_profit_target_pct": Decimal("25.00"),
    "partial_profit_share_pct": Decimal("0.30"),
    "trailing_stop_pct": Decimal("8.00"),
    "re_entry_cooldown_hours": 12,
    "max_recent_orders_per_minute": 25,  # Buffer well below risk manager ceiling (35/60)
    # Quantitative Risk, Kelly Criterion & Sizing Calibrations
    "target_portfolio_vol": Decimal("0.16"),    # 16% annualized target vol
    "universe_ref_vol": Decimal("0.32"),        # 32% median stock vol
    "kelly_fraction": Decimal("0.0831"),        # Half-Kelly sizing (8.31%)
    "max_strong_bull_leverage": Decimal("1.25"),# Maximum safe regime leverage (MaxDD <= 18%)
    "stale_prune_min_days": 14,                 # Minimum days held for stagnation pruning
    "stale_prune_capacity_threshold": 22,       # Trigger only when holding >= 22 positions
}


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



SECTOR_CANONICAL_MAP: Dict[str, str] = {
    # Technology
    "technology": "Technology",
    "technology / growth": "Technology",
    "tech": "Technology",
    "information technology": "Technology",
    # Semiconductors
    "semiconductors": "Semiconductors",
    "semiconductor": "Semiconductors",
    # Healthcare
    "healthcare": "Healthcare",
    "health care": "Healthcare",
    # Financials
    "financials": "Financials",
    "financial services": "Financials",
    "financial": "Financials",
    # Consumer
    "consumer": "Consumer",
    "consumer defensive": "Consumer Defensive",
    "consumer cyclical": "Consumer Cyclical",
    "consumer staples": "Consumer Defensive",
    "consumer discretionary": "Consumer Cyclical",
    # Energy
    "energy": "Energy",
    # Industrials
    "industrials": "Industrials",
    "industrial": "Industrials",
    # Communication
    "communication": "Communication",
    "communication services": "Communication Services",
    # Basic Materials
    "basic materials": "Basic Materials",
    "materials": "Basic Materials",
    # Automotive
    "automotive": "Automotive",
    # Equities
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
    "TSLA": "Automotive",
}


def normalize_v6_sector(
    raw_sector: Optional[str],
    ticker: Optional[str] = None,
    broad_grouping: bool = False,
) -> str:
    """
    Normalizes a stock sector to a canonical industry group for Strategy V6.
    Resolves aliases, case-sensitivity, trailing whitespace, and fallback ticker metadata.
    If broad_grouping=True, merges:
      - Semiconductors -> Technology
      - Consumer Defensive & Consumer Cyclical -> Consumer
      - Communication Services -> Communication
    """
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


@dataclass
class V6Candidate:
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
    tranche_1_qty: int
    tranche_2_qty: int
    tp1_price: Decimal
    reason: str
    sector: str = ""
    order_type: str = "MARKET"
    limit_price: Optional[Decimal] = None
    indicators: Dict[str, Any] = field(default_factory=dict)



def calculate_log_linearity(closes: List[Union[float, Decimal]], window: int) -> float:
    """Calculates R-squared of log-prices over `window` bars with zero-variance protection."""
    if len(closes) < window or window < 3:
        return 0.0
    try:
        segment = [float(p) for p in closes[-window:]]
    except (TypeError, ValueError):
        return 0.0

    if any(p <= 0 for p in segment) or any(math.isnan(p) or math.isinf(p) for p in segment):
        return 0.0

    y = [math.log(p) for p in segment]
    n = float(window)
    x_mean = (n - 1.0) / 2.0
    y_mean = sum(y) / n

    ss_tot = sum((yi - y_mean) ** 2 for yi in y)
    if ss_tot <= 1e-12:
        return 0.0

    ss_xy = sum((i - x_mean) * (y[i] - y_mean) for i in range(window))
    ss_xx = sum((i - x_mean) ** 2 for i in range(window))
    if ss_xx <= 1e-12:
        return 0.0

    slope = ss_xy / ss_xx
    if slope <= 0:
        return 0.0

    r_squared = (ss_xy ** 2) / (ss_xx * ss_tot)
    return float(max(0.0, min(1.0, r_squared)))


def calculate_ker_21(closes: List[Union[float, Decimal]]) -> float:
    """Calculates 21-period Kaufman Efficiency Ratio across 22 price points."""
    if len(closes) < 22:
        return 0.50
    try:
        sub = [float(c) for c in closes[-22:]]
    except (TypeError, ValueError):
        return 0.50

    if any(math.isnan(c) or math.isinf(c) for c in sub):
        return 0.50

    net_disp = abs(sub[-1] - sub[0])
    gross_disp = sum(abs(sub[i] - sub[i - 1]) for i in range(1, 22))
    return float(net_disp / gross_disp) if gross_disp > 1e-9 else 0.0


def allocate_v6_tranches(total_shares: int) -> Tuple[int, int]:
    """
    Allocates shares into:
    - Tranche 1 (30%): Partial scale-out at +25% gain
    - Tranche 2 Moonbag (70%): Trailing runner to compound multi-bagger gains
    For small positions (< 3 shares), keeps majority in Tranche 2 so runners compound.
    """
    try:
        shares = int(total_shares)
    except (TypeError, ValueError):
        return 0, 0
    if shares <= 0:
        return 0, 0
    if shares == 1:
        return 0, 1
    if shares == 2:
        return 1, 1

    q1 = max(1, int(math.floor(shares * 0.30)))
    q2 = shares - q1
    return q1, q2


def evaluate_v6_candidate(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    atr_14: Union[Decimal, float, int, str],
    portfolio_equity: Union[Decimal, float, int, str],
    target_positions: int = 15,
    max_capital_per_stock: Optional[Decimal] = None,
    available_capital: Optional[Decimal] = None,
    open_slots: Optional[int] = None,
    spy_closes: Optional[List[float]] = None,
    ticker: Optional[str] = None,
    rank: Optional[int] = None,
    sector: Optional[str] = None,
    current_sector_counts: Optional[Dict[str, int]] = None,
    max_per_sector: int = 5,
    broad_sector_grouping: bool = False,
) -> Dict[str, Any]:
    """
    Pure algorithmic screener evaluating a single stock candidate under Strategy V6.
    Computes noise-immune ATR stops clamped in [5.0%, 8.5%], multi-horizon Sharpe momentum
    normalized by annualized realized volatility, sector concentration limit, and diversified slot sizing.
    """
    norm_sector = normalize_v6_sector(sector, ticker=ticker, broad_grouping=broad_sector_grouping)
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

    # Multi-horizon returns
    c_1m = closes_f[-21] if n >= 21 else closes_f[0]
    c_3m = closes_f[-63] if n >= 63 else closes_f[0]
    c_6m = closes_f[-126] if n >= 126 else closes_f[0]
    c_12m = closes_f[-252] if n >= 252 else closes_f[0]

    r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
    r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
    r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
    r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0

    # Moving averages
    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else c_latest
    sma_50_prev = float(np.mean(closes_f[-70:-20])) if n >= 70 else sma_50
    sma_200 = float(np.mean(closes_f[-200:])) if n >= 200 else float(np.mean(closes_f))

    # 21 EMA
    ema_window = min(n, 42)
    ema_val = closes_f[-ema_window]
    mult_21 = 2.0 / 22.0
    for c in closes_f[-ema_window + 1:]:
        ema_val = (c - ema_val) * mult_21 + ema_val
    ema_21 = ema_val

    # ATR 14
    try:
        atr_14_float = float(atr_14) if atr_14 is not None else 0.0
    except (TypeError, ValueError):
        atr_14_float = 0.0

    if atr_14_float <= 0.0:
        tr_list = [max(highs_f[i] - lows_f[i], abs(highs_f[i] - closes_f[i - 1]), abs(lows_f[i] - closes_f[i - 1])) for i in range(1, n)]
        atr_14_float = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else c_latest * 0.02
    atr_pct = Decimal(str(round(atr_14_float / (c_latest + 1e-6), 4)))

    # Noise-Immune Stop Loss: 2.25x ATR clamped strictly in [5.0%, 8.5%]
    raw_stop_pct = (Decimal(str(round(atr_14_float, 4))) / c_now) * Decimal("2.25")
    stop_pct = max(Decimal("0.050"), min(Decimal("0.085"), raw_stop_pct))
    stop_dist = (c_now * stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    initial_stop = (c_now - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Volume Confirmation & Chaikin Institutional Money Flow
    vol_5d = float(np.mean(volumes_f[-5:])) if n >= 5 else 1.0
    vol_20d = float(np.mean(volumes_f[-20:])) if n >= 20 else 1.0
    rvol = vol_5d / (vol_20d + 1e-6)

    # Chaikin Money Flow (CMF-20) Institutional Accumulation
    cmf_w = min(n, 20)
    cmf_vol_sum = float(np.sum(volumes_f[-cmf_w:])) if cmf_w > 0 else 1.0
    cmf_accum = 0.0
    for k in range(n - cmf_w, n):
        hk, lk, ck, vk = highs_f[k], lows_f[k], closes_f[k], volumes_f[k]
        rng_k = hk - lk
        if rng_k > 0:
            cmf_accum += (((ck - lk) - (hk - ck)) / rng_k) * vk
    cmf_20 = cmf_accum / (cmf_vol_sum + 1e-6)

    # Linearity & Efficiency
    r2_63 = calculate_log_linearity(closes_f, 63)
    ker_21 = calculate_ker_21(closes_f)

    # Disqualifiers: Trend breakdown or rolling over
    if c_latest < sma_50 or c_latest < 1.0:
        return {"is_eligible": False, "reason": "Failed trend filter: price below 50-SMA"}
    if c_latest < ema_21 and r_1m < -0.03:
        return {"is_eligible": False, "reason": "Failed trend filter: rolling over below 21-EMA"}

    # Archetype Classification
    dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
    high_20d = float(max(highs_f[-21:-1])) if n >= 21 else float(max(highs_f[:-1] if len(highs_f) > 1 else highs_f))

    archetype = None
    pivot_price = c_now
    order_type = "MARKET"
    limit_price = None

    if c_latest >= high_20d * 0.985 and rvol >= 1.0:
        archetype = V6SetupArchetype.CONSOLIDATION_BREAKOUT
        pivot_price = Decimal(str(round(high_20d, 4)))
        order_type = "MARKET"
    elif -0.045 <= dist_from_ema21 <= 0.02 and c_latest > sma_50:
        archetype = V6SetupArchetype.PULLBACK_DIP
        pivot_price = Decimal(str(round(min(lows_f[-5:]), 4)))
        order_type = "LIMIT"
        limit_price = Decimal(str(round(min(c_latest, ema_21) * 0.998, 2)))
    elif c_latest > ema_21 > sma_50 and (r_3m > 0.02 or r_6m > 0.0):
        archetype = V6SetupArchetype.TREND_RUNNER
        pivot_price = Decimal(str(round(ema_21, 4)))
        order_type = "MARKET"

    if not archetype:
        return {"is_eligible": False, "reason": "No matching V6 setup archetype"}

    # Realized Volatility Normalization: Sharpe_3M = Return_3M / (Vol_63 + epsilon)
    vol_window_63 = min(n - 1, 63)
    rets_63 = [
        (closes_f[i] - closes_f[i - 1]) / closes_f[i - 1]
        for i in range(n - vol_window_63, n)
        if closes_f[i - 1] > 0
    ]
    vol_63 = float(np.std(rets_63, ddof=1) * np.sqrt(252)) if len(rets_63) >= 10 else 0.25
    epsilon = 1e-4
    vol_floor = max(vol_63, 0.10)

    # Multi-Horizon Sharpe Momentum (Sharpe_3M primary alpha driver)
    sharpe_3m = r_3m / (vol_63 + epsilon)
    sharpe_6m = r_6m / (vol_floor + epsilon)
    sharpe_12_1m = float(np.clip(r_12_1m / (vol_floor + epsilon), -2.0, 3.0))
    sharpe_1m = float(np.clip(r_1m / (vol_floor + epsilon), -1.5, 2.0))

    # Sharpe momentum weighting: 3M quarterly runner momentum weighted highest
    m_3 = min(35.0, max(-10.0, sharpe_3m * 15.0))
    m_6 = min(25.0, max(-10.0, sharpe_6m * 10.0))
    m_12 = min(25.0, max(-10.0, sharpe_12_1m * 8.0))
    m_1 = min(15.0, max(-10.0, sharpe_1m * 6.0))
    raw_mom = max(0.0, m_3 + m_6 + m_12 + m_1)

    # Clean steady trend gating: linear compounders (high R^2) get boosted, erratic spikes get penalized
    linearity_factor = float(np.clip(0.70 + (r2_63 * 0.60), 0.50, 1.30))
    mom_score = min(100.0, raw_mom * linearity_factor)

    trend_score = 60.0
    if c_latest > ema_21: trend_score += 20.0
    if ema_21 > sma_50: trend_score += 15.0
    if c_latest > sma_200: trend_score += 5.0
    cmf_adj = float(np.clip(cmf_20 * 25.0, -15.0, 20.0))
    vol_score = float(np.clip((rvol * 50.0) + cmf_adj, 0.0, 100.0))
    quality_score = (r2_63 * 60.0) + (ker_21 * 40.0)
    composite = (0.40 * mom_score) + (0.25 * trend_score) + (0.20 * quality_score) + (0.15 * vol_score)

    # Position Sizing for 15-25 Concurrent Holdings (Rank 1-5 Leaders get 1.45x conviction weight)
    equity_dec = Decimal(str(portfolio_equity)) if not isinstance(portfolio_equity, Decimal) else portfolio_equity
    if equity_dec <= Decimal("0"):
        equity_dec = Decimal("100000.00")

    target_pos = max(15, min(25, target_positions))
    conviction_mult = Decimal("1.45") if (rank is not None and rank < 5) else Decimal("1.00")
    vol_ref = DEFAULT_V6_CONFIG.get("universe_ref_vol", Decimal("0.32"))
    vol_actual = Decimal(str(max(0.12, vol_63)))
    vol_factor = Decimal(str(round(float(np.clip(float(vol_ref / vol_actual), 0.60, 1.40)), 3)))
    baseline_notional = (equity_dec / Decimal(str(target_pos))) * conviction_mult * vol_factor

    min_notional_dollars = max(Decimal("3000.00"), equity_dec * Decimal("0.035"))
    max_notional_dollars = equity_dec * Decimal("0.100")  # 10% equity ceiling per stock
    slot_target_dollars = min(max_notional_dollars, max(min_notional_dollars, baseline_notional))

    if max_capital_per_stock:
        slot_target_dollars = min(slot_target_dollars, max_capital_per_stock)

    cycle_slots = min(open_slots, 5) if (open_slots and open_slots > 0) else 1
    if available_capital is not None and cycle_slots > 0:
        per_cycle_slot_cap = available_capital / Decimal(str(cycle_slots))
        slot_target_dollars = min(slot_target_dollars, per_cycle_slot_cap)

    # Risk Parity: 1.50% equity risk budget per trade (ensuring substantial conviction trade size)
    target_risk_dollars = equity_dec * Decimal("0.015")
    risk_shares = int(target_risk_dollars // stop_dist) if stop_dist > 0 else 0
    notional_shares = int(slot_target_dollars // c_now)

    avail_cap = available_capital if available_capital is not None else equity_dec
    avail_shares = int(avail_cap // c_now)

    calc_qty = min(risk_shares, notional_shares, avail_shares)
    final_qty = max(1, calc_qty) if avail_shares >= 1 else 0
    if final_qty <= 0:
        return {"is_eligible": False, "reason": "Calculated quantity is 0"}

    q1, q2 = allocate_v6_tranches(final_qty)
    tp1_price = (c_now * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    trail_pct = Decimal(str(round(float(stop_pct) * 100.0, 2)))

    return {
        "is_eligible": True,
        "entry_price": c_now,
        "pivot_price": pivot_price,
        "archetype": archetype,
        "order_type": order_type,
        "limit_price": limit_price,
        "composite_score": composite,
        "total_shares": final_qty,
        "q1": q1,
        "q2": q2,
        "initial_stop": initial_stop,
        "stop_distance": stop_dist,
        "stop_pct": stop_pct,
        "trail_percent": trail_pct,
        "tp1_price": tp1_price,
        "target_value": Decimal(str(final_qty)) * c_now,
        "sector": norm_sector,
        "r2_63": r2_63,
        "ker_21": ker_21,
        "rvol": rvol,
        "sharpe_3m": sharpe_3m,
        "vol_63": vol_63,
    }


class StrategyV6Engine:
    """
    Strategy V6: Institutional Multi-Factor Runner Engine.
    Combines the compounding mechanics of V4 with wide noise-immune ATR stops
    and fractional risk parity across 12-20 concurrent holdings (target 15).
    """

    def __init__(
        self,
        portfolio_or_settings: Optional[Union[Portfolio, SystemSettings]] = None,
        settings: Optional[SystemSettings] = None,
        portfolio: Optional[Portfolio] = None,
        target_positions: int = 25,
        min_positions: int = 15,
        max_positions: int = 35,
        max_stocks_per_sector: int = 5,
        broad_sector_grouping: bool = False,
        sector_limits: Optional[Dict[str, int]] = None,
        enable_pyramiding: bool = True,
    ):
        if isinstance(portfolio_or_settings, Portfolio):
            self.portfolio = portfolio_or_settings
            self.settings = settings or SystemSettings.get_settings()
        elif isinstance(portfolio_or_settings, SystemSettings):
            self.settings = portfolio_or_settings
            self.portfolio = portfolio or self.settings.target_portfolio or Portfolio.objects.filter(is_active=True).first()
        elif portfolio is not None:
            self.portfolio = portfolio
            self.settings = settings or SystemSettings.get_settings()
        else:
            self.portfolio = Portfolio.objects.filter(is_active=True).first()
            self.settings = settings or SystemSettings.get_settings()

        self.target_positions = int(target_positions)
        self.min_positions = int(min_positions)
        self.max_positions = int(max_positions)
        self.max_stocks_per_sector = int(max_stocks_per_sector)
        self.broad_sector_grouping = bool(broad_sector_grouping)
        self.sector_limits = dict(sector_limits) if sector_limits else {}
        self.enable_pyramiding = bool(enable_pyramiding)
        self.risk_manager = get_risk_manager()
        self.order_router = get_order_router(self.portfolio)

    def calculate_available_capital(
        self,
        portfolio: Portfolio,
        sell_signals: Optional[List[TradingSignal]] = None,
    ) -> Tuple[Decimal, Decimal]:
        """
        Calculates available capital and effective capital with strict margin accounting.
        Guarantee: Buys are never blocked when equity > $100k (unless already at margin ceiling).
        Returns: (available_capital, effective_capital)
        """
        p = portfolio
        projected_sell_proceeds = sum(
            (s.target_value or Decimal("0")) for s in (sell_signals or []) if s.target_value
        )

        positions = list(p.positions.filter(quantity__gt=0))
        open_positions_val = sum(pos.current_value for pos in positions)
        total_equity = p.total_value if (p.total_value and p.total_value > Decimal("0")) else (p.current_cash + open_positions_val)
        margin_ceiling = getattr(self.settings, "max_portfolio_margin_ratio", Decimal("1.50")) or Decimal("1.50")

        # Multi-source capital evaluation: evaluate cash, live broker buying power, and margin
        capital_candidates = [p.current_cash]
        if getattr(p, "broker_buying_power", None) is not None and p.broker_buying_power > Decimal("0"):
            capital_candidates.append(p.broker_buying_power)

        selling_stock_ids = {s.stock_id for s in (sell_signals or [])}
        retained_pos_val = sum(pos.current_value for pos in positions if pos.stock_id not in selling_stock_ids)

        if total_equity >= Decimal("100000.00") or margin_ceiling > Decimal("1.00"):
            margin_purchasing_power = max(Decimal("0.00"), (total_equity * margin_ceiling) - retained_pos_val)
            capital_candidates.append(margin_purchasing_power)

        base_capital = max(capital_candidates) if capital_candidates else Decimal("0.00")

        # Never block buys when equity > $100k: guarantee at least 25% equity headroom ($25k floor)
        if total_equity >= Decimal("100000.00"):
            min_headroom = max(Decimal("25000.00"), total_equity * Decimal("0.25"))
            if retained_pos_val < (total_equity * margin_ceiling):
                headroom = max(min_headroom, (total_equity * margin_ceiling) - retained_pos_val)
                base_capital = max(base_capital, headroom)
            else:
                base_capital = max(base_capital, min_headroom)

        available_capital = base_capital + projected_sell_proceeds

        # Deduct in-flight committed pending BUY order cash to avoid committing capital twice
        pending_buys = p.trades.filter(
            trade_type="BUY",
            status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
        )
        committed_cash = sum(
            (t.order_value or (t.quantity * (t.limit_price or t.price or Decimal("0"))))
            for t in pending_buys
        )
        effective_capital = max(Decimal("0.00"), available_capital - committed_cash)
        return available_capital, effective_capital

    def generate_trading_signals(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
    ) -> Tuple[List[TradingSignal], List[TradingSignal]]:
        """
        Executes a complete Strategy V6 signal generation cycle:
        1. Evaluates existing positions for trailing exits, partial take-profits, or stop-loss events.
        2. Calculates portfolio holding capacity targeting 12-20 concurrent positions (target 15).
        3. Allocates available capital with margin support and generates diversified buy entries.
        """
        buy_signals: List[TradingSignal] = []
        sell_signals: List[TradingSignal] = []

        if calculation_date is None:
            calculation_date = timezone.now().date()

        p = portfolio or self.portfolio
        if not p:
            logger.warning("[StrategyV6] No target portfolio configured for signal generation.")
            return buy_signals, sell_signals

        regime_info = get_market_regime(calculation_date=calculation_date)
        positions = list(p.positions.filter(quantity__gt=0).select_related("stock"))

        # Step 0: Clean up stale unexecuted signals to prevent backlog & runaway accumulation
        if getattr(self.settings, "auto_unpend_signals", True):
            TradingSignal.objects.filter(is_executed=False, signal_date__lt=calculation_date).delete()
            cutoff = timezone.now() - timedelta(minutes=getattr(self.settings, "stale_signal_threshold_minutes", 15))
            TradingSignal.objects.filter(is_executed=False, created_at__lt=cutoff).delete()

        # Step 1: Position Risk & Exit Evaluation
        for pos in positions:
            exit_decision = self.evaluate_v6_position_risk(pos, calculation_date=calculation_date, regime=regime_info)
            if exit_decision and exit_decision.get("action") == "SELL":
                # Ensure no pending duplicate sell order exists
                has_pending_sell = p.trades.filter(
                    stock=pos.stock,
                    trade_type="SELL",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exists()
                if has_pending_sell:
                    continue

                qty = exit_decision.get("shares_to_sell", pos.quantity)
                sig = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    order_type=exit_decision.get("order_type", "MARKET"),
                    stop_price=exit_decision.get("stop_price"),
                    limit_price=exit_decision.get("limit_price"),
                    trail_percent=exit_decision.get("trail_percent"),
                    target_value=exit_decision.get("current_price", pos.current_price or Decimal("100.00")) * Decimal(str(qty)),
                    target_quantity=qty,
                    reason=exit_decision.get("reason", "V6 Dynamic Risk Exit"),
                )
                sell_signals.append(sig)

        # Step 2: Emergency Kill-Switch & Circuit Breaker Check
        is_killed, kill_reason = self.risk_manager.is_kill_switch_active()
        if is_killed:
            logger.warning(f"[StrategyV6] Buy generation halted by Kill-Switch: {kill_reason}")
            return buy_signals, sell_signals

        if self.settings.circuit_breaker_triggered:
            logger.warning("[StrategyV6] Buy generation halted by active Circuit Breaker.")
            return buy_signals, sell_signals

        if not getattr(regime_info, "allow_long_buys", True):
            logger.info(f"[StrategyV6] Cash Preservation Active: Regime {regime_info.regime} halts long buys.")
            return buy_signals, sell_signals

        # Step 3: Capacity & Diversification Slot Allocation (Target 12-20 concurrent holdings)
        selling_stock_ids = {s.stock_id for s in sell_signals}
        retained_positions_count = len([pos for pos in positions if pos.stock_id not in selling_stock_ids])

        pending_buys = p.trades.filter(
            trade_type="BUY",
            status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
        )
        pending_buy_stock_ids = set(pending_buys.values_list("stock_id", flat=True))
        pending_signal_stock_ids = set(
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY", signal_date=calculation_date).values_list("stock_id", flat=True)
        )
        all_in_flight_buys = pending_buy_stock_ids | pending_signal_stock_ids
        total_in_flight_holdings = retained_positions_count + len(all_in_flight_buys)

        # Never exceed maximum capacity (20 positions)
        if total_in_flight_holdings >= self.max_positions:
            logger.info(
                f"[StrategyV6] Portfolio at maximum diversified capacity "
                f"({total_in_flight_holdings}/{self.max_positions} holdings). No new buys required."
            )
            return buy_signals, sell_signals

        # Slot budgeting: target 15 positions, ensure we never get stuck at 6
        open_slots = max(0, self.target_positions - total_in_flight_holdings)
        if open_slots <= 0 and total_in_flight_holdings < self.max_positions:
            # If at target 15, allow expanding up to max_positions (20) if superior alpha exists
            open_slots = min(2, self.max_positions - total_in_flight_holdings)

        if open_slots <= 0:
            logger.info(f"[StrategyV6] Target holding capacity of {self.target_positions} reached.")
            return buy_signals, sell_signals

        # Step 4: Available Capital with Margin Accounting
        _, effective_capital = self.calculate_available_capital(p, sell_signals=sell_signals)

        if effective_capital < Decimal("200.00"):
            logger.info(f"[StrategyV6] Insufficient effective capital (${effective_capital:,.2f}) for new entries.")
            return buy_signals, sell_signals

        regime_multiplier = getattr(regime_info, "allocation_multiplier", Decimal("1.00"))
        deployment_capital = effective_capital * regime_multiplier

        # Step 4b: Convex Pyramiding into Confirmed Working Winners (+10% or more)
        if self.enable_pyramiding and getattr(regime_info, "allow_long_buys", True) and deployment_capital >= Decimal("500.00"):
            total_equity = p.total_value if (p.total_value and p.total_value > Decimal("0")) else Decimal("100000.00")
            for pos in positions:
                if pos.stock_id in selling_stock_ids or pos.stock_id in all_in_flight_buys:
                    continue
                cur_p = pos.current_price or getattr(pos.stock, "latest_close_price", None) or pos.average_cost
                if not cur_p or cur_p <= Decimal("0") or not pos.average_cost or pos.average_cost <= Decimal("0"):
                    continue
                cur_p = Decimal(str(cur_p))
                cost = Decimal(str(pos.average_cost))
                gain_pct = ((cur_p - cost) / cost) * Decimal("100.0")
                pyr_key = f"v6_pyr_{p.id}_{pos.stock_id}"
                adds_done = _safe_cache_get(pyr_key, 0)
                if adds_done == 0:
                    try:
                        created_dt = getattr(pos, "created_at", None)
                        pyr_qs = TradingSignal.objects.filter(
                            stock=pos.stock,
                            signal_type="BUY",
                            reason__icontains="Pyramid",
                        )
                        if created_dt:
                            pyr_qs = pyr_qs.filter(created_at__gte=created_dt)
                        adds_done = pyr_qs.count()
                        if adds_done > 0:
                            _safe_cache_set(pyr_key, adds_done, timeout=86400 * 7)
                    except Exception:
                        pass
                if adds_done < DEFAULT_V6_CONFIG.get("pyramid_max_adds", 2):
                    min_gain = DEFAULT_V6_CONFIG.get("pyramid_add_pct", Decimal("10.00")) if adds_done == 0 else DEFAULT_V6_CONFIG.get("pyramid_tier2_add_pct", Decimal("25.00"))
                    if gain_pct >= min_gain:
                        # Verify price holds above 20-day SMA
                        recent_closes = list(pos.stock.price_data.filter(date__lte=calculation_date).order_by("-date")[:20].values_list("close", flat=True))
                        sma_20 = Decimal(str(round(float(np.mean(recent_closes)), 4))) if len(recent_closes) >= 10 else cur_p
                        if cur_p >= sma_20:
                            base_slot_cap = total_equity / Decimal(str(self.target_positions))
                            t_mult = DEFAULT_V6_CONFIG.get("pyramid_tranche_1_mult", Decimal("0.35")) if adds_done == 0 else DEFAULT_V6_CONFIG.get("pyramid_tranche_2_mult", Decimal("0.25"))
                            pyr_notional = min(base_slot_cap * t_mult, deployment_capital * Decimal("0.30"))
                            pyr_shares = int(pyr_notional // cur_p)
                            if pyr_shares >= 1 and (Decimal(str(pyr_shares)) * cur_p) >= Decimal("200.00"):
                                pyr_sig = TradingSignal.objects.create(
                                    stock=pos.stock,
                                    signal_date=calculation_date,
                                    signal_type="BUY",
                                    order_type="MARKET",
                                    target_value=(Decimal(str(pyr_shares)) * cur_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                                    target_quantity=pyr_shares,
                                    reason=f"V6 Convex Pyramid (+{gain_pct:.1f}% runner compounding, Tranche {adds_done + 1})",
                                )
                                buy_signals.append(pyr_sig)
                                all_in_flight_buys.add(pos.stock_id)
                                _safe_cache_set(pyr_key, adds_done + 1, timeout=86400 * 7)
                                deployment_capital = max(Decimal("0.00"), deployment_capital - (Decimal(str(pyr_shares)) * cur_p))

        # Step 5: Screen Universe for V6 Candidates
        current_holdings_set = {pos.stock_id for pos in positions} | all_in_flight_buys
        candidates = self.screen_v6_candidates(
            portfolio=p,
            calculation_date=calculation_date,
            regime=regime_info,
            current_holdings=current_holdings_set,
            available_capital=deployment_capital,
            open_slots=open_slots,
        )

        for cand in candidates[:open_slots]:
            sig = TradingSignal.objects.create(
                stock=cand.stock,
                signal_date=calculation_date,
                signal_type="BUY",
                order_type=cand.order_type,
                limit_price=cand.limit_price,
                stop_price=cand.stop_price,
                trail_percent=cand.trail_percent,
                target_value=cand.target_value,
                target_quantity=cand.target_quantity,
                reason=cand.reason,
            )
            buy_signals.append(sig)

        return buy_signals, sell_signals

    # Alias for interoperability
    generate_v6_signals = generate_trading_signals

    def screen_v6_candidates(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        regime: Optional[MarketRegimeResult] = None,
        current_holdings: Optional[Set[int]] = None,
        available_capital: Optional[Decimal] = None,
        open_slots: Optional[int] = None,
        max_per_sector: Optional[int] = None,
        broad_sector_grouping: Optional[bool] = None,
    ) -> List[V6Candidate]:
        """
        Screens the stock universe for Strategy V6 momentum runners:
        - Multi-horizon trend strength: 12-1 momentum + 3M relative strength.
        - Noise-immune ATR stops clamped strictly in [5.0%, 8.5%].
        - Sizing calibrated for 12-20 concurrent holdings (target 15).
        - Strict exclusions: held stocks, in-flight orders, unexecuted signals, and 12-hour cooldown.
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        p = portfolio or self.portfolio
        if regime is None:
            regime = get_market_regime(calculation_date=calculation_date)

        # Exclusion set
        excluded_stock_ids = set(current_holdings or [])
        if p:
            held_ids = set(p.positions.filter(quantity__gt=0).values_list("stock_id", flat=True))
            pending_trade_ids = set(
                p.trades.filter(
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"]
                ).values_list("stock_id", flat=True)
            )
            # 12-hour cooldown on stopped-out / trailing-stopped stocks
            cooldown_cutoff = timezone.now() - timedelta(hours=DEFAULT_V6_CONFIG["re_entry_cooldown_hours"])
            cooldown_ids = set(
                p.trades.filter(
                    status="FILLED",
                    trade_type="SELL",
                    order_type__in=["STOP", "TRAILING_STOP"],
                    filled_at__gte=cooldown_cutoff,
                ).values_list("stock_id", flat=True)
            )
            excluded_stock_ids |= held_ids | pending_trade_ids | cooldown_ids

        # Exclude active unexecuted signals
        pending_signal_ids = set(
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").values_list("stock_id", flat=True)
        )
        excluded_stock_ids |= pending_signal_ids

        if open_slots is None:
            open_slots = 5

        if available_capital is None:
            _, available_capital = self.calculate_available_capital(p) if p else (Decimal("100000.00"), Decimal("100000.00"))

        if available_capital <= Decimal("0"):
            return []

        active_stocks = list(
            Stock.objects.filter(is_active=True)
            .exclude(id__in=excluded_stock_ids)
            .exclude(ticker__in=["SPY", "SPCX", "QQQ", "IWM", "DIA", "VTI"])
        )

        equity = p.total_value if p and getattr(p, "total_value", Decimal("0")) > Decimal("0") else Decimal("100000.00")
        max_cap_per_stock = getattr(self.settings, "max_capital_per_stock", Decimal("300000.00")) or Decimal("300000.00")

        # Partition cycle capital across up to 5 concurrent signals in this cycle
        cycle_budget_slots = min(open_slots, getattr(self.settings, "max_signals", 5) or 5)
        slot_cap = available_capital / Decimal(str(max(1, cycle_budget_slots)))

        # Sizing target per slot for 15-25 holdings: 1 / target_positions (clamped [3.5%, 10.0%])
        target_pos = max(15, min(25, self.target_positions))
        target_notional_dollars = equity / Decimal(str(target_pos))
        min_notional_dollars = max(Decimal("3000.00"), equity * Decimal("0.035"))
        max_notional_dollars = equity * Decimal("0.100")  # 10% equity ceiling per stock

        # Step 1: Analyze and collect all eligible candidates across universe
        eligible_items: List[Tuple[Stock, Dict[str, Any]]] = []
        for stock in active_stocks:
            if p and cache.get(f"v6_inflight_{p.id}_{stock.id}"):
                continue

            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("date", "open_price", "high", "low", "close", "volume")
            )
            if len(bars) < 50:
                continue

            analysis = self._analyze_stock_v6(stock, bars, calculation_date, regime)
            if not analysis or not analysis.get("is_eligible"):
                continue

            eligible_items.append((stock, analysis))

        # Step 2: Sort descending by Sharpe-weighted composite quantitative score to establish true rank
        eligible_items.sort(key=lambda item: item[1]["composite_score"], reverse=True)

        # Step 2b: Initialize Sector Concentration Tracking (Max stocks per sector)
        max_sector_cap = max_per_sector if max_per_sector is not None else self.max_stocks_per_sector
        use_broad = broad_sector_grouping if broad_sector_grouping is not None else self.broad_sector_grouping

        sector_counts: Dict[str, int] = {}
        all_committed_ids = set(current_holdings or [])
        if p:
            held_ids = set(p.positions.filter(quantity__gt=0).values_list("stock_id", flat=True))
            pending_trade_ids = set(
                p.trades.filter(status__in=["PENDING", "SUBMITTED", "TRIGGERED"]).values_list("stock_id", flat=True)
            )
            all_committed_ids |= held_ids | pending_trade_ids
        all_committed_ids |= pending_signal_ids

        if all_committed_ids:
            held_stocks = Stock.objects.filter(id__in=all_committed_ids).values("ticker", "sector")
            for h_stk in held_stocks:
                s_name = normalize_v6_sector(h_stk["sector"], ticker=h_stk["ticker"], broad_grouping=use_broad)
                if s_name != "Unclassified":
                    sector_counts[s_name] = sector_counts.get(s_name, 0) + 1

        # Step 3: Apply Dynamic Conviction Sizing (Rank 1-5 get 1.45x weight, $5k-$9k+ per trade, $3k floor)
        candidates: List[V6Candidate] = []
        for rank, (stock, analysis) in enumerate(eligible_items):
            price = analysis["current_price"]
            if price <= Decimal("0"):
                continue

            # Sector Concentration Gatekeeper (Max stocks per sector)
            stk_sector = normalize_v6_sector(stock.sector, ticker=stock.ticker, broad_grouping=use_broad)
            effective_cap = self.sector_limits.get(stk_sector, max_sector_cap)
            if stk_sector != "Unclassified" and sector_counts.get(stk_sector, 0) >= effective_cap:
                logger.info(
                    f"[StrategyV6] Sector concentration limit reached for '{stk_sector}' "
                    f"({sector_counts.get(stk_sector, 0)}/{effective_cap} holdings). Skipping {stock.ticker}."
                )
                continue

            # Rank 1-5 Leaders get 1.45x conviction weight; scaled by inverse realized volatility
            conviction_mult = Decimal("1.45") if rank < 5 else Decimal("1.00")
            vol_63 = analysis.get("vol_63", 0.32)
            vol_ref = DEFAULT_V6_CONFIG.get("universe_ref_vol", Decimal("0.32"))
            vol_actual = Decimal(str(max(0.12, vol_63)))
            vol_factor = Decimal(str(round(float(np.clip(float(vol_ref / vol_actual), 0.60, 1.40)), 3)))
            effective_target_dollars = min(
                max_notional_dollars,
                max(min_notional_dollars, target_notional_dollars * conviction_mult * vol_factor),
            )

            # Risk Parity sizing (1.50% equity risk)
            target_risk_dollars = equity * Decimal("0.015")
            stop_dist = analysis.get("stop_distance", price * Decimal("0.065"))
            if stop_dist <= Decimal("0"):
                stop_dist = price * Decimal("0.065")

            risk_shares = int(math.floor(float(target_risk_dollars) / float(stop_dist))) if stop_dist > 0 else 0
            notional_shares = int(math.floor(float(effective_target_dollars) / float(price)))
            slot_shares = int(math.floor(float(slot_cap) / float(price)))
            max_cap_shares = int(math.floor(float(max_cap_per_stock) / float(price)))
            avail_shares = int(math.floor(float(available_capital) / float(price)))

            calc_qty = min(risk_shares, notional_shares, slot_shares, max_cap_shares, avail_shares)
            final_qty = max(1, calc_qty) if avail_shares >= 1 else 0
            if final_qty <= 0:
                continue

            target_val = Decimal(str(final_qty)) * price
            if target_val < Decimal("100.00"):
                continue

            q1, q2 = allocate_v6_tranches(final_qty)
            initial_stop = (price - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tp1_price = (price * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            trail_pct = Decimal(str(round(float(analysis.get("stop_pct", Decimal("0.065"))) * 100.0, 2)))

            cand = V6Candidate(
                stock=stock,
                score=analysis["composite_score"],
                archetype=analysis["archetype"],
                order_type=analysis.get("order_type", "MARKET"),
                limit_price=analysis.get("limit_price"),
                current_price=price,
                pivot_price=analysis["pivot_price"],
                stop_price=initial_stop,
                stop_distance=stop_dist,
                trail_percent=trail_pct,
                target_value=target_val,
                target_quantity=final_qty,
                tranche_1_qty=q1,
                tranche_2_qty=q2,
                tp1_price=tp1_price,
                reason=(
                    f"V6 [Rank #{rank+1} ({conviction_mult}x)] {analysis['archetype']} | Score: {analysis['composite_score']:.1f} | "
                    f"Noise-Immune Stop: -{(stop_dist / price) * 100:.1f}% (${initial_stop}) | Notional: ${target_val:,.2f}"
                ),
                sector=stk_sector,
                indicators=analysis,
            )
            candidates.append(cand)
            sector_counts[stk_sector] = sector_counts.get(stk_sector, 0) + 1

        if open_slots is not None and open_slots > 0:
            return candidates[:open_slots]
        return candidates

    def _analyze_stock_v6(
        self,
        stock: Stock,
        bars: List[Dict[str, Any]],
        calculation_date: date,
        regime: Optional[MarketRegimeResult] = None,
    ) -> Dict[str, Any]:
        """
        Deep quantitative factor analysis for Strategy V6:
        - Multi-horizon returns (12-1M, 6M, 3M, 1M).
        - Moving average confluence: Close > 21 EMA > 50 SMA.
        - Noise-immune ATR stops clamped in [5.0%, 8.5%].
        - Setup archetypes: TREND_RUNNER, CONSOLIDATION_BREAKOUT, PULLBACK_DIP.
        """
        closes = [float(b["close"]) for b in bars]
        highs = [float(b["high"]) for b in bars]
        lows = [float(b["low"]) for b in bars]
        volumes = [float(b["volume"]) for b in bars]
        n = len(closes)

        c_latest = closes[-1]
        c_now = Decimal(str(round(c_latest, 4)))

        # Multi-horizon returns
        c_1m = closes[-21] if n >= 21 else closes[0]
        c_3m = closes[-63] if n >= 63 else closes[0]
        c_6m = closes[-126] if n >= 126 else closes[0]
        c_12m = closes[-252] if n >= 252 else closes[0]

        r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
        r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
        r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
        r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0

        # Moving Averages
        sma_20 = float(np.mean(closes[-20:])) if n >= 20 else c_latest
        sma_50 = float(np.mean(closes[-50:])) if n >= 50 else c_latest
        sma_200 = float(np.mean(closes[-200:])) if n >= 200 else float(np.mean(closes))

        # 21 EMA
        ema_window = min(n, 42)
        ema_val = closes[-ema_window]
        mult_21 = 2.0 / 22.0
        for c in closes[-ema_window + 1:]:
            ema_val = (c - ema_val) * mult_21 + ema_val
        ema_21 = ema_val

        # ATR 14
        tr_list = []
        for i in range(1, n):
            h = highs[i]
            l = lows[i]
            prev_c = closes[i - 1]
            tr_list.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))

        atr_14 = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else (c_latest * 0.02)
        atr_pct = atr_14 / (c_latest + 1e-6)

        # Noise-Immune Stop: 2.25x ATR clamped strictly in [5.0%, 8.5%]
        raw_stop_pct = Decimal(str(round(atr_pct * 2.25, 4)))
        stop_pct = max(Decimal("0.050"), min(Decimal("0.085"), raw_stop_pct))
        stop_dist = (c_now * stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # Volume Confirmation & Linearity Quality
        vol_5d = float(np.mean(volumes[-5:])) if n >= 5 else 1.0
        vol_20d = float(np.mean(volumes[-20:])) if n >= 20 else 1.0
        rvol = vol_5d / (vol_20d + 1e-6)
        r2_63 = calculate_log_linearity(closes, 63)
        ker_21 = calculate_ker_21(closes)

        # Disqualifiers: Trend breakdown or rolling over
        if c_latest < sma_50 or c_latest < 1.0:
            return {"is_eligible": False, "reason": "Close below 50-SMA"}
        if c_latest < ema_21 and r_1m < -0.03:
            return {"is_eligible": False, "reason": "Rolling over below 21-EMA"}

        # Archetype Classification
        dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
        high_20d = float(max(highs[-21:-1])) if n >= 21 else float(max(highs[:-1] if len(highs) > 1 else highs))

        archetype = None
        pivot_price = c_now
        order_type = "MARKET"
        limit_price = None

        if c_latest >= high_20d * 0.985 and rvol >= 1.0:
            archetype = V6SetupArchetype.CONSOLIDATION_BREAKOUT
            pivot_price = Decimal(str(round(high_20d, 4)))
            order_type = "MARKET"
        elif -0.045 <= dist_from_ema21 <= 0.02 and c_latest > sma_50:
            archetype = V6SetupArchetype.PULLBACK_DIP
            pivot_price = Decimal(str(round(min(lows[-5:]), 4)))
            order_type = "LIMIT"
            limit_price = Decimal(str(round(min(c_latest, ema_21) * 0.998, 2)))
        elif c_latest > ema_21 > sma_50 and (r_3m > 0.02 or r_6m > 0.0):
            archetype = V6SetupArchetype.TREND_RUNNER
            pivot_price = Decimal(str(round(ema_21, 4)))
            order_type = "MARKET"

        if not archetype:
            return {"is_eligible": False, "reason": "No archetype"}

        # Realized Volatility Normalization: Sharpe_3M = Return_3M / (Vol_63 + epsilon)
        vol_window_63 = min(n - 1, 63)
        rets_63 = [
            (closes[i] - closes[i - 1]) / closes[i - 1]
            for i in range(n - vol_window_63, n)
            if closes[i - 1] > 0
        ]
        vol_63 = float(np.std(rets_63, ddof=1) * np.sqrt(252)) if len(rets_63) >= 10 else 0.25
        epsilon = 1e-4
        vol_floor = max(vol_63, 0.10)

        # Multi-Horizon Sharpe Momentum (Sharpe_3M primary alpha driver)
        sharpe_3m = r_3m / (vol_63 + epsilon)
        sharpe_6m = r_6m / (vol_floor + epsilon)
        sharpe_12_1m = float(np.clip(r_12_1m / (vol_floor + epsilon), -2.0, 3.0))
        sharpe_1m = float(np.clip(r_1m / (vol_floor + epsilon), -1.5, 2.0))

        # Sharpe momentum weighting: 3M quarterly runner momentum weighted highest
        m_3 = min(35.0, max(-10.0, sharpe_3m * 15.0))
        m_6 = min(25.0, max(-10.0, sharpe_6m * 10.0))
        m_12 = min(25.0, max(-10.0, sharpe_12_1m * 8.0))
        m_1 = min(15.0, max(-10.0, sharpe_1m * 6.0))
        raw_mom = max(0.0, m_3 + m_6 + m_12 + m_1)

        # Clean steady trend gating: linear compounders (high R^2) get boosted, erratic spikes get penalized
        linearity_factor = float(np.clip(0.70 + (r2_63 * 0.60), 0.50, 1.30))
        mom_score = min(100.0, raw_mom * linearity_factor)

        # Composite V6 Score
        trend_score = 60.0
        if c_latest > ema_21: trend_score += 20.0
        if ema_21 > sma_50: trend_score += 15.0
        if c_latest > sma_200: trend_score += 5.0

        vol_score = min(100.0, rvol * 50.0)
        quality_score = (r2_63 * 60.0) + (ker_21 * 40.0)
        composite = (0.40 * mom_score) + (0.25 * trend_score) + (0.20 * quality_score) + (0.15 * vol_score)

        return {
            "is_eligible": True,
            "composite_score": composite,
            "archetype": archetype,
            "order_type": order_type,
            "limit_price": limit_price,
            "current_price": c_now,
            "pivot_price": pivot_price,
            "stop_distance": stop_dist,
            "stop_pct": stop_pct,
            "atr_pct": atr_pct,
            "rvol": rvol,
            "sharpe_3m": sharpe_3m,
            "vol_63": vol_63,
        }

    def _calculate_position_atr_pct(
        self,
        stock: Stock,
        calculation_date: Optional[date] = None,
        current_price: Optional[Decimal] = None,
    ) -> Decimal:
        """
        Calculates 14-period ATR percentage of current price for dynamic chandelier trailing.
        Clamped to [2.0%, 12.0%]. Falls back to 4.5% if insufficient historical bars exist.
        """
        try:
            calc_d = calculation_date or timezone.now().date()
            bars = list(
                stock.price_data.filter(date__lte=calc_d)
                .order_by("-date")[:16]
                .values("high", "low", "close")
            )
            if len(bars) >= 5:
                bars_chron = bars[::-1]
                tr_list = []
                for i in range(1, len(bars_chron)):
                    h = float(bars_chron[i]["high"])
                    l = float(bars_chron[i]["low"])
                    prev_c = float(bars_chron[i - 1]["close"])
                    tr_list.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
                if tr_list:
                    atr_14 = float(np.mean(tr_list[-14:]))
                    ref_p = float(current_price or bars_chron[-1]["close"])
                    if ref_p > 0:
                        raw_atr_pct = Decimal(str(round(atr_14 / ref_p, 4)))
                        return max(Decimal("0.020"), min(Decimal("0.120"), raw_atr_pct))
        except Exception:
            pass
        return Decimal("0.045")

    def evaluate_v6_position_risk(
        self,
        position: Position,
        calculation_date: Optional[date] = None,
        regime: Optional[MarketRegimeResult] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        V6 Dynamic Exit & Runner Preservation Logic:
        1. Hard Noise-Immune Stop: Stops placed at 5.0%-8.5% ATR floor.
        2. Break-Even Stop Lock: Once peak gain reaches >= +10.0%, lock stop at entry cost + 0.5% buffer.
        3. Partial Scale-Out at +25%: Banks 30% profit on Tranche 1 (idempotent, once per position).
        4. V4 Multi-Bagger Compounding Runner: Asymmetric chandelier trailing ratchet
           compounds runners into +100% to +300%+ gains without premature liquidation.
        """
        if not position or position.quantity <= 0:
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

        pnl_pct = ((cur_p - cost) / cost) * Decimal("100")
        pnl_float = float(pnl_pct)

        # Track peak price: retrieve from cache, database price bars since entry, and in-memory attributes
        peak_cache_key = f"v6_peak_{position.portfolio_id}_{stock.id}"
        cached_peak = _safe_cache_get(peak_cache_key)

        entry_dt = getattr(position, "created_at", None)
        entry_date = entry_dt.date() if entry_dt else None

        # If entry_date is not set or created today, check earliest buy trade for entry date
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

        peak_pnl_pct = ((peak_p - cost) / cost) * Decimal("100")
        peak_pnl_float = float(peak_pnl_pct)

        # 1. Hard Initial Stop Loss (-5.0% to -8.5% noise-immune floor)
        configured_sl = abs(Decimal(str(self.settings.stop_loss_pct or "6.50")))
        hard_sl_threshold = -max(DEFAULT_V6_CONFIG["stop_loss_min_pct"], min(DEFAULT_V6_CONFIG["stop_loss_max_pct"], configured_sl))
        if pnl_pct <= hard_sl_threshold:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(f"v6_scaled_out_{position.portfolio_id}_{stock.id}")
            return {
                "action": "SELL",
                "trigger_type": "STOP_LOSS",
                "order_type": "STOP",
                "stop_price": cur_p,
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": f"V6 Noise-Immune Hard Stop triggered at {pnl_pct:.2f}% (Limit: {hard_sl_threshold:.2f}%).",
            }

        # 2. Break-Even Protection & Profit Cushion (+10.0% to +25.0% peak gain range, or any pyramided runner)
        # Lock stop at entry cost + 0.5% profit floor or 8.0% trail from peak
        pyr_key = f"v6_pyr_{position.portfolio_id}_{stock.id}"
        is_pyramided = bool(_safe_cache_get(pyr_key, 0) > 0)
        if not is_pyramided:
            try:
                created_dt = getattr(position, "created_at", None)
                pyr_qs = TradingSignal.objects.filter(
                    stock=stock,
                    signal_type="BUY",
                    reason__icontains="Pyramid",
                )
                if created_dt:
                    pyr_qs = pyr_qs.filter(created_at__gte=created_dt)
                is_pyramided = pyr_qs.exists()
                if is_pyramided:
                    _safe_cache_set(pyr_key, pyr_qs.count(), timeout=86400 * 7)
            except Exception:
                pass

        if is_pyramided or (peak_pnl_float >= 10.0 and peak_pnl_float < 25.0):
            be_floor = cost * Decimal("1.005")
            trail_8pct = peak_p * Decimal("0.92")  # 8% trailing ratchet
            protect_threshold = max(be_floor, trail_8pct)
            if cur_p <= protect_threshold:
                _safe_cache_delete(peak_cache_key)
                _safe_cache_delete(f"v6_scaled_out_{position.portfolio_id}_{stock.id}")
                _safe_cache_delete(pyr_key)
                return {
                    "action": "SELL",
                    "trigger_type": "BREAK_EVEN_PROTECTION",
                    "order_type": "MARKET",
                    "current_price": cur_p,
                    "shares_to_sell": position.quantity,
                    "reason": f"V6 Break-Even Protection triggered ({'Pyramided Runner' if is_pyramided else 'Winner'}, peak gain +{peak_pnl_float:.1f}%, exited at +{pnl_float:.2f}%).",
                }

        # 3. Parabolic Acceleration Chandelier Trailing Ratchet for Runners
        scale_out_cache_key = f"v6_scaled_out_{position.portfolio_id}_{stock.id}"
        if peak_pnl_float >= 25.0:
            atr_pct = self._calculate_position_atr_pct(stock, calculation_date, cur_p)

            if peak_pnl_float >= 200.0:
                # Multi-Bagger Climax (>= +200%): trail at max(12%, 1.0x ATR) with guaranteed +160% floor
                atr_trail_pct = (atr_pct * Decimal("1.00") * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                trail_pct = max(Decimal("12.00"), atr_trail_pct)
                guaranteed_floor = cost * Decimal("3.00") if peak_pnl_float >= 300.0 else cost * Decimal("2.60")
            elif peak_pnl_float >= 100.0:
                # Parabolic Runner (>= +100%): trail at max(10%, 1.25x ATR) with guaranteed +70% floor
                atr_trail_pct = (atr_pct * Decimal("1.25") * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                trail_pct = max(Decimal("10.00"), atr_trail_pct)
                guaranteed_floor = cost * Decimal("1.70")
            elif peak_pnl_float >= 50.0:
                # Mid-Stage Parabolic Acceleration (+50% to +100%):
                # ATR trail tightens dynamically from 2.0x ATR down to 1.5x ATR to prevent blow-off top reversals
                progress = (peak_pnl_float - 50.0) / 50.0  # 0.0 at +50%, 1.0 at +100%
                progress_dec = Decimal(str(round(progress, 4)))
                atr_mult = Decimal("2.00") - (Decimal("0.50") * progress_dec)
                dyn_atr_trail = (atr_pct * atr_mult * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                base_min_trail = Decimal("14.00") - (Decimal("4.00") * progress_dec)
                trail_pct = max(base_min_trail, dyn_atr_trail)
                guaranteed_floor = cost * (Decimal("1.10") + (Decimal("0.60") * progress_dec))
            else:
                # Early-Stage Runner (+25% to +50%):
                # Wide noise-immune breathing room (2.0x - 2.25x ATR) with guaranteed +10% floor
                atr_trail_pct = (atr_pct * Decimal("2.25") * Decimal("100.0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                trail_pct = max(Decimal("22.00"), atr_trail_pct)
                guaranteed_floor = cost * Decimal("1.10")

            ratchet_stop = peak_p * (Decimal("1.00") - (trail_pct / Decimal("100.00")))
            stop_threshold = max(guaranteed_floor, ratchet_stop)

            # If price breaches trailing stop threshold, liquidate 100% of remaining runner shares
            if cur_p <= stop_threshold:
                _safe_cache_delete(peak_cache_key)
                _safe_cache_delete(scale_out_cache_key)
                pyr_key = f"v6_pyr_{position.portfolio_id}_{stock.id}"
                _safe_cache_delete(pyr_key)
                return {
                    "action": "SELL",
                    "trigger_type": "TRAILING_STOP",
                    "order_type": "TRAILING_STOP",
                    "trail_percent": trail_pct,
                    "stop_price": cur_p,
                    "current_price": cur_p,
                    "shares_to_sell": position.quantity,
                    "reason": (
                        f"V6 Multi-Bagger Trailing Ratchet Exit: locked gain {pnl_pct:+.1f}% "
                        f"(peak ${peak_p:.2f} [+ {peak_pnl_float:.1f}%], trail {trail_pct:.1f}%)."
                    ),
                }

        # 4. Partial Scale-Out at +25% Peak (Tranche 1: sell 30%, let 70% moonbag run)
        # Check idempotency to prevent repeated sell loops
        has_scaled_out = bool(_safe_cache_get(scale_out_cache_key))
        if not has_scaled_out:
            p_obj = getattr(position, "portfolio", None)
            if p_obj and hasattr(p_obj, "trades"):
                created_dt = getattr(position, "created_at", None)
                trade_qs = p_obj.trades.filter(
                    stock=stock,
                    trade_type="SELL",
                    status__in=["FILLED", "PENDING", "SUBMITTED"],
                )
                if created_dt:
                    trade_qs = trade_qs.filter(created_at__gte=created_dt)
                has_scaled_out = trade_qs.exists()

        if (peak_pnl_float >= 25.0 or pnl_pct >= Decimal("25.00")) and position.quantity >= 2 and not has_scaled_out:
            q1, _ = allocate_v6_tranches(position.quantity)
            if q1 > 0:
                _safe_cache_set(scale_out_cache_key, True, timeout=86400 * 30)
                return {
                    "action": "SELL",
                    "trigger_type": "TRANCHE_1_PROFIT",
                    "order_type": "LIMIT",
                    "limit_price": cur_p,
                    "current_price": cur_p,
                    "shares_to_sell": q1,
                    "reason": f"V6 Tranche 1 Scale-Out (+25% gain reached, banking 30% profit on {q1} shares).",
                }

        # 5. Bear Regime Defensive Liquidation (if losing money in confirmed bear breakdown)
        if regime and regime.regime == MacroRegime.BEAR and pnl_float < -2.0:
            _safe_cache_delete(peak_cache_key)
            _safe_cache_delete(scale_out_cache_key)
            return {
                "action": "SELL",
                "trigger_type": "REGIME_EXIT",
                "order_type": "MARKET",
                "current_price": cur_p,
                "shares_to_sell": position.quantity,
                "reason": f"V6 Bear Market Capital Preservation: pruning underwater position ({pnl_pct:.2f}%).",
            }

        # 6. Opportunity Cost Stale Capital Rotation (Capacity Constrained Stagnation Pruning)
        p_obj = getattr(position, "portfolio", None)
        active_count = p_obj.positions.filter(quantity__gt=0).count() if p_obj else 0
        min_prune_capacity = DEFAULT_V6_CONFIG.get("stale_prune_capacity_threshold", 22)
        if active_count >= min_prune_capacity and position.quantity > 0 and -2.0 <= pnl_float <= 2.5:
            created_dt = getattr(position, "created_at", None)
            holding_days = (calculation_date - created_dt.date()).days if created_dt and hasattr(created_dt, "date") else 0
            if holding_days >= DEFAULT_V6_CONFIG.get("stale_prune_min_days", 14):
                recent_closes = list(stock.price_data.filter(date__lte=calculation_date).order_by("-date")[:20].values_list("close", flat=True))
                sma_20_val = Decimal(str(round(float(np.mean(recent_closes)), 4))) if len(recent_closes) >= 10 else cur_p
                if cur_p < sma_20_val:
                    _safe_cache_delete(peak_cache_key)
                    _safe_cache_delete(scale_out_cache_key)
                    pyr_key = f"v6_pyr_{position.portfolio_id}_{stock.id}"
                    _safe_cache_delete(pyr_key)
                    return {
                        "action": "SELL",
                        "trigger_type": "STALE_CAPITAL_ROTATION",
                        "order_type": "MARKET",
                        "current_price": cur_p,
                        "shares_to_sell": position.quantity,
                        "reason": f"V6 Stale Capital Rotation: pruning flat position ({pnl_pct:+.1f}% after {holding_days}d below 20-SMA) to redeploy capital into apex candidate.",
                    }

        return None

    def execute_v6_rebalance(
        self,
        portfolio: Portfolio,
        buy_signals: List[TradingSignal],
        sell_signals: List[TradingSignal],
    ) -> Dict[str, Any]:
        """
        Executes Strategy V6 rebalance with atomic order routing, strict in-flight
        duplicate order prevention, and rate-limiting guardrails.
        """
        p = portfolio or self.portfolio
        router = get_order_router(p)
        sold_trades = []
        bought_trades = []

        # Step 1: Execute Sells First (frees capital immediately)
        for sig in sell_signals:
            try:
                pos = p.positions.filter(stock=sig.stock, quantity__gt=0).first()
                if not pos:
                    sig.is_executed = True
                    sig.save(update_fields=["is_executed"])
                    continue

                # In-flight sell deduplication to prevent double liquidations or naked shorts
                has_pending_sell = Trade.objects.filter(
                    portfolio=p,
                    stock=sig.stock,
                    trade_type="SELL",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED", "ACCEPTED", "NEW", "HELD"],
                    is_settled=False,
                ).exists()
                if has_pending_sell:
                    logger.info(f"[StrategyV6] Active sell already pending for {sig.stock.ticker}. Skipping duplicate sell signal.")
                    sig.is_executed = True
                    sig.save(update_fields=["is_executed"])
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
                    sig.save(update_fields=["is_executed", "executed_at"])
            except Exception as e:
                logger.error(f"[StrategyV6] Error executing sell for {sig.stock.ticker}: {e}")

        # Step 2: Refresh Portfolio Capital
        p.refresh_from_db()

        # Step 3: Check Order Rate Limiter to Eliminate [ANOMALY_RUNAWAY_ORDERS]
        sixty_secs_ago = timezone.now() - timedelta(seconds=60)
        recent_primary_trades = Trade.objects.filter(
            portfolio=p,
            created_at__gte=sixty_secs_ago,
            parent_trade__isnull=True,
        ).count()
        max_rate = DEFAULT_V6_CONFIG["max_recent_orders_per_minute"]

        # Step 4: Execute Buys with Attached Noise-Immune Stops
        for idx, sig in enumerate(buy_signals):
            try:
                # Rate limit guardrail: halt before triggering risk manager anomaly
                if recent_primary_trades >= max_rate:
                    logger.warning(
                        f"[StrategyV6] Self-throttling: {recent_primary_trades} orders in last 60s. "
                        "Halting buy execution to eliminate runaway loop risk."
                    )
                    for rem_sig in buy_signals[idx:]:
                        rem_sig.is_executed = True
                        rem_sig.executed_at = timezone.now()
                        rem_sig.reason = f"Throttled by V6 rate limiter ({recent_primary_trades}/{max_rate} orders/min)"
                        rem_sig.save(update_fields=["is_executed", "executed_at", "reason"])
                    break

                is_pyramid = "Pyramid" in (sig.reason or "") or "pyramid" in (sig.reason or "")

                # Capacity guardrail: never exceed max_positions (applies to new distinct holdings, not pyramided adds)
                current_active_positions = p.positions.filter(quantity__gt=0).count()
                current_pending_buys = p.trades.filter(
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).count()
                if not is_pyramid and (current_active_positions + current_pending_buys) >= self.max_positions:
                    logger.info(
                        f"[StrategyV6] Reached max position capacity ({self.max_positions}). "
                        f"Skipping buy for {sig.stock.ticker}."
                    )
                    for rem_sig in buy_signals[idx:]:
                        rem_sig.is_executed = True
                        rem_sig.executed_at = timezone.now()
                        rem_sig.reason = f"Exceeded max capacity ceiling ({self.max_positions} holdings)"
                        rem_sig.save(update_fields=["is_executed", "executed_at", "reason"])
                    break

                # Anti-Churn / In-Flight Duplicate Prevention
                has_pos = p.positions.filter(stock=sig.stock, quantity__gt=0).exists()
                has_pending = p.trades.filter(
                    stock=sig.stock,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exists()
                inflight_lock_key = f"v6_inflight_{p.id}_{sig.stock.id}"

                if (not is_pyramid and has_pos) or has_pending:
                    logger.info(f"[StrategyV6] Skipping buy for {sig.stock.ticker}: {'already in-flight' if has_pending else 'already active holding'}.")
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    continue

                # Atomic lock acquisition eliminates check-then-act race conditions
                if not cache.add(inflight_lock_key, True, timeout=60):
                    logger.info(f"[StrategyV6] Skipping buy for {sig.stock.ticker}: in-flight lock held.")
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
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
                    recent_primary_trades += 1
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                else:
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.reason = f"Order not accepted by router (status: {getattr(trade, 'status', 'None')})"
                    sig.save(update_fields=["is_executed", "executed_at", "reason"])
                    cache.delete(inflight_lock_key)
            except Exception as e:
                logger.error(f"[StrategyV6] Error executing buy for {sig.stock.ticker}: {e}")
                cache.delete(f"v6_inflight_{p.id}_{sig.stock.id}")
                sig.is_executed = True
                sig.executed_at = timezone.now()
                sig.reason = f"Execution error: {e}"
                sig.save(update_fields=["is_executed", "executed_at", "reason"])

        p.calculate_total_value()
        p.save(update_fields=["total_value", "updated_at"])

        return {
            "success": True,
            "sold_count": len(sold_trades),
            "bought_count": len(bought_trades),
            "sold_trades": sold_trades,
            "bought_trades": bought_trades,
        }

    def execute_v6_cycle(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Runs a complete end-to-end Strategy V6 cycle:
        1. Pre-evaluates pending orders against live ticks.
        2. Generates V6 buy and sell signals.
        3. Executes rebalance via OrderRouter.
        4. Returns execution results dictionary for AutoTrader logging.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"success": False, "message": "No active portfolio for Strategy V6."}

        cycle_lock_key = f"v6_cycle_active_{p.id}"
        if not _safe_cache_add(cycle_lock_key, True, timeout=60):
            logger.warning(f"[StrategyV6] Cycle already in progress for portfolio '{p.name}'. Skipping concurrent execution.")
            return {
                "success": False,
                "status": "LOCKED_SKIPPED",
                "message": "Strategy V6 cycle already in progress.",
            }

        # Market Hours Safety Guard: Hold automated cycles when US market is closed
        if not force and getattr(self.settings, "market_hours_only", True):
            if not is_market_open():
                _safe_cache_delete(cycle_lock_key)
                info = get_market_session_info()
                logger.info(f"[StrategyV6] US Market closed ({info['status_detail']}). Order routing paused to prevent opening bell queue flood.")
                return {
                    "success": True,
                    "status": "MARKET_CLOSED",
                    "strategy": "V6",
                    "message": f"US Equity Market is closed ({info['status_detail']}). Automated orders held until 9:30 AM ET market open.",
                    "bought": [],
                    "sold": [],
                    "bought_trades": [],
                    "sold_trades": [],
                    "total_executed": 0,
                    "market_closed": True,
                    "market_session": info,
                }

        try:
            if calculation_date is None:
                calculation_date = timezone.now().date()

            # Step 0: Pre-evaluate open pending orders
            router = get_order_router(p)
            active_tickers = [pos.stock.ticker for pos in p.positions.exclude(quantity=0).select_related("stock")]
            from trading.services.autotrader import AutoTraderService
            auto_trader = AutoTraderService(p)
            ticks = auto_trader.poll_live_prices(active_tickers) if active_tickers else {}
            filled_pending = router.evaluate_pending_orders(p, ticks)

            # Step 1: Generate Signals
            buy_signals, sell_signals = self.generate_trading_signals(portfolio=p, calculation_date=calculation_date)

            # Step 2: Execute Rebalance
            res = self.execute_v6_rebalance(portfolio=p, buy_signals=buy_signals, sell_signals=sell_signals)
            res["strategy"] = "V6"
            res["bought"] = [t.stock.ticker for t in res.get("bought_trades", [])]
            res["sold"] = [t.stock.ticker for t in res.get("sold_trades", [])]
            res["total_executed"] = len(res["bought"]) + len(res["sold"])
            res["pending_filled_count"] = len(filled_pending)

            holding_count = p.positions.filter(quantity__gt=0).count()
            res["message"] = (
                f"V6 Cycle executed: {len(res['bought'])} buys, {len(res['sold'])} sells. "
                f"Active holdings: {holding_count}/{self.target_positions}."
            )

            AutomationLog.objects.create(
                action="STRATEGY_V6",
                status="SUCCESS",
                details=res["message"],
                signals_count=len(buy_signals) + len(sell_signals),
                trades_count=res["total_executed"],
                total_value=p.total_value,
            )

            return res
        finally:
            _safe_cache_delete(cycle_lock_key)

    def run_strategy_cycle(self, calculation_date: Optional[date] = None) -> Dict[str, Any]:
        """Convenience method / alias executing Strategy V6 cycle."""
        return self.execute_v6_cycle(portfolio=self.portfolio, calculation_date=calculation_date)


def get_strategy_v6_engine(
    settings: Optional[SystemSettings] = None,
    portfolio: Optional[Portfolio] = None,
    target_positions: int = 15,
) -> StrategyV6Engine:
    return StrategyV6Engine(
        portfolio_or_settings=portfolio or settings,
        settings=settings,
        target_positions=target_positions,
    )
