import math
import random
from datetime import datetime, timedelta, date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
import pandas as pd
import numpy as np
import logging

from trading.models import Stock, PriceData, SystemSettings, SimulationRun

logger = logging.getLogger(__name__)


class HistoricalSimulator:
    """
    Zero-Lookahead Local Historical Market Simulator.
    MEGA STRATEGY: One unified strategy combining trend-following, dip-buying,
    breakout detection, and momentum acceleration. Designed for maximum capital growth.
    """

    def __init__(
        self,
        initial_capital: float = 100000.0,
        max_capital_per_stock: float = 5000.0,
        stop_loss_pct: float = 4.5,
        profit_target_pct: float = 12.0,
        trailing_stop_pct: float = 3.5,
        max_positions: int = 5,
        strategy_type: str = "mega",
        slippage_mode: bool = False,
    ):
        self.initial_capital = float(initial_capital)
        self.max_capital_per_stock = float(max_capital_per_stock)
        self.stop_loss_pct = float(stop_loss_pct) / 100.0
        self.profit_target_pct = float(profit_target_pct) / 100.0
        self.trailing_stop_pct = float(trailing_stop_pct) / 100.0
        self.max_positions = int(max_positions)
        self.strategy_type = strategy_type
        self.slippage_mode = slippage_mode
        self.margin_multiplier = 3.0  # 3x Leverage for explosive growth

    @classmethod
    def get_simulation_date_bounds(cls) -> Dict[str, date]:
        """Find the valid historical date range available in local PriceData."""
        dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
        if not dates:
            today = date.today()
            return {"min_date": today - timedelta(days=365), "max_date": today, "total_trading_days": 0}
        
        if len(dates) <= 20:
            return {
                "min_date": dates[0],
                "max_date": dates[-1],
                "total_trading_days": len(dates),
            }

        min_start_idx = min(50, len(dates) - 1)
        max_start_idx = max(min_start_idx, len(dates) - 20)
        return {
            "min_date": dates[min_start_idx],
            "max_date": dates[max_start_idx],
            "total_trading_days": len(dates),
        }

    @classmethod
    def pick_random_start_date(cls, test_duration_days: int = 60) -> date:
        all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
        if len(all_dates) < 100:
            return all_dates[len(all_dates) // 2] if all_dates else date.today()

        min_idx = min(60, len(all_dates) // 4)
        max_idx = min(len(all_dates) - 1, max(min_idx + 10, len(all_dates) - test_duration_days - 1))
        if min_idx >= max_idx:
            return all_dates[len(all_dates) // 2]

        random_idx = random.randint(min_idx, max_idx)
        return all_dates[random_idx]

    def run_simulation(
        self,
        start_date: date,
        duration_days: int = 60,
        rebalance_interval_days: int = 5,
    ) -> Dict:
        """
        MEGA STRATEGY simulation engine.
        
        Core Philosophy:
        1. CONCENTRATE capital on the absolute best momentum stocks (few big bets, not many small ones)
        2. LET WINNERS RUN - no fixed profit target, use adaptive trailing stops instead
        3. CUT LOSERS FAST - tight initial stop loss
        4. NEVER BUY in a bear market - cash is a position too
        5. BUY BREAKOUTS with volume confirmation
        6. SCALE INTO WINNERS - add to positions that are working
        """
        # Validate
        first_avail = PriceData.objects.order_by("date").first()
        last_avail = PriceData.objects.order_by("-date").first()
        if first_avail and start_date < first_avail.date:
            raise ValueError(
                f"Start date ({start_date}) before earliest data ({first_avail.date}). "
                f"Choose between {first_avail.date + timedelta(days=60)} and {last_avail.date if last_avail else 'today'}."
            )

        # 1. Fetch trading dates
        all_dates = list(
            PriceData.objects.filter(date__gte=start_date)
            .values_list("date", flat=True)
            .distinct()
            .order_by("date")[:duration_days]
        )

        if not all_dates:
            raise ValueError(f"No price data found starting at {start_date}.")

        sim_end_date = all_dates[-1]

        # 2. Preload ALL price data into memory
        stocks = list(Stock.objects.filter(is_active=True).exclude(ticker="SPY"))
        spy_stock = Stock.objects.filter(ticker="SPY").first()
        stock_ids = [s.id for s in stocks]
        if spy_stock:
            stock_ids.append(spy_stock.id)
        stock_map = {s.id: s for s in stocks}

        warmup_start = start_date - timedelta(days=400)
        price_rows = PriceData.objects.filter(
            stock_id__in=stock_ids,
            date__gte=warmup_start,
            date__lte=sim_end_date,
        ).values("stock_id", "date", "open_price", "high", "low", "close", "volume")

        stock_prices = {}
        for row in price_rows:
            sid = row["stock_id"]
            d = row["date"]
            if sid not in stock_prices:
                stock_prices[sid] = {}
            c_val = float(row["close"] or 0.0)
            stock_prices[sid][d] = {
                "close": c_val,
                "open": float(row["open_price"] or c_val),
                "high": float(row["high"] or c_val),
                "low": float(row["low"] or c_val),
                "volume": int(row["volume"] or 0),
            }

        # SPY benchmark
        spy_prices = stock_prices.get(spy_stock.id, {}) if spy_stock else {}
        spy_start_price = None
        for d in all_dates:
            if d in spy_prices:
                spy_start_price = spy_prices[d]["close"]
                break

        # State
        cash = self.initial_capital
        positions = {}  # stock_id -> {shares, avg_price, peak_price, last_price, entry_date, ticker, add_count}
        trade_log = []
        equity_curve = []
        peak_equity = self.initial_capital
        max_drawdown = 0.0
        days_since_rebalance = rebalance_interval_days  # Force initial rebalance

        for current_date in all_dates:
            # ============================================================
            # MACRO REGIME DETECTION (SPY trend)
            # ============================================================
            market_is_bullish = True
            market_is_strong_bull = False
            market_regime = "STRONG_BULL"
            spy_r3m = 0.0
            if spy_prices:
                spy_history_items = [(d, bar["close"]) for d, bar in spy_prices.items() if d <= current_date]
                spy_history_items.sort(key=lambda x: x[0])
                spy_closes = [h[1] for h in spy_history_items]
                if len(spy_closes) >= 50:
                    spy_sma50 = sum(spy_closes[-50:]) / 50.0
                    spy_sma20 = sum(spy_closes[-20:]) / 20.0 if len(spy_closes) >= 20 else spy_sma50
                    spy_now = spy_closes[-1]
                    market_is_bullish = spy_now >= spy_sma50
                    market_is_strong_bull = spy_now >= spy_sma20 and spy_now >= spy_sma50
                    
                    if market_is_strong_bull:
                        market_regime = "STRONG_BULL"
                    elif market_is_bullish:
                        market_regime = "CHOPPY_BULL"
                    else:
                        market_regime = "BEAR"
                    
                    # Bear market: SPY below 50-SMA AND falling
                    if len(spy_closes) >= 21:
                        c_prev21 = spy_closes[-21]
                        spy_r1m = (spy_now - c_prev21) / c_prev21 if c_prev21 > 0 else 0.0
                        if spy_now < spy_sma50 and spy_r1m < -0.03:
                            market_is_bullish = False
                            market_regime = "BEAR"
                    if len(spy_closes) >= 63:
                        c_prev63 = spy_closes[-63]
                        spy_r3m = (spy_now - c_prev63) / c_prev63 if c_prev63 > 0 else 0.0

            # ============================================================
            # STEP A: MANAGE EXISTING POSITIONS (Exits)
            # ============================================================
            positions_value = 0.0
            stocks_to_exit = []

            for sid, pos in list(positions.items()):
                day_bar = stock_prices.get(sid, {}).get(current_date)
                if not day_bar:
                    positions_value += pos["shares"] * pos["last_price"]
                    continue

                curr_close = day_bar["close"]
                pos["last_price"] = curr_close
                if curr_close > pos["peak_price"]:
                    pos["peak_price"] = curr_close

                pnl_pct = (curr_close - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                peak_pnl_pct = (pos["peak_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                drawdown_from_peak = (pos["peak_price"] - curr_close) / pos["peak_price"] if pos["peak_price"] > 0 else 0.0
                
                # Days held
                days_held = (current_date - pos["entry_date"]).days

                # Calculate ATR (Average True Range) for Smart Exits
                stk_history = [(d, bar["close"], bar.get("high", bar["close"]), bar.get("low", bar["close"])) 
                               for d, bar in stock_prices.get(sid, {}).items() if d <= current_date]
                stk_history.sort(key=lambda x: x[0])
                
                atr_14 = curr_close * 0.05 # Default if not enough data
                n_hist = len(stk_history)
                if n_hist >= 15:
                    trs = []
                    for i in range(-14, 0):
                        h, l, pc = stk_history[i][2], stk_history[i][3], stk_history[i-1][1]
                        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
                    atr_14 = sum(trs) / 14.0
                    
                atr_pct = (atr_14 / curr_close) if curr_close > 0 else 0.05

                # ==== SMART VOLATILITY EXITS (Mega V4 Asymmetric Chandelier Ratchet Stop) ====
                # As peak profit grows into multi-bagger territory, ratchet and tighten trailing stop
                if peak_pnl_pct >= 3.0:
                    # 300%+ gain: tight profit lock (max 20% trail, min 6%)
                    dynamic_trail_pct = min(0.20, max(0.06, atr_pct * 1.8))
                elif peak_pnl_pct >= 1.0:
                    # 100%-300% gain: lock in runner gains (max 25% trail, min 6%)
                    dynamic_trail_pct = min(0.25, max(0.06, atr_pct * 2.2))
                elif peak_pnl_pct >= 0.30:
                    # 30%-100% gain: swing breathing room (max 30% trail, min 5%)
                    dynamic_trail_pct = min(0.30, max(0.05, atr_pct * 2.8))
                else:
                    # Young position: allow volatility buffer (max 32% trail, min 4%)
                    dynamic_trail_pct = min(0.32, max(0.04, atr_pct * 3.0))
                
                # Stock's own 1-month momentum
                stk_closes = [h[1] for h in stk_history]
                stk_r1m = (curr_close - stk_closes[-21]) / stk_closes[-21] if len(stk_closes) >= 21 and stk_closes[-21] > 0 else 0.0
                stk_sma20 = sum(stk_closes[-20:]) / 20.0 if len(stk_closes) >= 20 else curr_close
                
                exited = False

                # EXIT 1: Realistic Hard Stop Loss (intraday low / open gap check)
                stop_price = pos["avg_price"] * (1.0 - self.stop_loss_pct)
                day_low = day_bar.get("low", curr_close)
                day_open = day_bar.get("open", curr_close)
                if day_low <= stop_price:
                    # If gapped down below stop on open, fill at open; otherwise fill at stop price
                    actual_exit = min(day_open, stop_price) if day_open < stop_price else stop_price
                    actual_pnl = (actual_exit - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                    stocks_to_exit.append((sid, f"Hard Stop Loss ({actual_pnl:+.2%})", actual_exit))
                    exited = True
                
                # V5 Exit Enhancement: Break-Even Stop Lock (+0.5% profit buffer once position gains >= 8.0%)
                elif self.strategy_type == "v5" and peak_pnl_pct >= 0.08 and pnl_pct <= 0.005:
                    stocks_to_exit.append((sid, f"V5 Break-Even Stop Lock ({pnl_pct:+.2%})", curr_close))
                    exited = True

                # EXIT 2: ATR Chandelier Trailing Stop
                elif drawdown_from_peak >= dynamic_trail_pct:
                    stocks_to_exit.append((sid, f"ATR Trailing Stop ({pnl_pct:+.2%}, Trail={dynamic_trail_pct:.1%})", curr_close))
                    exited = True

                    
                # EXIT 3: Bear market panic - if market crashes and stock is underwater
                elif not market_is_bullish and pnl_pct < -0.01 and stk_r1m < -0.05:
                    stocks_to_exit.append((sid, f"Bear Market Exit", curr_close))
                    exited = True
                
                # EXIT 4: Momentum death - stock broke below 20-SMA while losing money
                elif pnl_pct < 0 and curr_close < stk_sma20 * 0.97 and stk_r1m < -0.03:
                    stocks_to_exit.append((sid, f"Momentum Death ({pnl_pct:+.2%})", curr_close))
                    exited = True

                positions_value += pos["shares"] * curr_close

            # Deduplicate exits preserving order to prevent pop KeyError collision bug
            stocks_to_exit = list(dict.fromkeys(stocks_to_exit))

            # STEP B: Execute Sells
            for sid, exit_reason, exit_price in stocks_to_exit:
                if sid not in positions:
                    continue
                if self.slippage_mode:
                    exit_price = round(exit_price * (1.0 - random.uniform(0.0001, 0.0005)), 2)

                pos = positions.pop(sid)
                proceeds = pos["shares"] * exit_price
                cash += proceeds
                gain = proceeds - (pos["shares"] * pos["avg_price"])
                gain_pct = (exit_price - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0

                trade_log.append({
                    "ticker": pos["ticker"],
                    "action": "SELL",
                    "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                    "exit_date": current_date.strftime("%Y-%m-%d"),
                    "shares": pos["shares"],
                    "buy_price": round(pos["avg_price"], 2),
                    "sell_price": round(exit_price, 2),
                    "total_value": round(proceeds, 2),
                    "pnl": round(gain, 2),
                    "pnl_pct": round(gain_pct * 100.0, 2),
                    "reason": exit_reason,
                    "is_win": gain > 0,
                })

            # ============================================================
            # STEP C: FIND NEW ENTRIES (The MEGA Scanner)
            # ============================================================
            days_since_rebalance += 1
            if days_since_rebalance >= rebalance_interval_days:
                days_since_rebalance = 0

                # Only buy in bullish markets
                if market_is_bullish and len(positions) < self.max_positions and cash >= 500.0:
                    candidate_scores = []
                    
                    for sid, s in stock_map.items():
                        if sid in positions:
                            continue

                        # Get full price history up to current_date
                        bars = stock_prices.get(sid, {})
                        history = [(d, bar) for d, bar in bars.items() if d <= current_date]
                        if len(history) < 30:
                            continue

                        history.sort(key=lambda x: x[0])
                        closes = [h[1]["close"] for h in history]
                        volumes = [h[1]["volume"] for h in history]
                        highs = [h[1]["high"] for h in history]
                        
                        c_now = closes[-1]
                        n = len(closes)
                        
                        # Price lookback points
                        c_5d = closes[-5] if n >= 5 else closes[0]
                        c_10d = closes[-10] if n >= 10 else closes[0]
                        c_1m = closes[-21] if n >= 21 else closes[0]
                        c_2m = closes[-42] if n >= 42 else closes[0]
                        c_3m = closes[-63] if n >= 63 else closes[0]
                        c_6m = closes[-126] if n >= 126 else closes[0]
                        c_12m = closes[-252] if n >= 252 else closes[0]

                        # Returns
                        r_5d = (c_now - c_5d) / c_5d if c_5d > 0 else 0.0
                        r_10d = (c_now - c_10d) / c_10d if c_10d > 0 else 0.0
                        r_1m = (c_now - c_1m) / c_1m if c_1m > 0 else 0.0
                        r_2m = (c_now - c_2m) / c_2m if c_2m > 0 else 0.0
                        r_3m = (c_now - c_3m) / c_3m if c_3m > 0 else 0.0
                        r_6m = (c_now - c_6m) / c_6m if c_6m > 0 else 0.0
                        r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0
                        
                        # Moving Averages
                        sma_10 = sum(closes[-10:]) / 10.0 if n >= 10 else c_now
                        sma_20 = sum(closes[-20:]) / 20.0 if n >= 20 else c_now
                        sma_50 = sum(closes[-50:]) / 50.0 if n >= 50 else sma_20
                        sma_50_prev = sum(closes[-70:-20]) / 50.0 if n >= 70 else sma_50

                        # RSI(14)
                        rsi = 50.0
                        if n >= 15:
                            diffs = [closes[i] - closes[i-1] for i in range(-14, 0)]
                            gains_list = [d for d in diffs if d > 0]
                            losses_list = [abs(d) for d in diffs if d < 0]
                            avg_g = sum(gains_list) / 14.0 if gains_list else 0.0001
                            avg_l = sum(losses_list) / 14.0 if losses_list else 0.0001
                            rs = avg_g / avg_l
                            rsi = 100.0 - (100.0 / (1.0 + rs))

                        # Volume analysis
                        vol_now = volumes[-1] if volumes else 0
                        vol_5d_avg = sum(volumes[-5:]) / 5.0 if len(volumes) >= 5 else vol_now
                        vol_20d_avg = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else vol_now
                        vol_ratio = vol_now / vol_20d_avg if vol_20d_avg > 0 else 1.0
                        vol_5d_ratio = vol_5d_avg / vol_20d_avg if vol_20d_avg > 0 else 1.0

                        # 20-day high breakout detection
                        high_20d = max(highs[-20:]) if len(highs) >= 20 else max(highs)
                        is_near_breakout = (c_now >= high_20d * 0.98) and (c_now >= sma_20)
                        is_breakout = (c_now >= high_20d * 0.985) and (c_now >= sma_20)
                        # ============================================================
                        # MEGA SCORING SYSTEM V3
                        # ============================================================
                        
                        # Calculate ATR for dynamic extension check
                        atr_val = c_now * 0.05
                        if n >= 15:
                            trs = [max(highs[i] - history[i][1]["low"], abs(highs[i] - closes[i-1]), abs(history[i][1]["low"] - closes[i-1])) for i in range(-14, 0)]
                            atr_val = sum(trs) / 14.0

                        # HARD FILTERS (must pass ALL)
                        if math.isnan(c_now) or math.isnan(sma_50) or math.isnan(rsi) or c_now < 1.0:
                            continue  # Sub-$1 Penny stock or NaN price filter
                        if c_now < sma_50:
                            continue  # Below 50-day = downtrend, skip
                        if c_now < sma_20 and r_1m < -0.02:
                            continue  # Rolling over breakdown
                        
                        # Dynamic RSI Extension: allow high RSI on legitimate breakouts unless extended >3.0 ATR from 20-SMA
                        extension_atr = (c_now - sma_20) / atr_val if atr_val > 0 else 0.0
                        if rsi > 86.0 and extension_atr > 3.0:
                            continue  # Parabolic blow-off top
                        elif rsi > 89.0:
                            continue  # Severe exhaustion top
                        if r_1m < -0.15:
                            continue  # Crashing stock, falling knife
                        if sma_50 < sma_50_prev * 0.97 and r_6m < -0.05:
                            continue  # Declining 50-SMA and negative 6M
                        
                        # SCORING COMPONENTS (each 0-100 scale, then weighted)
                        
                        # 1. MOMENTUM SCORE (35% weight) - Uncapped Multi-Horizon with 6M
                        m_6m = min(40.0, max(-10.0, r_6m * 50.0))
                        m_12_1m = min(30.0, max(-10.0, r_12_1m * 30.0))
                        m_3m = min(20.0, max(-10.0, r_3m * 40.0))
                        m_1m = min(10.0, max(-10.0, r_1m * 30.0))
                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)
                        
                        # 2. RELATIVE STRENGTH VS SPY (15% weight)
                        rs_3m = r_3m - spy_r3m
                        if rs_3m > 0.40: rs_score = 100.0
                        elif rs_3m > 0.20: rs_score = 75.0
                        elif rs_3m > 0.05: rs_score = 50.0
                        elif rs_3m > 0.0: rs_score = 30.0
                        else: rs_score = 0.0

                        # 3. TREND ALIGNMENT SCORE (20% weight)
                        trend_score = 0.0
                        if c_now > sma_20: trend_score += 35
                        if sma_20 > sma_50: trend_score += 35
                        if sma_50 >= sma_50_prev: trend_score += 15
                        if r_5d > 0: trend_score += 15
                        
                        # 4. VOLUME CONFIRMATION SCORE (15% weight) - Directional Accumulation
                        vol_score = 0.0
                        is_up_day = c_now >= closes[-2] if n >= 2 else True
                        if vol_ratio > 1.5 and is_up_day: vol_score += 55
                        elif vol_ratio > 1.2 and is_up_day: vol_score += 35
                        elif vol_ratio > 1.0 and is_up_day: vol_score += 20
                        if n >= 20:
                            v_up = sum(volumes[k] for k in range(-19, 0) if closes[k] > closes[k-1])
                            v_dn = sum(volumes[k] for k in range(-19, 0) if closes[k] < closes[k-1])
                            if v_up > v_dn * 1.2: vol_score += 45
                            elif v_up > v_dn: vol_score += 25
                        vol_score = min(100.0, vol_score)
                        
                        # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback with Volume Confirmation
                        if is_breakout:
                            s_breakout = 95.0 if vol_ratio > 1.2 else (75.0 if vol_ratio >= 1.0 else 35.0)
                        elif is_near_breakout:
                            s_breakout = 60.0 if vol_ratio >= 1.0 else 25.0
                        else:
                            s_breakout = 0.0

                        pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.04 <= pct_from_sma20 <= 0.03 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 65: s_pullback += 20.0
                        
                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)
                        
                        # FINAL COMPOSITE SCORE (weighted blend)
                        final_score = (
                            0.35 * mom_score +
                            0.15 * rs_score +
                            0.20 * trend_score +
                            0.15 * vol_score +
                            0.15 * timing_score
                        )
                        
                        # Strong bull market bonus
                        if market_is_strong_bull:
                            final_score *= 1.15
                        
                        if math.isnan(final_score) or math.isinf(final_score) or final_score < 25.0:
                            continue
                        
                        strat_title = "Strategy V5" if self.strategy_type == "v5" else "MEGA Strategy"
                        candidate_scores.append((sid, s.ticker, final_score, c_now, strat_title))

                    # Sort by score
                    if self.slippage_mode:
                        candidate_scores.sort(key=lambda x: x[2] + random.uniform(-2, 2), reverse=True)
                    else:
                        candidate_scores.sort(key=lambda x: x[2], reverse=True)

                    # Calculate Dynamic Margin Buying Power (Controlled 1.25x in Strong Bull for V5)
                    if self.strategy_type == "v5":
                        if market_regime == "STRONG_BULL":
                            dynamic_margin = 1.25
                        elif market_regime == "BULL":
                            dynamic_margin = 1.0
                        elif market_regime == "SIDEWAYS_CHOP":
                            dynamic_margin = 0.50
                        elif market_regime == "HIGH_VOLATILITY":
                            dynamic_margin = 0.35
                        else:
                            dynamic_margin = 0.0
                    else:
                        dynamic_margin = 1.3 if market_regime == "STRONG_BULL" else 1.0

                    open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
                    total_equity = cash + open_pos_val
                    buying_power = (total_equity * dynamic_margin) - open_pos_val

                    # Buy top candidates with dynamic slot-based sizing
                    if market_regime == "BEAR":
                        # Capital preservation in confirmed bear regime: preserve cash, skip new entries
                        candidate_scores = []

                    open_slots = max(1, self.max_positions - len(positions))
                    current_max_cap = total_equity / float(self.max_positions)
                    for sid, ticker, score, buy_price, strat_label in candidate_scores[:open_slots]:
                        if buying_power < 500.0:
                            break
                        
                        slots_remaining = max(1, self.max_positions - len(positions))
                        alloc = min(buying_power / slots_remaining, current_max_cap)
                        
                        if alloc < 500.0:
                            break

                        if self.slippage_mode:
                            buy_price = round(buy_price * (1.0 + random.uniform(0.0001, 0.0005)), 2)

                        if buy_price <= 0:
                            continue

                        shares = int(math.floor(alloc / buy_price))
                        if shares <= 0:
                            continue

                        cost = shares * buy_price
                        cash -= cost  # Cash can go negative (margin debt)
                        buying_power -= cost
                        positions[sid] = {
                            "shares": shares,
                            "avg_price": buy_price,
                            "peak_price": buy_price,
                            "last_price": buy_price,
                            "entry_date": current_date,
                            "ticker": ticker,
                            "add_count": 0,
                        }

                # ============================================================
                # STEP D: SCALE INTO WINNERS (5-day rebalance loop)
                # ============================================================
                dynamic_margin = 1.3 if market_regime == "STRONG_BULL" else 1.0
                open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
                total_equity = cash + open_pos_val
                buying_power = (total_equity * dynamic_margin) - open_pos_val
                
                if market_is_strong_bull and buying_power >= 2000.0:
                    current_max_cap = total_equity / float(self.max_positions)
                    for sid, pos in list(positions.items()):
                        if pos["add_count"] >= 2:
                            continue  # Max 2 add-ons per position
                        pnl_pct = (pos["last_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                        
                        # Only add to positions that are up 8%+ and still in uptrend
                        if pnl_pct >= 0.08 and pos["last_price"] > 0:
                            stk_bars = stock_prices.get(sid, {})
                            stk_hist = [(d, bar["close"]) for d, bar in stk_bars.items() if d <= current_date]
                            if len(stk_hist) >= 20:
                                stk_hist.sort(key=lambda x: x[0])
                                stk_cls = [h[1] for h in stk_hist]
                                stk_sma20 = sum(stk_cls[-20:]) / 20.0
                                
                                # Still above 20-SMA = still in uptrend, add more
                                if pos["last_price"] > stk_sma20:
                                    add_amount = min(current_max_cap * 0.5, buying_power * 0.20)
                                    if add_amount >= 500.0:
                                        add_shares = int(math.floor(add_amount / pos["last_price"]))
                                        if add_shares > 0:
                                            add_cost = add_shares * pos["last_price"]
                                            total_shares = pos["shares"] + add_shares
                                            if total_shares > 0:
                                                total_cost = (pos["shares"] * pos["avg_price"]) + add_cost
                                                pos["avg_price"] = total_cost / total_shares
                                                pos["shares"] = total_shares
                                                pos["add_count"] += 1
                                                cash -= add_cost
                                                buying_power -= add_cost

            # End of day equity calculation
            open_pos_val = sum(
                pos["shares"] * pos["last_price"] for pos in positions.values()
            )
            total_equity = cash + open_pos_val
            peak_equity = max(peak_equity, total_equity)
            dd = (peak_equity - total_equity) / peak_equity if peak_equity > 0 else 0.0
            max_drawdown = max(max_drawdown, dd)

            # SPY benchmark
            spy_curr = spy_prices.get(current_date, {}).get("close")
            spy_pct = ((spy_curr - spy_start_price) / spy_start_price * 100.0) if (spy_start_price and spy_curr and spy_start_price > 0) else 0.0
            spy_equiv_val = self.initial_capital * (1.0 + (spy_pct / 100.0))

            equity_curve.append({
                "date": current_date.strftime("%Y-%m-%d"),
                "equity": round(total_equity, 2),
                "cash": round(cash, 2),
                "open_positions": len(positions),
                "benchmark": round(spy_equiv_val, 2),
                "benchmark_pct": round(spy_pct, 2),
                "return_pct": round(((total_equity - self.initial_capital) / self.initial_capital) * 100.0, 2) if self.initial_capital > 0 else 0.0,
            })

        # Final metrics
        final_equity = equity_curve[-1]["equity"] if equity_curve else self.initial_capital
        total_return_usd = final_equity - self.initial_capital
        total_return_pct = (total_return_usd / self.initial_capital * 100.0) if self.initial_capital > 0 else 0.0
        final_spy_pct = equity_curve[-1]["benchmark_pct"] if equity_curve else 0.0

        closed_trades = [t for t in trade_log if t["action"] == "SELL"]
        winning_trades = [t for t in closed_trades if t["is_win"]]
        losing_trades = [t for t in closed_trades if not t["is_win"]]
        win_rate = (len(winning_trades) / len(closed_trades) * 100.0) if closed_trades else 0.0

        gross_profit = sum(t["pnl"] for t in winning_trades)
        gross_loss = abs(sum(t["pnl"] for t in losing_trades))
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 1.0)

        avg_win_pct = (sum(t["pnl_pct"] for t in winning_trades) / len(winning_trades)) if winning_trades else 0.0
        avg_loss_pct = (sum(t["pnl_pct"] for t in losing_trades) / len(losing_trades)) if losing_trades else 0.0
        avg_win_usd = (gross_profit / len(winning_trades)) if winning_trades else 0.0
        avg_loss_usd = (gross_loss / len(losing_trades)) if losing_trades else 0.0

        p_win = win_rate / 100.0
        p_loss = 1.0 - p_win
        expectancy_usd = (p_win * avg_win_usd) - (p_loss * avg_loss_usd)

        daily_returns = []
        for i in range(1, len(equity_curve)):
            prev = equity_curve[i-1]["equity"]
            curr = equity_curve[i]["equity"]
            if prev > 0:
                daily_returns.append((curr - prev) / prev)

        sharpe_ratio = 0.0
        sortino_ratio = 0.0
        if len(daily_returns) > 5:
            arr = np.array(daily_returns)
            arr = arr[~np.isnan(arr) & ~np.isinf(arr)]
            if len(arr) > 5:
                mean_ret = float(np.mean(arr))
                std_ret = float(np.std(arr))
                if std_ret > 0 and not np.isnan(std_ret):
                    s = (mean_ret / std_ret) * np.sqrt(252)
                    if not (np.isnan(s) or np.isinf(s)):
                        sharpe_ratio = float(s)
                downside_returns = arr[arr < 0]
                if len(downside_returns) > 0:
                    downside_std = float(np.std(downside_returns))
                    if downside_std > 0 and not np.isnan(downside_std):
                        so = (mean_ret / downside_std) * np.sqrt(252)
                        if not (np.isnan(so) or np.isinf(so)):
                            sortino_ratio = float(so)

        # Sanitize metrics for JSON compliance
        def _sanitize(val: float, default: float = 0.0) -> float:
            return default if (math.isnan(val) or math.isinf(val)) else val

        final_equity = _sanitize(final_equity, self.initial_capital)
        total_return_usd = _sanitize(total_return_usd, 0.0)
        total_return_pct = _sanitize(total_return_pct, 0.0)
        final_spy_pct = _sanitize(final_spy_pct, 0.0)
        win_rate = _sanitize(win_rate, 0.0)
        profit_factor = _sanitize(profit_factor, 1.0)
        avg_win_pct = _sanitize(avg_win_pct, 0.0)
        avg_loss_pct = _sanitize(avg_loss_pct, 0.0)
        avg_win_usd = _sanitize(avg_win_usd, 0.0)
        avg_loss_usd = _sanitize(avg_loss_usd, 0.0)
        expectancy_usd = _sanitize(expectancy_usd, 0.0)
        sharpe_ratio = _sanitize(sharpe_ratio, 0.0)
        sortino_ratio = _sanitize(sortino_ratio, 0.0)
        max_drawdown = _sanitize(max_drawdown, 0.0)

        return {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": sim_end_date.strftime("%Y-%m-%d"),
            "duration_days": len(all_dates),
            "strategy": self.strategy_type,
            "initial_capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_return_usd": round(total_return_usd, 2),
            "total_return_pct": round(total_return_pct, 2),
            "benchmark_return_pct": round(final_spy_pct, 2),
            "alpha_pct": round(total_return_pct - final_spy_pct, 2),
            "win_rate_pct": round(win_rate, 1),
            "total_trades": len(closed_trades),
            "winning_trades": len(winning_trades),
            "losing_trades": len(losing_trades),
            "profit_factor": round(profit_factor, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "avg_win_usd": round(avg_win_usd, 2),
            "avg_loss_usd": round(avg_loss_usd, 2),
            "expectancy_usd": round(expectancy_usd, 2),
            "sharpe_ratio": round(sharpe_ratio, 2),
            "sortino_ratio": round(sortino_ratio, 2),
            "max_drawdown_pct": round(max_drawdown * 100.0, 2),
            "equity_curve": equity_curve,
            "trade_log": trade_log,
        }
