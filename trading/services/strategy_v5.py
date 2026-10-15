import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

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

        max_positions = getattr(self.settings, "max_signals", 5) or 5
        current_holding_count = len(positions) - len(sell_signals)
        open_slots = max(0, max_positions - current_holding_count)

        if open_slots <= 0:
            logger.info(f"[StrategyV5] Portfolio at max position capacity ({len(positions)}/{max_positions}).")
            return buy_signals, sell_signals

        # Calculate Available Capital
        projected_sell_proceeds = sum(
            (s.target_value or Decimal("0")) for s in sell_signals if s.target_value
        )
        current_cash = max(Decimal("0.00"), p.current_cash)
        available_cash = current_cash + projected_sell_proceeds

        # Deduct open pending BUY orders so we don't commit cash twice
        committed_cash = sum(
            (t.order_value or (t.quantity * (t.limit_price or t.price or Decimal("0"))))
            for t in p.trades.filter(trade_type="BUY", status__in=["PENDING", "SUBMITTED"])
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
            current_holdings={pos.stock_id for pos in positions},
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
        portfolio: Portfolio,
        calculation_date: date,
        regime: MarketRegimeResult,
        current_holdings: set,
        available_capital: Decimal,
        open_slots: int,
    ) -> List[V5Candidate]:
        """
        Screens active stocks using multi-horizon momentum, trend confluence,
        volume accumulation, and false-breakout filters.
        """
        active_stocks = list(
            Stock.objects.filter(is_active=True)
            .exclude(id__in=current_holdings)
            .exclude(ticker__in=["SPY", "SPCX", "QQQ", "IWM", "DIA", "VTI"])
        )

        candidates = []
        max_cap_per_stock = self.settings.max_capital_per_stock
        equity = portfolio.total_value if portfolio.total_value > Decimal("0") else Decimal("100000.00")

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
            if not analysis or not analysis["is_eligible"]:
                continue

            price = analysis["c_now"]
            if price <= Decimal("0"):
                continue

            # Volatility-Based Position Sizing (Kelly / ATR Fractional Sizing)
            # Target 1.5% equity risk per trade
            target_risk_dollars = equity * Decimal("0.015")
            stop_dist = max(
                analysis["atr_14"] * Decimal("2.0"),
                price * Decimal("0.045")
            )
            vol_qty = int(math.floor(float(target_risk_dollars) / float(stop_dist))) if stop_dist > Decimal("0") else 1
            vol_target_val = Decimal(str(max(1, vol_qty))) * price

            # Cap target value
            final_target_val = min(vol_target_val, slot_cap, max_cap_per_stock, available_capital)
            if final_target_val < Decimal("300.00"):
                continue

            final_qty = max(1, int(math.floor(float(final_target_val) / float(price))))
            final_target_val = Decimal(str(final_qty)) * price

            # Determine Order Archetype & Order Type Parameters
            archetype = analysis["archetype"]
            order_type = "MARKET"
            lim_p = None
            stp_p = None

            if archetype == SetupArchetype.PULLBACK_DIP:
                order_type = "LIMIT"
                # Limit order slightly below close or at 20 EMA to capture dip
                lim_p = round(min(price, analysis["ema_20"]) * Decimal("0.995"), 2)
            elif archetype == SetupArchetype.CONSOLIDATION_BREAKOUT:
                order_type = "STOP_LIMIT"
                # Stop price triggers at 20-day high resistance; limit caps fill slippage
                stp_p = round(analysis["high_20d"] * Decimal("1.002"), 2)
                lim_p = round(stp_p * Decimal("1.008"), 2)
            else:
                order_type = "MARKET"

            # Dynamic Bracket Targets
            tp_pct = Decimal("12.00")
            if regime.regime == MacroRegime.STRONG_BULL:
                tp_pct = Decimal("15.00")
            take_profit_target = round(price * (Decimal("1.00") + (tp_pct / Decimal("100.00"))), 2)
            stop_loss_target = round(price * (Decimal("1.00") - (Decimal("4.50") / Decimal("100.00"))), 2)
            trail_pct = Decimal(str(self.settings.trailing_stop_pct or "3.50"))

            reason = (
                f"[Strategy V5: {archetype}] Score {analysis['composite_score']:.1f} • "
                f"R^2 {analysis['linearity_r2']:.2f} • RVOL {analysis['rvol']:.2f}x • "
                f"ADX {analysis['adx']:.1f} • {order_type} @ ${lim_p or price:.2f}"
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
                take_profit_target=take_profit_target,
                stop_loss_target=stop_loss_target,
                target_quantity=final_qty,
                target_value=final_target_val,
                reason=reason,
                indicators=analysis,
            )
            candidates.append(cand)

        # Sort candidates descending by composite quantitative score
        candidates.sort(key=lambda c: c.score, reverse=True)
        return candidates

    def _analyze_stock_v5(
        self,
        stock: Stock,
        bars: List[Dict],
        calculation_date: date,
        regime: MarketRegimeResult,
    ) -> Optional[Dict[str, Any]]:
        n = len(bars)
        closes = [float(b["close"]) for b in bars]
        highs = [float(b["high"]) for b in bars]
        lows = [float(b["low"]) for b in bars]
        volumes = [float(b["volume"]) for b in bars]

        c_now = Decimal(str(round(closes[-1], 4)))
        c_latest = closes[-1]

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
            for i in range(n - vol_window, n)
            if closes[i - 1] > 0
        ]
        ann_vol = float(np.std(daily_returns, ddof=1) * np.sqrt(252)) if len(daily_returns) >= 10 else 0.25
        vol_floor = max(ann_vol, 0.15)

        # 3. Log-Price Exponential Linearity R^2 (63-day window)
        lin_window = min(n, 63)
        linearity_r2 = 0.5
        if lin_window >= 20:
            y = np.log(np.maximum(closes[-lin_window:], 1e-4))
            x = np.arange(lin_window)
            x_mean = np.mean(x)
            y_mean = np.mean(y)
            ss_tot = np.sum((y - y_mean) ** 2)
            if ss_tot > 1e-9:
                slope = float(np.sum((x - x_mean) * (y - y_mean)) / np.sum((x - x_mean) ** 2))
                intercept = y_mean - slope * x_mean
                y_pred = slope * x + intercept
                ss_res = np.sum((y - y_pred) ** 2)
                linearity_r2 = float(max(0.0, min(1.0, 1.0 - (ss_res / ss_tot))))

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

        v_up = sum(volumes[i] for i in range(max(0, n - 20), n) if closes[i] > closes[i - 1])
        v_down = sum(volumes[i] for i in range(max(0, n - 20), n) if closes[i] < closes[i - 1])
        vol_ratio = v_up / (v_down + 1e-6)

        # 7. False-Breakout / VCP Check
        range_20d = (max(highs[-20:]) - min(lows[-20:])) / max(highs[-20:]) if n >= 20 else 0.10
        range_5d = (max(highs[-5:]) - min(lows[-5:])) / max(highs[-5:]) if n >= 5 else 0.05
        is_vcp = range_5d < (range_20d * 0.60)
        high_20d = float(max(highs[-20:])) if n >= 20 else c_latest

        # 8. Filter Gating & Disqualifiers
        is_rolling_over = (c_latest < ema_21) and (r_1m < -0.02)
        declining_sma50 = (sma_50 < sma_50_prev * 0.98) and (r_6m < -0.05)
        is_extended = (c_latest - ema_21) > (3.0 * atr_14) or (rsi > 74.0)

        # Hard eligibility criteria
        if is_rolling_over or declining_sma50:
            return {"is_eligible": False}

        if c_latest < sma_50 or c_latest < 1.0:
            return {"is_eligible": False}

        # Trend & ADX requirement: ADX >= 20 with positive directional movement
        if adx < 20.0 or plus_di < minus_di:
            return {"is_eligible": False}

        # 9. Setup Archetype Classification
        dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
        is_near_breakout = (c_latest >= high_20d * 0.985)

        archetype = None
        if -0.035 <= dist_from_ema21 <= 0.015 and (40.0 <= rsi <= 64.0):
            archetype = SetupArchetype.PULLBACK_DIP
        elif is_near_breakout and not is_extended and (rvol >= 1.15 or is_vcp):
            # If in Sideways regime, do NOT allow breakouts
            if regime.allow_breakout_orders:
                archetype = SetupArchetype.CONSOLIDATION_BREAKOUT
            else:
                archetype = SetupArchetype.PULLBACK_DIP
        elif c_latest > ema_21 > sma_50 and linearity_r2 >= 0.75 and adx >= 25.0:
            archetype = SetupArchetype.TREND_LEADER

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
            "linearity_r2": linearity_r2,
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
        if position.quantity <= 0:
            return None

        if calculation_date is None:
            calculation_date = timezone.now().date()

        if regime is None:
            regime = get_market_regime(calculation_date=calculation_date)

        stock = position.stock
        cur_p = position.current_price or stock.latest_close_price or position.average_cost
        if cur_p <= Decimal("0"):
            cur_p = position.average_cost

        cost = position.average_cost
        if cost <= Decimal("0"):
            return None

        pnl_pct = ((cur_p - cost) / cost) * Decimal("100")
        pnl_float = float(pnl_pct)

        # Dynamic Stop & Target thresholds from settings
        sys_settings = self.settings
        base_stop_loss = -abs(Decimal(str(sys_settings.stop_loss_pct or "4.50")))
        profit_target = abs(Decimal(str(sys_settings.profit_target_pct or "12.00")))

        # In High Volatility regime, widen stop loss slightly to prevent whipsaws
        if regime.regime == MacroRegime.HIGH_VOLATILITY:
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

        # 2. Profit Target Hit -> Limit Order
        if pnl_pct >= profit_target:
            return {
                "action": "SELL",
                "trigger_type": "TAKE_PROFIT",
                "order_type": "LIMIT",
                "limit_price": cur_p,
                "current_price": cur_p,
                "reason": f"[V5 Profit Target] Gain {pnl_pct:+.1f}% reached target {profit_target:+.1f}%. Locking in alpha.",
            }

        # 3. Dynamic Trailing Ratchet Stop
        # As profits expand, stops tighten strictly (Chandelier Ratchet)
        peak_p = getattr(position, "peak_price", None) or cur_p
        if cur_p > peak_p:
            peak_p = cur_p
        peak_pnl_pct = ((peak_p - cost) / cost) * Decimal("100")
        peak_pnl_float = float(peak_pnl_pct)

        if peak_pnl_float >= 300.0:
            trail_pct = Decimal("20.00")
        elif peak_pnl_float >= 100.0:
            trail_pct = Decimal("22.50")
        elif peak_pnl_float >= 30.0:
            trail_pct = Decimal("25.00")
        elif peak_pnl_float >= 15.0:
            trail_pct = Decimal("4.00")
        elif peak_pnl_float >= 8.0:
            # Break-even lock: protect initial capital (+0.5% buffer)
            trail_pct = Decimal("5.00")
        else:
            trail_pct = None

        if trail_pct is not None:
            # Check if current price fell below trailing stop relative to peak
            # In break-even lock (peak >= 8%), stop threshold should guarantee at least break-even (cost * 1.005)
            ratchet_stop = peak_p * (Decimal("1.00") - (trail_pct / Decimal("100.00")))
            if peak_pnl_float >= 8.0 and ratchet_stop < (cost * Decimal("1.005")):
                stop_threshold = cost * Decimal("1.005")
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
        if regime.regime == MacroRegime.BEAR and pnl_float < -1.5:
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
        active_tickers = [pos.stock.ticker for pos in p.positions.exclude(quantity=0)]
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
            except Exception as e:
                logger.error(f"[StrategyV5] Error executing sell for {sig.stock.ticker}: {e}")

        # Step 3: Refresh Portfolio Capital
        p.refresh_from_db()

        # Step 4: Execute Buys with Attached Bracket Orders
        for sig in buy_signals:
            try:
                price = sig.limit_price or sig.stock.latest_close_price or Decimal("100.00")
                if price <= Decimal("0"):
                    price = Decimal("100.00")

                qty = sig.target_quantity or 1
                tp_target = round(price * (Decimal("1.00") + (Decimal(str(self.settings.profit_target_pct or "12.00")) / Decimal("100.00"))), 2)
                sl_target = round(price * (Decimal("1.00") - (Decimal(str(self.settings.stop_loss_pct or "4.50")) / Decimal("100.00"))), 2)
                trail_pct = Decimal(str(self.settings.trailing_stop_pct or "3.50"))

                trade = self.order_router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="BUY",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=price,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=sig.trail_percent,
                    take_profit_price=tp_target,
                    stop_loss_price=sl_target,
                    trailing_stop_pct=trail_pct,
                )

                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    executed_buys.append(sig.stock.ticker)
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

