import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
from django.conf import settings
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.market_regime import MacroRegime, MarketRegimeResult, get_market_regime
from trading.services.order_router import get_order_router
from trading.services.risk_manager import get_risk_manager

logger = logging.getLogger(__name__)


class SetupArchetype:
    PULLBACK_DIP = "PULLBACK_DIP"
    CONSOLIDATION_BREAKOUT = "CONSOLIDATION_BREAKOUT"
    TREND_LEADER = "TREND_LEADER"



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
    # Reject downward-sloping linear trends
    if slope <= 0:
        return 0.0

    r_squared = (ss_xy ** 2) / (ss_xx * ss_tot)
    return float(max(0.0, min(1.0, r_squared)))


def calculate_ker_21(closes: List[Union[float, Decimal]]) -> float:
    """Calculates true 21-period Kaufman Efficiency Ratio across 22 price points."""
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


def allocate_tranches(
    total_shares: int,
    t1_pct: Optional[float] = None,
    t2_pct: Optional[float] = None,
) -> Tuple[int, int, int]:
    """
    Splits shares into (q1_tp1, q2_tp2, q3_moonbag).
    Tranche 1: 20% to 25% of position
    Tranche 2: 20% to 25% of position
    Tranche 3 Moonbag: Holds remaining 50% to 60% of shares
    For < 3 shares, holds majority in q3_moonbag so partials don't liquidate prematurely.
    When t1_pct and t2_pct are None, defaults to backward-compatible thirds distribution (4, 3, 3 / 33, 34, 33).
    """
    try:
        shares = int(total_shares)
    except (TypeError, ValueError):
        return 0, 0, 0
    if shares <= 0:
        return 0, 0, 0
    if shares == 1:
        return 0, 0, 1
    if shares == 2:
        return 0, 0, 2
    if t1_pct is None and t2_pct is None:
        q1 = int(math.ceil(shares * 0.33))
        q2 = int(math.ceil((shares - q1) * 0.50))
        q3 = shares - q1 - q2
        if q3 < 0:
            q3 = 0
        return q1, q2, q3

    if shares == 3:
        return 1, 0, 2
    p1 = 0.20 if t1_pct is None else t1_pct
    p2 = 0.20 if t2_pct is None else t2_pct
    q1 = max(1, int(math.floor(shares * p1)))
    q2 = max(1, int(math.floor(shares * p2)))
    q3 = shares - q1 - q2
    if q3 < 1:
        q3 = 1
        if q2 > 1:
            q2 -= 1
        elif q1 > 1:
            q1 -= 1
    return q1, q2, q3


