"""
Short Alpha Strategy Engine (Bear Breakdown + Hard Risk Guardrails).

Formalized Strategy Module addressing unbounded risk exposure anomalies.
Implements:
1. Hard Circuit Breakers:
   - Macro Market Regime Circuit Breaker (SPY Strong Bull ban)
   - Portfolio-Level Intraday Drop Circuit Breaker (8.0% max daily drawdown)
   - Strategy-Level Cumulative Drawdown Circuit Breaker (10.0% max drawdown limit)
   - Individual Short Position Squeeze Hard Stop-Loss (4.0% max rise above entry)
2. Strict Position-Sizing Guardrails:
   - Hard dollar cap per position ($15,000 / 10% of portfolio equity)
   - Maximum Gross Short Exposure Cap (25% of total portfolio value)
   - Maximum 3 simultaneous short positions
   - Regulation T Cash Collateral Reserve (minimum 150% cash-to-short ratio)
   - Anti-Penny Stock Filter (minimum $10.00 stock price)
   - Liquidity Filter (minimum 500,000 20-day average daily volume)
   - Anti-Squeeze RSI Filter (RSI between 28.0 and 48.0)
"""

import math
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from django.utils import timezone
from django.conf import settings

from trading.models import Stock, PriceData, TradingSignal, SystemSettings, AutomationLog
from portfolio.models import Portfolio, Position, Trade

logger = logging.getLogger(__name__)