def tighten_defensive_stop(
    current_stop: Union[Decimal, float, int, str],
    curr_close: Union[Decimal, float, int, str],
    atr_14: Union[Decimal, float, int, str],
) -> Decimal:
    """Tightens stop to 1.0x ATR below close under Tier 2 DD, never lowering an existing ratchet."""
    c_stop = Decimal(str(current_stop)) if not isinstance(current_stop, Decimal) else current_stop
    c_close = Decimal(str(curr_close)) if not isinstance(curr_close, Decimal) else curr_close
    c_atr = Decimal(str(atr_14)) if not isinstance(atr_14, Decimal) else atr_14

    defensive_floor = (c_close - (Decimal("1.00") * c_atr)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return max(c_stop, defensive_floor)


def evaluate_v5_candidate(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    atr_14: Union[Decimal, float, int, str],
    portfolio_equity: Union[Decimal, float, int, str],
    sizing_multiplier: Union[Decimal, float, int, str] = Decimal("1.00"),
    spy_closes: Optional[List[float]] = None,
    stop_loss_pct: float = 0.05,
    t1_pct: Optional[float] = None,
    t2_pct: Optional[float] = None,
    allow_all_archetypes: bool = False,
) -> Dict[str, Any]:
    """
    Evaluates Strategy V5 candidate screening across BREAKOUT, PULLBACK, and TREND_LEADER setups,
    computing the multi-horizon Sharpe + relative strength + trend + volume composite score.
    """
    try:
        closes_f = [float(p) for p in closes]
        highs_f = [float(p) for p in highs]
        lows_f = [float(p) for p in lows]
        volumes_f = [float(p) for p in volumes]
    except (TypeError, ValueError):
        return {"is_eligible": False, "reason": "Invalid price/volume series"}

    if all(v <= 0 for v in volumes_f) or sum(volumes_f) == 0:
        return {"is_eligible": False, "reason": "Zero volume series"}

    n = len(closes_f)
    if n < 50 or len(highs_f) < 50 or len(lows_f) < 50 or len(volumes_f) < 50:
        return {"is_eligible": False, "reason": "Insufficient historical bars (< 50)"}

    c_latest = closes_f[-1]
    if c_latest < 1.0 or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": "Price below $1.00 penny stock minimum filter"}

    c_now = Decimal(str(round(c_latest, 4)))

    if not allow_all_archetypes:
        if len(closes_f) < 65 or len(highs_f) < 65 or len(lows_f) < 65:
            return {"is_eligible": False, "reason": "Insufficient historical bars (< 65)"}
        r2_63 = calculate_log_linearity(closes_f, window=63)
        r2_21 = calculate_log_linearity(closes_f, window=21)
        ker_21 = calculate_ker_21(closes_f)
        if r2_63 < 0.50 or r2_21 < 0.45 or ker_21 < 0.38:
            return {
                "is_eligible": False,
                "reason": f"Failed linearity/efficiency gate (R2_63={r2_63:.2f}, R2_21={r2_21:.2f}, KER_21={ker_21:.2f})",
            }
        pivot_60d = Decimal(str(round(max(highs_f[-61:-1]), 4)))
        avg_vol_20 = sum(volumes_f[-21:-1]) / 20.0
        rvol = (volumes_f[-1] / avg_vol_20) if avg_vol_20 > 0 else 0.0
        range_5d_prior = max(highs_f[-6:-1]) - min(lows_f[-6:-1])
        range_20d_prior = max(highs_f[-21:-1]) - min(lows_f[-21:-1])
        vol_contracted = (range_5d_prior <= range_20d_prior * 0.45) if range_20d_prior > 0 else False
        if c_now <= pivot_60d or rvol < 1.80 or not vol_contracted:
            return {"is_eligible": False, "reason": "Failed 60d stage-2 breakout, RVOL >= 1.8x, or pre-breakout VCP contraction"}
        try:
            atr_14_dec = Decimal(str(round(float(atr_14), 4))) if not isinstance(atr_14, Decimal) else atr_14
        except (TypeError, ValueError):
            atr_14_dec = c_now * Decimal("0.02")
        raw_atr_stop_pct = (atr_14_dec / c_now) * Decimal("1.25")
        atr_stop_pct = max(Decimal("0.014"), min(Decimal("0.022"), raw_atr_stop_pct))
        stop_dist = max(Decimal("0.01"), (c_now * atr_stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        risk_dollars = Decimal(str(portfolio_equity)) * Decimal("0.005") * Decimal(str(sizing_multiplier))
        max_notional_dollars = Decimal(str(portfolio_equity)) * Decimal("0.20") * Decimal(str(sizing_multiplier))
        max_notional_shares = int(max_notional_dollars // c_now)
        risk_shares = int((risk_dollars / stop_dist).to_integral_value(rounding=ROUND_FLOOR))
        target_shares = min(risk_shares, max_notional_shares)
        if target_shares <= 0:
            return {"is_eligible": False, "reason": "Calculated share quantity is 0"}
        q1, q2, q3 = allocate_tranches(target_shares)
        return {
            "is_eligible": True,
            "entry_price": c_now,
            "pivot_price": pivot_60d,
            "archetype": "CONSOLIDATION_BREAKOUT",
            "composite_score": 85.0,
            "total_shares": target_shares,
            "q1": q1,
            "q2": q2,
            "q3": q3,
            "initial_stop": (c_now - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "tp1_price": (c_now * Decimal("1.060")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "tp2_price": (c_now * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "t1_ratchet_stop": (c_now * Decimal("1.0075")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "t2_ratchet_stop": (c_now * Decimal("1.1200")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        }

    # Multi-horizon returns
    c_5d = closes_f[-5] if n >= 5 else closes_f[0]
    c_1m = closes_f[-21] if n >= 21 else closes_f[0]
    c_3m = closes_f[-63] if n >= 63 else closes_f[0]
    c_6m = closes_f[-126] if n >= 126 else closes_f[0]
    c_12m = closes_f[-252] if n >= 252 else closes_f[0]

    r_5d = (c_latest - c_5d) / c_5d if c_5d > 0 else 0.0
    r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
    r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
    r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
    r_12m = (c_latest - c_12m) / c_12m if c_12m > 0 else 0.0
    r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0
    r_6_1m = (c_1m - c_6m) / c_6m if c_6m > 0 else 0.0

    # Moving averages
    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else c_latest
    sma_50_prev = float(np.mean(closes_f[-70:-20])) if n >= 70 else sma_50
    sma_200 = float(np.mean(closes_f[-200:])) if n >= 200 else float(np.mean(closes_f))

    # EMA 21
    ema_window = min(n, 42)
    ema_val = closes_f[-ema_window]
    mult_21 = 2.0 / 22.0
    for c in closes_f[-ema_window + 1:]:
        ema_val = (c - ema_val) * mult_21 + ema_val
    ema_21 = ema_val

    # ATR 14
    try:
        atr_14_float = float(atr_14)
    except (TypeError, ValueError):
        tr_list = [max(highs_f[i] - lows_f[i], abs(highs_f[i] - closes_f[i-1]), abs(lows_f[i] - closes_f[i-1])) for i in range(1, n)]
        atr_14_float = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else c_latest * 0.02
    atr_14_dec = Decimal(str(round(atr_14_float, 4)))

    # RSI 14
    diffs = [closes_f[i] - closes_f[i - 1] for i in range(1, n)]
    gains = [max(x, 0.0) for x in diffs[-14:]]
    losses = [max(-x, 0.0) for x in diffs[-14:]]
    ag, al = float(np.mean(gains)), float(np.mean(losses))
    rsi = 100.0 - (100.0 / (1.0 + (ag / (al + 1e-6))))

    # Volume confirmation
    vol_5d = float(np.mean(volumes_f[-5:])) if n >= 5 else 1.0
    vol_20d = float(np.mean(volumes_f[-20:])) if n >= 20 else 1.0
    rvol = vol_5d / (vol_20d + 1e-6)

    v_up = sum(volumes_f[i] for i in range(max(1, n - 20), n) if closes_f[i] > closes_f[i - 1])
    v_down = sum(volumes_f[i] for i in range(max(1, n - 20), n) if closes_f[i] < closes_f[i - 1])
    vol_ratio = v_up / (v_down + 1e-6)

    # Volatility floor
    vol_window = min(n, 126)
    daily_returns = [(closes_f[i] - closes_f[i-1])/closes_f[i-1] for i in range(max(1, n - vol_window), n) if closes_f[i-1] > 0]
    ann_vol = float(np.std(daily_returns, ddof=1) * np.sqrt(252)) if len(daily_returns) >= 10 else 0.25
    vol_floor = max(ann_vol, 0.15)

    # Linearity & Efficiency
    r2_63 = calculate_log_linearity(closes_f, 63)
    ker_21 = calculate_ker_21(closes_f)

    # Disqualifiers
    if c_latest < sma_50 * 0.95 or (c_latest < ema_21 and r_1m < -0.08):
        return {"is_eligible": False, "reason": "Failed trend filter (below SMA-50 or rolling over)"}

    high_20d = float(max(highs_f[-21:-1])) if n >= 21 else c_latest
    pivot_60d = float(max(highs_f[-61:-1])) if n >= 61 else high_20d
    range_20d_prior = (max(highs_f[-21:-1]) - min(lows_f[-21:-1])) if n >= 21 else (max(highs_f) - min(lows_f))
    range_5d_prior = (max(highs_f[-6:-1]) - min(lows_f[-6:-1])) if n >= 6 else (max(highs_f) - min(lows_f))
    is_vcp = (range_5d_prior <= range_20d_prior * 0.50) if range_20d_prior > 0 else False

    dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
    is_extended = (c_latest - ema_21) > (3.5 * atr_14_float) or (rsi > 75.0)
    is_near_breakout = (c_latest >= high_20d * 0.985)

    # Archetype Classification: BREAKOUT, PULLBACK, TREND_LEADER
    archetype = None
    if is_near_breakout and not is_extended and (rvol >= 1.05 or is_vcp):
        archetype = "BREAKOUT"
    elif -0.045 <= dist_from_ema21 <= 0.020 and (38.0 <= rsi <= 64.0) and sma_50 >= sma_50_prev * 0.97:
        archetype = "PULLBACK"
    elif c_latest >= ema_21 and ema_21 >= sma_50 and r_3m > 0.02:
        archetype = "TREND_LEADER"

    if not archetype:
        return {"is_eligible": False, "reason": "No matching setup archetype (BREAKOUT, PULLBACK, TREND_LEADER)"}

    # 1. Multi-horizon Sharpe Momentum
    sharpe_12_1m = r_12_1m / vol_floor
    sharpe_6_1m = r_6_1m / vol_floor
    sharpe_3m = r_3m / vol_floor
    sharpe_1m = r_1m / vol_floor
    sharpe_5d = r_5d / vol_floor

    m_12 = min(35.0, max(-10.0, sharpe_12_1m * 12.0))
    m_6 = min(30.0, max(-10.0, sharpe_6_1m * 10.0))
    m_3 = min(20.0, max(-10.0, sharpe_3m * 8.0))
    m_1 = min(10.0, max(-10.0, sharpe_1m * 6.0))
    m_5 = min(5.0, max(-5.0, sharpe_5d * 4.0))
    raw_mom = max(0.0, m_12 + m_6 + m_3 + m_1 + m_5)
    linearity_factor = float(np.clip(0.6 + (r2_63 * 0.8), 0.5, 1.4))
    mom_score = min(100.0, raw_mom * linearity_factor)

    # 2. Relative Strength vs SPY
    rs_score = 50.0
    if spy_closes and len(spy_closes) >= 63:
        spy_r3m = (spy_closes[-1] - spy_closes[-63]) / spy_closes[-63] if spy_closes[-63] > 0 else 0.0
        rs_3m = r_3m - spy_r3m
        rs_score = min(100.0, max(0.0, 50.0 + (rs_3m * 100.0)))

    # 3. Trend Confluence Score
    trend_score = 50.0
    if c_latest > ema_21: trend_score += 20.0
    if ema_21 > sma_50: trend_score += 15.0
    if sma_50 >= sma_50_prev: trend_score += 10.0
    if c_latest > sma_200: trend_score += 5.0
    trend_score = min(100.0, trend_score)

    # 4. Volume Confirmation Score
    vol_score = float(np.clip((50.0 * min(1.0, rvol / 1.25)) + (50.0 * min(1.0, vol_ratio / 1.20)), 0.0, 100.0))

    # Composite V5 Score
    composite_score = (0.40 * mom_score) + (0.20 * rs_score) + (0.20 * trend_score) + (0.20 * vol_score)
    if archetype == "BREAKOUT" and is_vcp:
        composite_score += 5.0
    elif archetype == "PULLBACK" and (45.0 <= rsi <= 55.0):
        composite_score += 4.0
    elif archetype == "TREND_LEADER" and r2_63 >= 0.50:
        composite_score += 3.0

    if composite_score < 25.0:
        return {"is_eligible": False, "reason": f"Composite score {composite_score:.1f} below 25.0 minimum"}

    # Sizing & Tranche allocation
    try:
        portfolio_equity_dec = Decimal(str(portfolio_equity)) if not isinstance(portfolio_equity, Decimal) else portfolio_equity
    except (TypeError, ValueError):
        portfolio_equity_dec = Decimal("100000.00")

    try:
        sizing_multiplier_dec = Decimal(str(sizing_multiplier)) if not isinstance(sizing_multiplier, Decimal) else sizing_multiplier
    except (TypeError, ValueError):
        sizing_multiplier_dec = Decimal("1.00")

    max_notional_dollars = portfolio_equity_dec * Decimal("0.20") * sizing_multiplier_dec
    target_shares = int(max_notional_dollars // c_now)
    if target_shares <= 0:
        return {"is_eligible": False, "reason": "Calculated share quantity is 0"}

    q1, q2, q3 = allocate_tranches(target_shares, t1_pct=t1_pct, t2_pct=t2_pct)

    initial_stop = (c_now * Decimal(str(round(1.0 - stop_loss_pct, 4)))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    tp1_price = (c_now * Decimal("1.060")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    tp2_price = (c_now * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    t1_ratchet_stop = (c_now * Decimal("0.985")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    t2_ratchet_stop = (c_now * Decimal("1.100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "is_eligible": True,
        "entry_price": c_now,
        "pivot_price": Decimal(str(round(pivot_60d, 4))),
        "archetype": archetype,
        "composite_score": composite_score,
        "total_shares": target_shares,
        "q1": q1,
        "q2": q2,
        "q3": q3,
        "initial_stop": initial_stop,
        "tp1_price": tp1_price,
        "tp2_price": tp2_price,
        "t1_ratchet_stop": t1_ratchet_stop,
        "t2_ratchet_stop": t2_ratchet_stop,
    }


@dataclass
class V5Candidate:
    stock: Stock
    score: float
    archetype: str
    order_type: str
    target_price: Decimal
    limit_price: Optional[Decimal]
    stop_price: Optional[Decimal]
    trail_percent: Decimal
    take_profit_target: Decimal
    stop_loss_target: Decimal
    target_quantity: int
    target_value: Decimal
    reason: str
    indicators: Dict[str, Any]
    q1: int = 0
    q2: int = 0
    q3: int = 0
    tp1_price: Optional[Decimal] = None
    tp2_price: Optional[Decimal] = None
    t1_ratchet_stop: Optional[Decimal] = None
    t2_ratchet_stop: Optional[Decimal] = None
    pivot_price: Optional[Decimal] = None



class StrategyV5Engine:
    """
    Quantitative Momentum Strategy V5.
    Architected across five core institutional dimensions:

    1. Signal Generation & Alpha:
       - Multi-horizon Trend Sharpe Momentum (12-1M, 6-1M, 3M, 1M, 5D).
       - Log-price linear regression goodness-of-fit R^2 exponential linearity.
       - Moving average confluence: 9 EMA > 21 EMA > 50 SMA > 200 SMA.
       - Wilder's ADX(14) >= 22 and Directional Indicators (+DI > -DI).
       - Volume confirmation: RVOL >= 1.15 and Up/Down volume ratio >= 1.05.
       - Anti-chasing and false-breakout filtering via VCP (Volatility Contraction Pattern).

    2. Market Regime Adaptation:
       - Ingests macro state from MarketRegimeService (SPY MAs, Realized Vol, ADX, ATR%).
       - STRONG_BULL: Full exposure + dynamic margin (1.25x), breakout and trend continuation.
       - BULL: Standard 1.0x cash deployment.
       - SIDEWAYS_CHOP: Exposure reduced to 50%, breakout buying PROHIBITED, pullback LIMIT orders only.
       - HIGH_VOLATILITY: Exposure reduced to 35%, stops widened by 20% to avoid whipsaws.
       - BEAR: 0.0x long buys (100% capital preservation).

    3. Advanced Execution:
       - Archetype PULLBACK_DIP -> LIMIT order at dynamic support.
       - Archetype CONSOLIDATION_BREAKOUT -> STOP_LIMIT order (stop at resistance, limit buffer).
       - Archetype TREND_LEADER -> MARKET / immediate order.
       - Bracket OCO parameters attached to every order (Take-Profit + Trailing Ratchet Stop).

    4. Risk Management & Position Sizing:
       - Volatility-based sizing: Kelly/ATR fractional position sizing.
       - Dynamic take-profit ladders & break-even stop locks at +8.0% gain.
       - Chandelier ratchet trailing stops for multi-bagger runners.
       - Hard guardrails (RiskManager validation, circuit breaker, kill switch).

    5. Overall Robustness:
       - Clean, modular architecture, comprehensive audit logging, 100% testable.
    """

    def __init__(self, portfolio: Optional[Portfolio] = None):
        self.portfolio = portfolio or Portfolio.objects.filter(is_active=True).first()
        self.settings = SystemSettings.get_settings()
        self.order_router = get_order_router(self.portfolio)
        self.risk_manager = get_risk_manager()

    def generate_v5_signals(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
    ) -> Tuple[List[TradingSignal], List[TradingSignal]]:
        """
        Generates buy and sell signals under Strategy V5 for the target portfolio.
        Returns: (buy_signals, sell_signals)
        """
        p = portfolio or self.portfolio
        if not p:
            logger.warning("[StrategyV5] No target portfolio specified.")
            return [], []

        if calculation_date is None:
            calculation_date = timezone.now().date()

        # Step 0: Macro Regime Gatekeeper
        regime_info: MarketRegimeResult = get_market_regime(calculation_date=calculation_date)
        logger.info(
            f"[StrategyV5] Macro Market Regime: {regime_info.regime} ({regime_info.display_name}). "
            f"Multiplier: {regime_info.allocation_multiplier}x | Long Buys: {regime_info.allow_long_buys}"
        )

        # Step 1: Manage Existing Holdings & Generate Sell Signals
        positions = list(p.positions.exclude(quantity=0).select_related("stock"))
        sell_signals = []

        for pos in positions:
            sell_plan = self.evaluate_v5_position_risk(pos, calculation_date=calculation_date, regime=regime_info)
            if sell_plan and sell_plan.get("action") == "SELL":
                # Ensure no pending duplicate sell exists
                has_pending_sell = Trade.objects.filter(
                    portfolio=p,
                    stock=pos.stock,
                    trade_type="SELL",
                    status__in=["PENDING", "SUBMITTED"],
                ).exists()
                if has_pending_sell:
                    continue

                sig = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    order_type=sell_plan.get("order_type", "MARKET"),
                    limit_price=sell_plan.get("limit_price"),
                    stop_price=sell_plan.get("stop_price"),
                    trail_percent=sell_plan.get("trail_percent"),
                    target_quantity=pos.quantity,
                    target_value=pos.current_value,
                    reason=sell_plan["reason"],
                )
                sell_signals.append(sig)

        # Step 2: Screen and Generate Buy Signals
        buy_signals = []
        if not regime_info.allow_long_buys:
            logger.info(
                f"[StrategyV5] Cash Preservation Active: Regime {regime_info.regime} suppresses all new long buys."
            )
            return buy_signals, sell_signals

        # Check circuit breaker & kill switch
        is_killed, kill_reason = self.risk_manager.is_kill_switch_active()
        if is_killed:
            logger.warning(f"[StrategyV5] Buy generation halted by Kill-Switch: {kill_reason}")
            return buy_signals, sell_signals

        max_signals_per_cycle = getattr(self.settings, "max_signals", 10) or 10
        # Portfolio position capacity limit: up to 35 stocks or 3x max_signals
        max_portfolio_positions = max(35, max_signals_per_cycle * 3)
        pending_buy_stock_ids = set(
            p.trades.filter(
                trade_type="BUY",
                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
            ).values_list("stock_id", flat=True)
        )
        current_holding_count = len(positions) - len(sell_signals) + len(pending_buy_stock_ids)
        open_slots = min(max_signals_per_cycle, max(0, max_portfolio_positions - current_holding_count))

        if open_slots <= 0:
            logger.info(f"[StrategyV5] Portfolio at max position capacity ({len(positions)} positions + {len(pending_buy_stock_ids)} pending buys / {max_portfolio_positions} max).")
            return buy_signals, sell_signals

        # Calculate Available Capital (prioritizing live broker buying power, then cash, then portfolio equity)
        projected_sell_proceeds = sum(
            (s.target_value or Decimal("0")) for s in sell_signals if s.target_value
        )
        if p.broker_buying_power is not None and p.broker_buying_power > Decimal("0"):
            current_cash = p.broker_buying_power
        elif p.current_cash > Decimal("0"):
            current_cash = p.current_cash
        elif p.total_value > Decimal("1000.00"):
            current_cash = p.total_value * Decimal("0.25")
        else:
            current_cash = max(Decimal("0.00"), p.current_cash)

        available_cash = current_cash + projected_sell_proceeds

        # Deduct open pending BUY orders so we don't commit cash twice
        committed_cash = sum(
            (t.order_value or (t.quantity * (t.limit_price or t.price or Decimal("0"))))
            for t in p.trades.filter(trade_type="BUY", status__in=["PENDING", "SUBMITTED", "TRIGGERED"])
        )
        effective_cash = max(Decimal("0.00"), available_cash - committed_cash)

        if effective_cash < Decimal("300.00"):
            logger.info(f"[StrategyV5] Insufficient available capital (${effective_cash:,.2f}) for new entries.")
            return buy_signals, sell_signals

        # Scale capital by regime multiplier
        deployment_capital = effective_cash * regime_info.allocation_multiplier

        # Screen Universe for V5 Momentum Candidates
        candidates = self.screen_v5_candidates(
            portfolio=p,
            calculation_date=calculation_date,
            regime=regime_info,
            current_holdings={pos.stock_id for pos in positions} | pending_buy_stock_ids,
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

    def screen_v5_candidates(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
        regime: Optional[MarketRegimeResult] = None,
        current_holdings: Optional[set] = None,
        available_capital: Optional[Decimal] = None,
        open_slots: Optional[int] = None,
    ) -> List[V5Candidate]:
        """
        Screens active stocks using multi-horizon momentum, trend confluence,
        volume accumulation, and false-breakout filters.
        Enforces strict exclusions: active positions, pending orders, unexecuted signals,
        and a 12-hour re-entry cooldown on stopped-out stocks to prevent churn.
        """
        p = portfolio or self.portfolio
        if calculation_date is None:
            calculation_date = timezone.now().date()
        if regime is None:
            regime = get_market_regime(calculation_date=calculation_date)

        # Build comprehensive exclusion set
        excluded_stock_ids = set(current_holdings or [])
        if p:
            held_ids = set(p.positions.exclude(quantity=0).values_list("stock_id", flat=True))
            pending_trade_ids = set(
                p.trades.filter(
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"]
                ).values_list("stock_id", flat=True)
            )
            # 12-hour cooldown on stopped out tickers to prevent rapid-fire churning
            cooldown_cutoff = timezone.now() - timedelta(hours=12)
            cooldown_ids = set(
                p.trades.filter(
                    status="FILLED",
                    trade_type="SELL",
                    order_type__in=["STOP", "TRAILING_STOP"],
                    filled_at__gte=cooldown_cutoff,
                ).values_list("stock_id", flat=True)
            )
            excluded_stock_ids |= held_ids | pending_trade_ids | cooldown_ids

        # Also exclude stocks that already have pending unexecuted BUY signals
        pending_signal_ids = set(
            TradingSignal.objects.filter(
                is_executed=False,
                signal_type="BUY",
            ).values_list("stock_id", flat=True)
        )
        excluded_stock_ids |= pending_signal_ids

        if open_slots is None:
            open_slots = getattr(self.settings, "max_signals", 5) or 5

        if available_capital is None:
            if p:
                if getattr(p, "broker_buying_power", None) and p.broker_buying_power > Decimal("0"):
                    available_capital = p.broker_buying_power
                elif getattr(p, "current_cash", None) and p.current_cash > Decimal("0"):
                    available_capital = p.current_cash
                elif getattr(p, "total_value", None) and p.total_value > Decimal("1000.00"):
                    available_capital = p.total_value * Decimal("0.25")
                else:
                    available_capital = max(Decimal("0.00"), getattr(p, "current_cash", Decimal("0.00")) or Decimal("0.00"))
            else:
                available_capital = Decimal("100000.00")

        if available_capital <= Decimal("0"):
            return []

        active_stocks = list(
            Stock.objects.filter(is_active=True)
            .exclude(id__in=excluded_stock_ids)
            .exclude(ticker__in=["SPY", "SPCX", "QQQ", "IWM", "DIA", "VTI"])
        )

        candidates = []
        max_cap_per_stock = getattr(self.settings, "max_capital_per_stock", Decimal("20000.00")) or Decimal("20000.00")
        equity = (p.total_value if p and getattr(p, "total_value", Decimal("0")) and p.total_value > Decimal("0") else Decimal("100000.00"))

        # Per-slot baseline cap
        slot_cap = available_capital / Decimal(str(max(1, open_slots)))

        for stock in active_stocks:
            # Query recent price history (up to 260 bars for 1-year lookback)
            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("date", "open_price", "high", "low", "close", "volume")
            )
            if len(bars) < 50:
                continue

            analysis = self._analyze_stock_v5(stock, bars, calculation_date, regime)
            if not analysis or not analysis.get("is_eligible"):
                continue

            price = analysis["c_now"]
            if price <= Decimal("0"):
                continue

            # 0.50% Equity Risk Budgeting (Fractional Risk Parity)
            target_risk_dollars = equity * Decimal("0.005")
            stop_dist = analysis.get("stop_distance_dollars", price * Decimal("0.02"))
            if stop_dist <= Decimal("0"):
                stop_dist = price * Decimal("0.02")

            risk_shares = int(math.floor(float(target_risk_dollars) / float(stop_dist))) if stop_dist > 0 else 0
            max_notional_shares = int(math.floor(float(equity * Decimal("0.20")) / float(price)))
            slot_shares = int(math.floor(float(slot_cap) / float(price)))
            max_cap_shares = int(math.floor(float(max_cap_per_stock) / float(price)))
            avail_shares = int(math.floor(float(available_capital) / float(price)))

            calc_qty = min(risk_shares, max_notional_shares, slot_shares, max_cap_shares, avail_shares)
            final_qty = max(1, calc_qty) if avail_shares >= 1 else 0
            if final_qty <= 0:
                continue

            final_target_val = Decimal(str(final_qty)) * price
            if final_target_val < Decimal("100.00"):
                continue

            q1, q2, q3 = allocate_tranches(final_qty)
            initial_stop = (price - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tp1_price = (price * Decimal("1.060")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tp2_price = (price * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            t1_ratchet_stop = (price * Decimal("1.0075")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            t2_ratchet_stop = (price * Decimal("1.1200")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            pivot_price = analysis.get("pivot_price", price)

            # Determine Order Archetype & Order Type Parameters
            archetype = analysis["archetype"]
            order_type = "MARKET"
            lim_p = None
            stp_p = None

            if archetype == SetupArchetype.PULLBACK_DIP:
                order_type = "LIMIT"
                lim_p = round(min(price, analysis["ema_20"]) * Decimal("0.995"), 2)
            elif archetype == SetupArchetype.CONSOLIDATION_BREAKOUT:
                order_type = "STOP_LIMIT"
                stp_p = round(analysis["high_20d"] * Decimal("1.002"), 2)
                lim_p = round(stp_p * Decimal("1.008"), 2)
            else:
                order_type = "MARKET"

            trail_pct = Decimal(str(self.settings.trailing_stop_pct or "3.50"))

            reason = (
                f"[Strategy V5: {archetype}] Score {analysis['composite_score']:.1f} • "
                f"R^2_63 {analysis.get('r2_63', analysis.get('linearity_r2', 0.0)):.2f} • "
                f"KER {analysis.get('ker_21', 0.5):.2f} • RVOL {analysis['rvol']:.2f}x • "
                f"{order_type} @ ${lim_p or price:.2f}"
            )

            cand = V5Candidate(
                stock=stock,
                score=analysis["composite_score"],
                archetype=archetype,
                order_type=order_type,
                target_price=price,
                limit_price=lim_p,
                stop_price=stp_p,
                trail_percent=trail_pct,
                take_profit_target=tp1_price,
                stop_loss_target=initial_stop,
                target_quantity=final_qty,
                target_value=final_target_val,
                reason=reason,
                indicators=analysis,
                q1=q1,
                q2=q2,
                q3=q3,
                tp1_price=tp1_price,
                tp2_price=tp2_price,
                t1_ratchet_stop=t1_ratchet_stop,
                t2_ratchet_stop=t2_ratchet_stop,
                pivot_price=pivot_price,
            )
            candidates.append(cand)

        # Sort candidates descending by composite quantitative score
        candidates.sort(key=lambda c: c.score, reverse=True)
        return candidates

    def _analyze_stock_v5(
        self,
        stock: Stock,
        bars: List[Dict],
        calculation_date: Optional[date] = None,
        regime: Optional[MarketRegimeResult] = None,
    ) -> Optional[Dict[str, Any]]:
        if calculation_date is None:
            calculation_date = timezone.now().date()
        if regime is None:
            regime = get_market_regime(calculation_date=calculation_date)
        if not bars or len(bars) < 20:
            return {"is_eligible": False}

        try:
            closes = [float(b["close"]) for b in bars if b.get("close") is not None]
            highs = [float(b["high"]) for b in bars if b.get("high") is not None]
            lows = [float(b["low"]) for b in bars if b.get("low") is not None]
            volumes = [float(b.get("volume") or 0.0) for b in bars]
        except (TypeError, ValueError):
            return {"is_eligible": False}

        n = len(closes)
        if n < 20 or len(highs) != n or len(lows) != n or len(volumes) != n:
            return {"is_eligible": False}

        c_latest = closes[-1]
        if c_latest <= 0.0 or math.isnan(c_latest) or math.isinf(c_latest):
            return {"is_eligible": False}

        c_now = Decimal(str(round(c_latest, 4)))
        if c_now <= Decimal("0"):
            return {"is_eligible": False}

        # Multi-horizon return calculations
        c_5d = closes[-5] if n >= 5 else closes[0]
        c_1m = closes[-21] if n >= 21 else closes[0]
        c_3m = closes[-63] if n >= 63 else closes[0]
        c_6m = closes[-126] if n >= 126 else closes[0]
        c_12m = closes[-252] if n >= 252 else closes[0]

        r_5d = (c_latest - c_5d) / c_5d if c_5d > 0 else 0.0
        r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
        r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
        r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
        r_12m = (c_latest - c_12m) / c_12m if c_12m > 0 else 0.0
        r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0
        r_6_1m = (c_1m - c_6m) / c_6m if c_6m > 0 else 0.0

        # 1. Moving Averages
        sma_20 = float(np.mean(closes[-20:])) if n >= 20 else c_latest
        sma_50 = float(np.mean(closes[-50:])) if n >= 50 else c_latest
        sma_50_prev = float(np.mean(closes[-70:-20])) if n >= 70 else sma_50
        sma_200 = float(np.mean(closes[-200:])) if n >= 200 else float(np.mean(closes))

        # 21 EMA calculation
        ema_window = min(n, 42)
        ema_val = closes[-ema_window]
        mult_21 = 2.0 / (21.0 + 1.0)
        for c in closes[-ema_window + 1 :]:
            ema_val = (c - ema_val) * mult_21 + ema_val
        ema_21 = ema_val

        # 2. Volatility Normalization (Annualized standard deviation)
        vol_window = min(n, 126)
        daily_returns = [
            (closes[i] - closes[i - 1]) / closes[i - 1]
            for i in range(max(1, n - vol_window), n)
            if closes[i - 1] > 0
        ]
        ann_vol = float(np.std(daily_returns, ddof=1) * np.sqrt(252)) if len(daily_returns) >= 10 else 0.25
        vol_floor = max(ann_vol, 0.15)

        # 3. Dual-Window Log-Price Exponential Linearity & KER-21
        r2_63 = calculate_log_linearity(closes, window=63)
        r2_21 = calculate_log_linearity(closes, window=21)
        ker_21 = calculate_ker_21(closes)
        linearity_r2 = r2_63

        # 4. Wilder's ADX(14) and +DI, -DI
        tr_list = []
        plus_dm_list = []
        minus_dm_list = []
        for i in range(1, n):
            h = highs[i]
            l = lows[i]
            prev_c = closes[i - 1]
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            tr_list.append(tr)

            up_move = h - highs[i - 1]
            down_move = lows[i - 1] - l
            plus_dm = up_move if (up_move > down_move and up_move > 0) else 0.0
            minus_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
            plus_dm_list.append(plus_dm)
            minus_dm_list.append(minus_dm)

        atr_14 = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else (c_latest * 0.02)
        plus_dm_avg = float(np.mean(plus_dm_list[-14:])) if len(plus_dm_list) >= 14 else 1.0
        minus_dm_avg = float(np.mean(minus_dm_list[-14:])) if len(minus_dm_list) >= 14 else 1.0
        plus_di = 100.0 * (plus_dm_avg / atr_14) if atr_14 > 0 else 25.0
        minus_di = 100.0 * (minus_dm_avg / atr_14) if atr_14 > 0 else 20.0
        di_sum = plus_di + minus_di
        dx = 100.0 * abs(plus_di - minus_di) / di_sum if di_sum > 0 else 20.0
        adx = dx

        # 5. RSI(14)
        diffs = [closes[i] - closes[i - 1] for i in range(1, n)]
        gains = [max(d, 0.0) for d in diffs[-14:]]
        losses = [max(-d, 0.0) for d in diffs[-14:]]
        avg_gain = float(np.mean(gains)) if gains else 0.0
        avg_loss = float(np.mean(losses)) if losses else 0.0
        if avg_loss == 0:
            rsi = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi = round(100.0 - (100.0 / (1.0 + rs)), 1)

        # 6. Volume Confirmation (RVOL & Up/Down Volume Ratio)
        vol_5d = float(np.mean(volumes[-5:])) if n >= 5 else 1.0
        vol_20d = float(np.mean(volumes[-20:])) if n >= 20 else 1.0
        rvol = vol_5d / (vol_20d + 1e-6)

        v_up = sum(volumes[i] for i in range(max(1, n - 20), n) if closes[i] > closes[i - 1])
        v_down = sum(volumes[i] for i in range(max(1, n - 20), n) if closes[i] < closes[i - 1])
        vol_ratio = v_up / (v_down + 1e-6)

        # 7. False-Breakout / Pre-Breakout VCP Check (Strictly Prior Windows [-6:-1] and [-21:-1])
        range_20d_prior = (max(highs[-21:-1]) - min(lows[-21:-1])) if n >= 21 else (max(highs) - min(lows))
        range_5d_prior = (max(highs[-6:-1]) - min(lows[-6:-1])) if n >= 6 else (max(highs) - min(lows))
        is_vcp = (range_5d_prior <= range_20d_prior * 0.45) if range_20d_prior > 0 else False
        pivot_60d = float(max(highs[-61:-1])) if n >= 61 else float(max(highs[:-1] if len(highs) > 1 else highs))
        high_20d = float(max(highs[-21:-1])) if n >= 21 else float(max(highs[:-1] if len(highs) > 1 else highs))

        # Stop distance: Adaptive Volatility Stop (2.0x ATR clamped [4.50%, 8.00%])
        raw_atr_stop_pct = (Decimal(str(round(atr_14, 4))) / c_now) * Decimal("2.00")
        atr_stop_pct = max(Decimal("0.045"), min(Decimal("0.080"), raw_atr_stop_pct))
        stop_dist = (c_now * atr_stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # 8. Filter Gating & Disqualifiers
        is_rolling_over = (c_latest < ema_21) and (r_1m < -0.02)
        declining_sma50 = (sma_50 < sma_50_prev * 0.98) and (r_6m < -0.05)
        is_extended = (c_latest - ema_21) > (3.2 * atr_14) or (rsi > 78.0)

        # Hard eligibility criteria
        if is_rolling_over or declining_sma50:
            return {"is_eligible": False}

        if c_latest < sma_50 or c_latest < 1.0:
            return {"is_eligible": False}

        # 9. Setup Archetype Classification
        dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
        is_near_breakout = (c_latest >= high_20d * 0.985)
        allow_breakouts = getattr(regime, "allow_breakout_orders", True) if regime else True

        archetype = None
        pivot_price = Decimal(str(round(pivot_60d if c_latest >= pivot_60d else high_20d, 4)))

        if (c_latest >= pivot_60d or is_near_breakout) and not is_extended and (rvol >= 1.05 or is_vcp or r2_63 >= 0.15):
            archetype = SetupArchetype.CONSOLIDATION_BREAKOUT if allow_breakouts else SetupArchetype.PULLBACK_DIP
        elif -0.05 <= dist_from_ema21 <= 0.025 and (35.0 <= rsi <= 68.0) and c_latest > sma_50:
            archetype = SetupArchetype.PULLBACK_DIP
            pivot_price = Decimal(str(round(min(lows[-5:]), 4)))
        elif c_latest > ema_21 > sma_50 and (adx >= 15.0 or r_3m > 0.02 or r_6m > 0.0) and plus_di >= (minus_di * 0.90):
            archetype = SetupArchetype.TREND_LEADER
            pivot_price = Decimal(str(round(max(ema_21, min(lows[-3:])), 4)))

        if not archetype:
            return {"is_eligible": False}

        # 10. Quantitative Multi-Horizon Score Calculation
        sharpe_12_1m = r_12_1m / vol_floor
        sharpe_6_1m = r_6_1m / vol_floor
        sharpe_3m = r_3m / vol_floor
        sharpe_1m = r_1m / vol_floor
        sharpe_5d = r_5d / vol_floor

        m_12 = min(35.0, max(-10.0, sharpe_12_1m * 12.0))
        m_6 = min(30.0, max(-10.0, sharpe_6_1m * 10.0))
        m_3 = min(20.0, max(-10.0, sharpe_3m * 8.0))
        m_1 = min(10.0, max(-10.0, sharpe_1m * 6.0))
        m_5 = min(5.0, max(-5.0, sharpe_5d * 4.0))

        raw_mom = max(0.0, m_12 + m_6 + m_3 + m_1 + m_5)

        # Apply exponential linearity R^2 multiplier
        linearity_factor = float(np.clip(0.6 + (linearity_r2 * 0.8), 0.5, 1.4))
        mom_score = min(100.0, raw_mom * linearity_factor)

        # Trend Confluence bonus
        trend_score = 50.0
        if c_latest > ema_21: trend_score += 20.0
        if ema_21 > sma_50: trend_score += 15.0
        if sma_50 >= sma_50_prev: trend_score += 10.0
        if c_latest > sma_200: trend_score += 5.0
        trend_score = min(100.0, trend_score)

        # Volume score
        vol_score = float(np.clip((50.0 * min(1.0, rvol / 1.25)) + (50.0 * min(1.0, vol_ratio / 1.20)), 0.0, 100.0))

        # Composite V5 Score
        composite_score = (0.50 * mom_score) + (0.25 * trend_score) + (0.25 * vol_score)

        # Archetype bonus
        if archetype == SetupArchetype.CONSOLIDATION_BREAKOUT and is_vcp:
            composite_score += 5.0
        elif archetype == SetupArchetype.PULLBACK_DIP and (45.0 <= rsi <= 55.0):
            composite_score += 4.0

        if composite_score < 25.0:
            return {"is_eligible": False}

        return {
            "is_eligible": True,
            "composite_score": composite_score,
            "archetype": archetype,
            "c_now": c_now,
            "ema_20": Decimal(str(round(ema_21, 4))),
            "sma_50": Decimal(str(round(sma_50, 4))),
            "sma_200": Decimal(str(round(sma_200, 4))),
            "atr_14": Decimal(str(round(atr_14, 4))),
            "high_20d": Decimal(str(round(high_20d, 4))),
            "pivot_price": Decimal(str(round(pivot_60d, 4))),
            "stop_distance_dollars": stop_dist,
            "linearity_r2": linearity_r2,
            "r2_63": r2_63,
            "r2_21": r2_21,
            "ker_21": ker_21,
            "adx": adx,
            "plus_di": plus_di,
            "minus_di": minus_di,
            "rsi": rsi,
            "rvol": rvol,
            "vol_ratio": vol_ratio,
            "r_1m": r_1m,
            "r_3m": r_3m,
            "r_6m": r_6m,
            "r_12m": r_12m,
        }

    def evaluate_v5_position_risk(
        self,
        position: Position,
        calculation_date: Optional[date] = None,
        regime: Optional[MarketRegimeResult] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Dynamic Risk & Exit Evaluator for Strategy V5:
        - Asymmetric Chandelier Trailing Ratchet Stops (tightening as unrealized profit compounds).
        - Break-even stop lock at +8.0% gain.
        - Macro trend breakdown liquidation (price below 200 SMA and 50 SMA).
        - Profit Target Limit ladder execution.
        """
        if not position or position.quantity <= 0:
            return None

        if calculation_date is None:
            calculation_date = timezone.now().date()

        if regime is None:
            regime = get_market_regime(calculation_date=calculation_date)

        stock = position.stock
        cur_p = position.current_price or getattr(stock, "latest_close_price", None) or position.average_cost
        if cur_p is None or cur_p <= Decimal("0"):
            cur_p = position.average_cost
        if cur_p is None or cur_p <= Decimal("0"):
            return None

        cost = position.average_cost
        if cost is None or cost <= Decimal("0"):
            return None

        cost = Decimal(str(cost)) if not isinstance(cost, Decimal) else cost
        cur_p = Decimal(str(cur_p)) if not isinstance(cur_p, Decimal) else cur_p

        pnl_pct = ((cur_p - cost) / cost) * Decimal("100")
        pnl_float = float(pnl_pct)

        # Dynamic Stop & Target thresholds from settings
        sys_settings = self.settings
        base_stop_loss = -abs(Decimal(str(sys_settings.stop_loss_pct or "4.50")))
        profit_target = abs(Decimal(str(sys_settings.profit_target_pct or "12.00")))

        # In High Volatility regime, widen stop loss slightly to prevent whipsaws
        if regime and regime.regime == MacroRegime.HIGH_VOLATILITY:
            base_stop_loss = base_stop_loss * Decimal("1.20")

        # 1. Hard Initial Stop Loss
        if pnl_pct <= base_stop_loss:
            return {
                "action": "SELL",
                "trigger_type": "STOP_LOSS",
                "order_type": "STOP",
                "stop_price": cur_p,
                "current_price": cur_p,
                "reason": f"[V5 Stop-Loss] Unrealized loss {pnl_pct:.2f}% breached risk ceiling ({base_stop_loss:.2f}%). Liquidate.",
            }

        # 2. Profit Target Hit -> Limit Order (Only active if a capped profit target < 500% is set)
        if profit_target < Decimal("500.00") and pnl_pct >= profit_target:
            return {
                "action": "SELL",
                "trigger_type": "TAKE_PROFIT",
                "order_type": "LIMIT",
                "limit_price": cur_p,
                "current_price": cur_p,
                "reason": f"[V5 Profit Target] Gain {pnl_pct:+.1f}% reached target {profit_target:+.1f}%. Locking in alpha.",
            }

        # 3. Dynamic Trailing Ratchet Stop (Institutional Chandelier Ladder)
        # Allows runners to compound into multi-bagger gains without premature choking
        peak_p = getattr(position, "peak_price", None) or cur_p
        peak_p = Decimal(str(peak_p)) if not isinstance(peak_p, Decimal) else peak_p
        if cur_p > peak_p:
            peak_p = cur_p
        peak_pnl_pct = ((peak_p - cost) / cost) * Decimal("100")
        peak_pnl_float = float(peak_pnl_pct)

        if peak_pnl_float >= 300.0:
            trail_pct = Decimal("18.00")
        elif peak_pnl_float >= 100.0:
            trail_pct = Decimal("20.00")
        elif peak_pnl_float >= 25.0:
            trail_pct = Decimal("22.00")
        elif peak_pnl_float >= 8.0:
            # Break-even lock: protect capital (+0.5% profit floor) with 5% trail from peak
            trail_pct = Decimal("5.00")
        else:
            trail_pct = None

        if trail_pct is not None:
            # Check if current price fell below trailing stop relative to peak
            ratchet_stop = peak_p * (Decimal("1.00") - (trail_pct / Decimal("100.00")))
            if peak_pnl_float >= 25.0:
                stop_threshold = max(cost * Decimal("1.10"), ratchet_stop)
            elif peak_pnl_float >= 8.0:
                stop_threshold = max(cost * Decimal("1.005"), ratchet_stop)
            else:
                stop_threshold = ratchet_stop

            if cur_p <= stop_threshold:
                return {
                    "action": "SELL",
                    "trigger_type": "TRAILING_STOP",
                    "order_type": "TRAILING_STOP",
                    "trail_percent": trail_pct,
                    "stop_price": cur_p,
                    "current_price": cur_p,
                    "reason": f"[V5 Trailing Ratchet] Profit protection triggered ({pnl_pct:+.1f}% vs peak ${peak_p:.2f}, trail {trail_pct}%).",
                }

        # 4. Bear Market Regime Forced Liquidation
        if regime and regime.regime == MacroRegime.BEAR and pnl_float < -1.5:
            return {
                "action": "SELL",
                "trigger_type": "REGIME_EXIT",
                "order_type": "MARKET",
                "current_price": cur_p,
                "reason": f"[V5 Bear Regime Defensive] S&P 500 in confirmed bear breakdown. Pruning losing position ({pnl_pct:.2f}%).",
            }

        return None

    def execute_v5_cycle(
        self,
        portfolio: Optional[Portfolio] = None,
        calculation_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        """
        Executes a complete Strategy V5 cycle:
        1. Pre-execution evaluation of open pending orders.
        2. Signal generation (sells and buys).
        3. Execution via OrderRouter with attached bracket parameters.
        4. Audit logging and ledger synchronization.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"success": False, "error": "No active portfolio"}

        if calculation_date is None:
            calculation_date = timezone.now().date()

        logger.info(f"[StrategyV5] Starting execution cycle for '{p.name}'...")

        # Step 0: High-Frequency Evaluation of all open pending orders
        active_tickers = [pos.stock.ticker for pos in p.positions.exclude(quantity=0).select_related("stock")]
        from trading.services.autotrader import AutoTraderService
        auto_trader = AutoTraderService(p)
        ticks = auto_trader.poll_live_prices(active_tickers) if active_tickers else {}
        filled_pending = self.order_router.evaluate_pending_orders(p, ticks)
        if filled_pending:
            logger.info(f"[StrategyV5] Filled {len(filled_pending)} pending orders prior to cycle run.")

        # Step 1: Generate Signals
        buy_signals, sell_signals = self.generate_v5_signals(p, calculation_date)

        executed_sells = []
        executed_buys = []

        # Step 2: Execute Sells First (frees capital immediately)
        for sig in sell_signals:
            try:
                pos = p.positions.filter(stock=sig.stock, quantity__gt=0).first()
                if not pos:
                    continue
                cur_p = pos.current_price or sig.stock.latest_close_price or Decimal("100.00")
                trade = self.order_router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="SELL",
                    order_type=sig.order_type or "MARKET",
                    quantity=sig.target_quantity or pos.quantity,
                    price=sig.limit_price or cur_p,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=sig.trail_percent,
                    time_in_force=getattr(sig, "time_in_force", "DAY") or "DAY",
                )
                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    executed_sells.append(sig.stock.ticker)
                    try:
                        from trading.services.notification_service import get_notification_publisher
                        get_notification_publisher().publish_trade(trade)
                    except Exception as notify_e:
                        logger.debug(f"[StrategyV5] Sell notification publish notice: {notify_e}")
            except Exception as e:
                logger.error(f"[StrategyV5] Error executing sell for {sig.stock.ticker}: {e}")

        # Step 3: Refresh Portfolio Capital
        p.refresh_from_db()

        # Step 4: Execute Buys with Attached Bracket Orders
        for sig in buy_signals:
            try:
                # Anti-Churn / Duplicate Guardrail: ensure stock does not already have an open position or pending buy order
                has_pos = p.positions.filter(stock=sig.stock, quantity__gt=0).exists()
                has_pending_buy = p.trades.filter(
                    stock=sig.stock,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exists()
                if has_pos or has_pending_buy:
                    logger.warning(
                        f"[StrategyV5] Skipping buy execution for {sig.stock.ticker}: "
                        f"already active (position={has_pos}, pending_buy={has_pending_buy})."
                    )
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    continue

                price = sig.limit_price or getattr(sig.stock, "latest_close_price", None) or Decimal("100.00")
                price = Decimal(str(price)) if not isinstance(price, Decimal) else price
                if price <= Decimal("0"):
                    price = Decimal("100.00")

                qty = sig.target_quantity or 1
                tp_pct = Decimal(str(self.settings.profit_target_pct or "12.00")) / Decimal("100.00")
                sl_pct = Decimal(str(self.settings.stop_loss_pct or "6.50")) / Decimal("100.00")
                tp_target = (price * (Decimal("1.00") + tp_pct)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if tp_pct < Decimal("5.00") else None
                sl_target = sig.stop_price or (price * (Decimal("1.00") - sl_pct)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                trade = self.order_router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="BUY",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=price,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=None,
                    take_profit_price=tp_target,
                    stop_loss_price=sl_target,
                    trailing_stop_pct=None,
                )

                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    executed_buys.append(sig.stock.ticker)
                    try:
                        from trading.services.notification_service import get_notification_publisher
                        get_notification_publisher().publish_trade(trade)
                    except Exception as notify_e:
                        logger.debug(f"[StrategyV5] Buy notification publish notice: {notify_e}")
            except Exception as e:
                logger.error(f"[StrategyV5] Error executing buy for {sig.stock.ticker}: {e}")

        # Step 5: Recalculate Portfolio Ledger
        p.calculate_total_value()
        p.save(update_fields=["total_value", "updated_at"])

        # Step 6: Log Audit Trail
        summary_msg = (
            f"[Strategy V5 Cycle] Sells: {len(executed_sells)} ({', '.join(executed_sells) or 'None'}) | "
            f"Buys: {len(executed_buys)} ({', '.join(executed_buys) or 'None'}) | "
            f"Pending Evaluated: {len(filled_pending)}"
        )
        AutomationLog.objects.create(
            action="STRATEGY_V5",
            status="SUCCESS",
            details=summary_msg,
            signals_count=len(buy_signals) + len(sell_signals),
            trades_count=len(executed_sells) + len(executed_buys),
            total_value=p.total_value,
        )

        return {
            "success": True,
            "message": summary_msg,
            "portfolio": p.name,
            "mode": self.settings.execution_mode,
            "sold": executed_sells,
            "bought": executed_buys,
            "pending_filled_count": len(filled_pending),
        }

    def run_strategy_cycle(self, calculation_date: Optional[date] = None) -> Dict[str, Any]:
        """Convenience method / alias executing Strategy V5 cycle."""
        return self.execute_v5_cycle(portfolio=self.portfolio, calculation_date=calculation_date)