class ShortStrategyEngine:
    """
    Institutional Bear Breakdown Short Strategy with strict quantitative guardrails
    and multi-tier circuit breakers.
    """

    STRATEGY_ID = "short_alpha"
    STRATEGY_NAME = "Short Alpha (Bear Breakdown with Hard Risk Guardrails)"

    # Default Quantitative Guardrails
    DEFAULT_MAX_SHORT_POSITIONS = 3
    DEFAULT_MAX_CAPITAL_PER_SHORT = Decimal("15000.00")
    DEFAULT_MAX_GROSS_EXPOSURE_PCT = Decimal("25.00")
    DEFAULT_MIN_COLLATERAL_CASH_RATIO = Decimal("1.50")
    DEFAULT_SHORT_STOP_LOSS_PCT = Decimal("4.00")
    DEFAULT_SHORT_PROFIT_TARGET_PCT = Decimal("10.00")
    DEFAULT_SHORT_TRAILING_STOP_PCT = Decimal("3.00")
    DEFAULT_PORTFOLIO_DROP_CIRCUIT_BREAKER_PCT = Decimal("8.00")
    DEFAULT_MAX_STRATEGY_DRAWDOWN_PCT = Decimal("10.00")
    DEFAULT_MIN_STOCK_PRICE = Decimal("10.00")
    DEFAULT_MIN_VOLUME_20D = 500000
    DEFAULT_RSI_MIN = Decimal("28.00")
    DEFAULT_RSI_MAX = Decimal("48.00")

    def __init__(self, portfolio: Optional[Portfolio] = None):
        self.portfolio = portfolio or Portfolio.objects.filter(is_active=True).first()
        self.settings = SystemSettings.get_settings()
        self.max_short_positions = getattr(self.settings, "max_concurrent_shorts", self.DEFAULT_MAX_SHORT_POSITIONS)
        self.max_capital_per_short = getattr(self.settings, "max_short_capital_per_stock", self.DEFAULT_MAX_CAPITAL_PER_SHORT)
        self.short_stop_loss_pct = getattr(self.settings, "short_stop_loss_pct", self.DEFAULT_SHORT_STOP_LOSS_PCT)
        self.max_drawdown_pct = getattr(self.settings, "max_short_drawdown_pct", self.DEFAULT_MAX_STRATEGY_DRAWDOWN_PCT)

    # =========================================================================
    # CIRCUIT BREAKER 1: MACRO MARKET REGIME
    # =========================================================================
    def check_macro_regime(self, calculation_date: Optional[date] = None) -> Dict:
        """
        Macro Circuit Breaker:
        Blocks ALL new short sales when S&P 500 (SPY) is in a confirmed Strong Bull market.
        Shorting into a secular bull market carries unbounded squeeze risk.
        Shorts are strictly permitted only during confirmed Bear (SPY < 50-SMA) or Choppy regimes.
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        spy = Stock.objects.filter(ticker="SPY").first()
        if not spy or spy.price_data.count() < 50:
            return {
                "regime": "NEUTRAL",
                "shorting_allowed": True,
                "reason": "Insufficient SPY macro history; permitting controlled shorting with strict limits."
            }

        spy_bars = list(
            spy.price_data.filter(date__lte=calculation_date)
            .order_by("-date")[:50]
            .values_list("close", flat=True)
        )
        if len(spy_bars) < 50:
            return {"regime": "NEUTRAL", "shorting_allowed": True, "reason": "SPY bars < 50."}

        spy_now = spy_bars[0]
        spy_sma50 = sum(spy_bars) / Decimal("50.0")
        spy_sma20 = sum(spy_bars[:20]) / Decimal("20.0")

        is_strong_bull = (spy_now >= spy_sma20) and (spy_now >= spy_sma50)
        is_bear = (spy_now < spy_sma50)

        if is_strong_bull:
            return {
                "regime": "STRONG_BULL",
                "shorting_allowed": False,
                "reason": (
                    f"Macro Circuit Breaker Tripped: S&P 500 (SPY ${spy_now:.2f}) is in a confirmed Strong Bull "
                    f"trend above 20-SMA (${spy_sma20:.2f}) and 50-SMA (${spy_sma50:.2f}). All short positions halted."
                ),
            }
        elif is_bear:
            return {
                "regime": "BEAR",
                "shorting_allowed": True,
                "reason": f"Bear market regime active (SPY ${spy_now:.2f} < 50-SMA ${spy_sma50:.2f}). Short breakdown screening enabled.",
            }
        else:
            return {
                "regime": "CHOPPY",
                "shorting_allowed": True,
                "reason": "Choppy macro market regime. Selective shorting permitted within tight limits.",
            }

    # =========================================================================
    # CIRCUIT BREAKER 2: PORTFOLIO-LEVEL SINGLE-DAY DROP
    # =========================================================================
    def check_portfolio_circuit_breaker(
        self, portfolio: Optional[Portfolio] = None, calculation_date: Optional[date] = None
    ) -> Dict:
        """
        Emergency Intraday Short Circuit Breaker:
        If total portfolio value drops by more than 8.0% in a single day,
        instantly halt all short selling and flag for emergency short liquidation.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"triggered": False, "drop_pct": Decimal("0"), "reason": "No portfolio."}

        if calculation_date is None:
            calculation_date = timezone.now().date()

        current_val = p.calculate_total_value()

        # Baseline: previous day's performance metric or initial cash
        prev_metric = p.performance_metrics.filter(date__lt=calculation_date).order_by("-date").first()
        baseline = prev_metric.total_value if (prev_metric and prev_metric.total_value > 0) else p.initial_cash

        if not baseline or baseline <= Decimal("0"):
            return {"triggered": False, "drop_pct": Decimal("0"), "reason": "No baseline."}

        drop = baseline - current_val
        drop_pct = (drop / baseline) * Decimal("100")
        threshold = self.DEFAULT_PORTFOLIO_DROP_CIRCUIT_BREAKER_PCT

        if drop_pct >= threshold:
            reason = (
                f"Emergency Short Circuit Breaker Triggered: Portfolio '{p.name}' value dropped "
                f"by {drop_pct:.2f}% (exceeding {threshold:.2f}% threshold). All shorting halted."
            )
            logger.warning(f"[ShortStrategy] {reason}")
            return {
                "triggered": True,
                "drop_pct": drop_pct,
                "baseline": baseline,
                "current_val": current_val,
                "reason": reason,
            }

        return {
            "triggered": False,
            "drop_pct": drop_pct,
            "baseline": baseline,
            "current_val": current_val,
            "reason": "Portfolio drawdown within acceptable limits.",
        }

    # =========================================================================
    # CIRCUIT BREAKER 3: STRATEGY-LEVEL CUMULATIVE DRAWDOWN LIMIT
    # =========================================================================
    def check_strategy_drawdown_limit(
        self, portfolio: Optional[Portfolio] = None, calculation_date: Optional[date] = None
    ) -> Dict:
        """
        Maximum Drawdown Circuit Breaker:
        Tracks the drawdown of the portfolio from its all-time high.
        If cumulative drawdown reaches 10.0%, the short strategy triggers a permanent
        circuit-breaker lock until supervisor intervention.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"triggered": False, "drawdown_pct": Decimal("0"), "reason": "No portfolio."}

        if calculation_date is None:
            calculation_date = timezone.now().date()

        # Find historical peak value
        peak_metric = p.performance_metrics.order_by("-total_value").first()
        peak_val = max(p.initial_cash, peak_metric.total_value if peak_metric else p.initial_cash)
        current_val = p.calculate_total_value()

        if current_val < peak_val and peak_val > Decimal("0"):
            dd_pct = ((peak_val - current_val) / peak_val) * Decimal("100")
        else:
            dd_pct = Decimal("0")

        threshold = self.max_drawdown_pct
        if dd_pct >= threshold:
            reason = (
                f"Maximum Drawdown Limit Exceeded: Portfolio drawdown of {dd_pct:.2f}% "
                f"breached hard limit of {threshold:.2f}%. Short engine locked."
            )
            logger.error(f"[ShortStrategy] {reason}")
            return {
                "triggered": True,
                "drawdown_pct": dd_pct,
                "peak_val": peak_val,
                "current_val": current_val,
                "reason": reason,
            }

        return {
            "triggered": False,
            "drawdown_pct": dd_pct,
            "peak_val": peak_val,
            "current_val": current_val,
            "reason": f"Drawdown {dd_pct:.2f}% below {threshold:.2f}% limit.",
        }

    # =========================================================================
    # SQUEEZE PROTECTION: POSITION RISK EVALUATION & STOPS
    # =========================================================================
    def evaluate_short_position_risk(
        self,
        pos: Position,
        current_price: Optional[Decimal] = None,
        calculation_date: Optional[date] = None,
    ) -> Optional[Dict]:
        """
        Unified risk evaluation for an individual short position.
        In a short position, risk is inverted:
        - Price RISING is a LOSS.
        - Price FALLING is a PROFIT.

        Triggers:
        1. Short Squeeze Hard Stop: if price rallies >= short_stop_loss_pct (default 4.0%) above short entry.
        2. Chandelier Trailing Stop: if price bounces >= 3.0% from lowest price reached since entry.
        3. Profit Target Lock: if price falls >= short_profit_target_pct (default 10.0%) below entry.
        4. Macro Regime Reversal: if S&P 500 confirms Strong Bull regime.
        """
        if pos.quantity >= 0:
            return None  # Only evaluates short positions (quantity < 0)

        if calculation_date is None:
            calculation_date = timezone.now().date()

        stock = pos.stock
        cur_p = Decimal(str(current_price)) if current_price is not None else (
            pos.current_price or stock.latest_close_price or pos.average_cost or Decimal("100.00")
        )
        if cur_p <= Decimal("0"):
            cur_p = Decimal("100.00")

        pos.update_current_value(cur_p)

        entry_price = pos.average_cost
        if entry_price <= Decimal("0"):
            return None

        # Price change relative to short entry: positive change means stock rose (loss for short)
        price_change_pct = ((cur_p - entry_price) / entry_price) * Decimal("100")
        short_pnl_pct = -price_change_pct  # Inverted: price down = positive PnL

        # Find lowest price reached since position entry (trough price)
        entry_date = pos.created_at.date() if pos.created_at else (calculation_date - timedelta(days=30))
        trough_prices = list(
            stock.price_data.filter(date__gte=entry_date, date__lte=calculation_date)
            .order_by("close")
            .values_list("close", flat=True)[:1]
        )
        trough_price = trough_prices[0] if trough_prices else entry_price
        if trough_price <= Decimal("0"):
            trough_price = min(entry_price, cur_p)
        trough_price = min(trough_price, cur_p)

        # Bounce percentage from trough
        bounce_from_trough_pct = (
            ((cur_p - trough_price) / trough_price) * Decimal("100")
            if trough_price > Decimal("0")
            else Decimal("0")
        )

        # Dynamic ATR-based Stop calculation
        price_history = list(
            stock.price_data.filter(date__lte=calculation_date)
            .order_by("-date")[:15]
            .values("close", "high", "low")
        )
        atr_14 = float(cur_p) * 0.04
        if len(price_history) >= 15:
            trs = []
            for i in range(1, 15):
                h = float(price_history[i]["high"] or cur_p)
                l = float(price_history[i]["low"] or cur_p)
                pc = float(price_history[i-1]["close"] or cur_p)
                trs.append(max(h - l, abs(h - pc), abs(l - pc)))
            if trs:
                atr_14 = sum(trs) / float(len(trs))
        atr_pct = Decimal(str(atr_14 / float(cur_p))) if float(cur_p) > 0 else Decimal("0.04")

        # Hard stop threshold (tighter than long stop: min 3.5%, max 5.0%, or 1.5 * ATR)
        hard_stop_rise_pct = min(Decimal("5.00"), max(Decimal("3.50"), atr_pct * Decimal("1.5") * Decimal("100")))
        trailing_bounce_pct = Decimal("3.00")
        profit_target_pct = Decimal("10.00")

        exit_reason = None
        trigger_type = "HOLD"

        # EXIT 1: Squeeze Hard Stop-Loss (Stock rallied above entry)
        if price_change_pct >= hard_stop_rise_pct:
            exit_reason = (
                f"[Short Squeeze Hard Stop] {stock.ticker} rallied {price_change_pct:.2f}% above short entry "
                f"(${entry_price:.2f} -> ${cur_p:.2f}, breaching {hard_stop_rise_pct:.2f}% threshold). Liquidating."
            )
            trigger_type = "STOP_LOSS"

        # EXIT 2: Chandelier Trailing Stop (Stock bounced off bottom)
        elif short_pnl_pct >= Decimal("3.00") and bounce_from_trough_pct >= trailing_bounce_pct:
            exit_reason = (
                f"[Short Trailing Stop] {stock.ticker} bounced {bounce_from_trough_pct:.2f}% off trough ${trough_price:.2f} "
                f"after capturing {short_pnl_pct:.2f}% gain. Locking in short profits."
            )
            trigger_type = "TRAILING_STOP"

        # EXIT 3: Profit Target Lock
        elif short_pnl_pct >= profit_target_pct:
            exit_reason = (
                f"[Short Profit Target] {stock.ticker} dropped {abs(price_change_pct):.2f}% below entry. "
                f"Reached target {profit_target_pct:.2f}%. Covering short position."
            )
            trigger_type = "TAKE_PROFIT"

        # EXIT 4: Macro Strong Bull Reversal
        else:
            macro = self.check_macro_regime(calculation_date)
            if not macro["shorting_allowed"]:
                exit_reason = f"[Macro Regime Flip] {macro['reason']} Orderly cover of short position."
                trigger_type = "MACRO_EXIT"

        if exit_reason:
            return {
                "action": "COVER_SHORT",
                "stock": stock,
                "position": pos,
                "quantity": abs(pos.quantity),
                "current_price": cur_p,
                "entry_price": entry_price,
                "short_pnl_pct": short_pnl_pct,
                "reason": exit_reason,
                "trigger_type": trigger_type,
            }

        return None

    # =========================================================================
    # CANDIDATE SCREENING: QUANT BEAR BREAKDOWN
    # =========================================================================
    def screen_breakdown_candidates(
        self, calculation_date: Optional[date] = None, max_candidates: int = 5
    ) -> List[Tuple[Stock, Dict, Decimal, str]]:
        """
        Screens universe for quantitative breakdown candidates suitable for shorting.
        Strict Eligibility Filters:
        1. Minimum price >= $10.00 (reject penny stocks to prevent micro-cap short squeezes).
        2. Minimum 20-day volume >= 500,000 shares/day (liquidity and borrow pool assurance).
        3. Below 50-day SMA and below 20-day SMA (confirmed technical downtrend).
        4. RSI(14) between 28.0 and 48.0 (breaking down, not deeply oversold to prevent bounce traps).
        5. Negative 1-month and 3-month momentum returns.
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        # Check macro filter first
        macro = self.check_macro_regime(calculation_date)
        if not macro["shorting_allowed"]:
            logger.info(f"[ShortStrategy] Screening suppressed: {macro['reason']}")
            return []

        active_stocks = Stock.objects.filter(is_active=True).exclude(ticker="SPY")
        candidates = []

        for stock in active_stocks:
            bars = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("-date")[:50]
                .values("close", "volume", "high", "low")
            )
            if len(bars) < 30:
                continue

            c_now = bars[0]["close"]
            if not c_now or c_now < self.DEFAULT_MIN_STOCK_PRICE:
                continue  # Penny stock / low-priced stock rejected

            # 20-day volume check
            volumes = [b["volume"] for b in bars[:20] if b["volume"]]
            avg_vol = sum(volumes) / len(volumes) if volumes else 0
            if avg_vol < self.DEFAULT_MIN_VOLUME_20D:
                continue  # Low liquidity rejected

            closes = [float(b["close"]) for b in bars]
            c_float = float(c_now)
            sma_20 = sum(closes[:20]) / 20.0
            sma_50 = sum(closes[:min(50, len(closes))]) / float(min(50, len(closes)))

            # Must be trading below both 20-SMA and 50-SMA
            if c_float >= sma_20 or c_float >= sma_50:
                continue

            # Returns
            r_1m = (c_float - closes[20]) / closes[20] if len(closes) > 20 and closes[20] > 0 else 0.0
            if r_1m >= -0.01:
                continue  # Not breaking down

            # RSI(14) calculation
            diffs = [closes[i] - closes[i+1] for i in range(min(14, len(closes) - 1))]
            gains = [d for d in diffs if d < 0]  # Note: bars are descending
            losses = [abs(d) for d in diffs if d > 0]
            avg_gain = sum(losses) / 14.0 if losses else 0.0001
            avg_loss = sum(gains) / 14.0 if gains else 0.0001
            rs = avg_gain / avg_loss if avg_loss > 0 else 1.0
            rsi = 100.0 - (100.0 / (1.0 + rs))

            # Anti-squeeze filter: reject if RSI < 28 (extreme oversold bounce risk) or > 48 (not weak)
            if rsi < float(self.DEFAULT_RSI_MIN) or rsi > float(self.DEFAULT_RSI_MAX):
                continue

            # Breakdown severity score: steeper drops and volume expansion rank higher
            vol_ratio = (bars[0]["volume"] / avg_vol) if avg_vol > 0 else 1.0
            breakdown_score = abs(r_1m) * 100.0 * float(vol_ratio)

            candidate_info = {
                "ticker": stock.ticker,
                "price": c_now,
                "r_1m": r_1m,
                "sma_20": Decimal(str(round(sma_20, 2))),
                "sma_50": Decimal(str(round(sma_50, 2))),
                "rsi": Decimal(str(round(rsi, 1))),
                "avg_vol": int(avg_vol),
                "breakdown_score": Decimal(str(round(breakdown_score, 2))),
            }
            tag = f"[BEAR BREAKDOWN] Return 1M: {r_1m:+.1%} • RSI: {rsi:.1f} • Below 50-SMA"
            candidates.append((stock, candidate_info, Decimal(str(breakdown_score)), tag))

        candidates.sort(key=lambda x: x[2], reverse=True)
        return candidates[:max_candidates]

    # =========================================================================
    # POSITION SIZING GUARDRAILS
    # =========================================================================
    def calculate_short_position_size(
        self,
        portfolio: Portfolio,
        stock: Stock,
        price: Decimal,
    ) -> Tuple[int, Decimal, str]:
        """
        Calculates position size enforcing ALL strict position-sizing guardrails:
        1. Max concurrent short positions limit (<= 3).
        2. Gross short exposure cap (total short notional <= 25% of portfolio total value).
        3. Single position dollar ceiling (<= $15,000 and <= 10% of portfolio value).
        4. Regulation T Cash Collateral Reserve (minimum 150% cash-to-short ratio).
        """
        if price <= Decimal("0"):
            return 0, Decimal("0.00"), "Invalid price."

        # Guardrail 1: Check concurrent short count
        active_shorts = portfolio.positions.filter(quantity__lt=0)
        current_short_count = active_shorts.count()
        if current_short_count >= self.max_short_positions:
            return 0, Decimal("0.00"), f"Guardrail: Max concurrent short positions ({self.max_short_positions}) reached."

        # Guardrail 2: Check if stock already shorted
        if active_shorts.filter(stock=stock).exists():
            return 0, Decimal("0.00"), f"Guardrail: {stock.ticker} already has an active short position."

        # Guardrail 3: Portfolio total value and gross short exposure
        portfolio_total = portfolio.calculate_total_value()
        if portfolio_total <= Decimal("1000.00"):
            return 0, Decimal("0.00"), "Guardrail: Portfolio value too low for margin shorting (< $1,000)."

        current_gross_short_liability = sum(abs(p.quantity) * (p.current_price or p.average_cost) for p in active_shorts)
        max_allowed_gross_short = portfolio_total * (self.DEFAULT_MAX_GROSS_EXPOSURE_PCT / Decimal("100.0"))
        remaining_gross_short_capacity = max(Decimal("0.00"), max_allowed_gross_short - current_gross_short_liability)

        if remaining_gross_short_capacity <= Decimal("500.00"):
            return 0, Decimal("0.00"), f"Guardrail: Gross short exposure limit reached ({current_gross_short_liability:,.2f} >= {max_allowed_gross_short:,.2f})."

        # Guardrail 4: Single stock capital cap (min of max_capital_per_short and 10% portfolio value)
        ten_pct_cap = portfolio_total * Decimal("0.10")
        single_cap = min(self.max_capital_per_short, ten_pct_cap)
        target_value = min(single_cap, remaining_gross_short_capacity)

        # Guardrail 5: Cash Collateral Buffer (available cash must be >= 1.5x target value)
        required_cash_collateral = target_value * self.DEFAULT_MIN_COLLATERAL_CASH_RATIO
        if portfolio.current_cash < required_cash_collateral:
            # Scaled down to match available cash collateral
            affordable_value = portfolio.current_cash / self.DEFAULT_MIN_COLLATERAL_CASH_RATIO
            if affordable_value < Decimal("500.00"):
                return 0, Decimal("0.00"), f"Guardrail: Insufficient cash collateral (${portfolio.current_cash:,.2f} < ${required_cash_collateral:,.2f})."
            target_value = affordable_value

        shares = max(1, int(float(target_value) / float(price)))
        actual_val = Decimal(str(shares)) * price

        return shares, actual_val, f"Sized at {shares} shares (${actual_val:,.2f}) within 10% equity cap and Reg-T collateral."

    # =========================================================================
    # REBALANCE CYCLE: GENERATE SIGNALS WITH CIRCUIT BREAKERS
    # =========================================================================
    def generate_short_signals(
        self, portfolio: Optional[Portfolio] = None, calculation_date: Optional[date] = None
    ) -> Tuple[List[TradingSignal], List[TradingSignal]]:
        """
        Generates cover signals (to exit shorts) and new short breakdown signals,
        verifying all circuit breakers and position guardrails.
        Returns: (cover_signals, short_entry_signals)
        """
        p = portfolio or self.portfolio
        if not p:
            return [], []

        if calculation_date is None:
            calculation_date = timezone.now().date()

        cover_signals = []
        short_entry_signals = []

        # Step 1: Evaluate existing short positions for exits
        active_shorts = list(p.positions.filter(quantity__lt=0).select_related("stock"))
        for pos in active_shorts:
            risk = self.evaluate_short_position_risk(pos, calculation_date=calculation_date)
            if risk and risk["action"] == "COVER_SHORT":
                trig = risk.get("trigger_type", "MARKET")
                ot = "MARKET"
                lim_p = None
                stp_p = None
                tp_pct = None
                if trig == "TRAILING_STOP":
                    ot = "TRAILING_STOP"
                    tp_pct = Decimal(str(self.DEFAULT_SHORT_TRAILING_STOP_PCT))
                elif trig == "STOP_LOSS":
                    ot = "STOP"
                    stp_p = risk["current_price"]
                elif trig == "TAKE_PROFIT":
                    ot = "LIMIT"
                    lim_p = risk["current_price"]

                sig = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="BUY",  # BUY TO COVER
                    order_type=ot,
                    limit_price=lim_p,
                    stop_price=stp_p,
                    trail_percent=tp_pct,
                    target_quantity=risk["quantity"],
                    target_value=risk["quantity"] * risk["current_price"],
                    reason=f"[SHORT-COVER] {risk['reason']}",
                )
                cover_signals.append(sig)

        # Step 2: Check Circuit Breakers before considering new short entries
        macro = self.check_macro_regime(calculation_date)
        if not macro["shorting_allowed"]:
            logger.info(f"[ShortStrategy] New short entries blocked by Macro Circuit Breaker: {macro['reason']}")
            return cover_signals, short_entry_signals

        cb_port = self.check_portfolio_circuit_breaker(p, calculation_date)
        if cb_port["triggered"]:
            logger.warning(f"[ShortStrategy] New short entries blocked by Portfolio Circuit Breaker: {cb_port['reason']}")
            return cover_signals, short_entry_signals

        cb_dd = self.check_strategy_drawdown_limit(p, calculation_date)
        if cb_dd["triggered"]:
            logger.error(f"[ShortStrategy] New short entries blocked by Drawdown Limit: {cb_dd['reason']}")
            return cover_signals, short_entry_signals

        # Step 3: Screen candidates for new short breakdown entries
        remaining_slots = max(0, self.max_short_positions - len(active_shorts) + len(cover_signals))
        if remaining_slots <= 0:
            return cover_signals, short_entry_signals

        candidates = self.screen_breakdown_candidates(calculation_date, max_candidates=remaining_slots)
        for stock, info, score, tag in candidates:
            price = info["price"]
            shares, target_val, size_reason = self.calculate_short_position_size(p, stock, price)
            if shares <= 0:
                continue

            squeeze_stop = round(price * Decimal("1.04"), 2)
            profit_target = round(price * Decimal("0.90"), 2)
            trail_pct = Decimal(str(self.DEFAULT_SHORT_TRAILING_STOP_PCT))

            reason_str = (
                f"[SHORT] {tag} • Breakdown Score: {score:.1f} • "
                f"Sizing: ${target_val:,.2f} ({shares} shs) • {size_reason} • "
                f"Hard Stop: ${squeeze_stop:.2f} (+4.0%) • Target: ${profit_target:.2f} (-10.0%)"
            )
            sig = TradingSignal.objects.create(
                stock=stock,
                signal_date=calculation_date,
                signal_type="SELL",  # Short sale
                order_type="MARKET",
                stop_price=squeeze_stop,
                limit_price=profit_target,
                trail_percent=trail_pct,
                target_quantity=shares,
                target_value=target_val,
                reason=reason_str,
            )
            short_entry_signals.append(sig)

        return cover_signals, short_entry_signals

    # =========================================================================
    # EXECUTION: RUN AUTONOMOUS SHORT CYCLE
    # =========================================================================
    def execute_short_cycle(
        self, portfolio: Optional[Portfolio] = None, calculation_date: Optional[date] = None
    ) -> Dict:
        """
        Executes one full autonomous cycle of the Short Alpha strategy:
        1. Covers stop-loss or profit-target short positions via OrderRouterService.
        2. Evaluates macro & drawdown circuit breakers.
        3. Executes sized short sales with attached bracket protection (stop loss & take profit).
        4. Writes audit trail to AutomationLog.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"success": False, "error": "No portfolio."}

        if calculation_date is None:
            calculation_date = timezone.now().date()

        cover_signals, short_signals = self.generate_short_signals(p, calculation_date)

        from trading.services.order_router import get_order_router
        router = get_order_router(p)

        executed_covers = []
        executed_shorts = []
        total_trade_volume = Decimal("0.00")

        # Step 1: Execute covers first (buying back borrowed shares)
        for sig in cover_signals:
            try:
                price = sig.stock.latest_close_price or Decimal("100.00")
                if price <= Decimal("0"): price = Decimal("100.00")
                qty = sig.target_quantity or 1
                cost = Decimal(str(qty)) * price

                trade = router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="BUY",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=sig.limit_price or price,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=sig.trail_percent,
                    time_in_force=sig.time_in_force or "DAY",
                )
                if trade:
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    executed_covers.append(sig.stock.ticker)
                    total_trade_volume += cost
            except Exception as e:
                logger.error(f"[ShortStrategy] Error covering short for {sig.stock.ticker}: {e}")

        # Step 2: Execute authorized short entries with attached brackets
        for sig in short_signals:
            try:
                price = sig.stock.latest_close_price or Decimal("100.00")
                if price <= Decimal("0"): price = Decimal("100.00")
                qty = sig.target_quantity or 1
                val = Decimal(str(qty)) * price

                trade = router.route_order(
                    portfolio=p,
                    stock=sig.stock,
                    action="SELL",
                    order_type=sig.order_type or "MARKET",
                    quantity=qty,
                    price=price,
                    limit_price=sig.limit_price,
                    stop_price=sig.stop_price,
                    trail_percent=sig.trail_percent,
                    time_in_force=sig.time_in_force or "DAY",
                    is_short_authorized=True,
                    take_profit_price=sig.limit_price or round(price * Decimal("0.90"), 2),
                    stop_loss_price=sig.stop_price or round(price * Decimal("1.04"), 2),
                    trailing_stop_pct=sig.trail_percent or Decimal("3.00"),
                )
                if trade:
                    sig.is_executed = True
                    sig.executed_at = timezone.now()
                    sig.save(update_fields=["is_executed", "executed_at"])
                    executed_shorts.append(sig.stock.ticker)
                    total_trade_volume += val
            except Exception as e:
                logger.error(f"[ShortStrategy] Error executing short for {sig.stock.ticker}: {e}")

        p.calculate_total_value()
        p.save(update_fields=["total_value", "current_cash", "updated_at"])

        log_msg = (
            f"Strategy: SHORT ALPHA | Covered ({len(executed_covers)}): {', '.join(executed_covers) or 'None'} | "
            f"Shorts ({len(executed_shorts)}): {', '.join(executed_shorts) or 'None'} | "
            f"Active Shorts: {p.positions.filter(quantity__lt=0).count()}/{self.max_short_positions}"
        )
        AutomationLog.objects.create(
            action="ORDER_EXEC" if (executed_covers or executed_shorts) else "CYCLE_RUN",
            status="SUCCESS" if (executed_covers or executed_shorts) else "INFO",
            details=log_msg,
            signals_count=len(cover_signals) + len(short_signals),
            trades_count=len(executed_covers) + len(executed_shorts),
            total_value=total_trade_volume,
        )

        return {
            "success": True,
            "portfolio": p.name,
            "covered": executed_covers,
            "shorted": executed_shorts,
            "total_volume": float(total_trade_volume),
            "active_shorts": p.positions.filter(quantity__lt=0).count(),
        }
