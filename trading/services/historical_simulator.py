from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, date
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple, Any
import pandas as pd
import numpy as np
import logging

from trading.models import Stock, PriceData, SystemSettings, SimulationRun
from trading.services.strategy_v5 import (
    evaluate_v5_candidate,
    allocate_tranches,
    tighten_defensive_stop,
)
from trading.services.strategy_v7 import (
    calculate_volatility_adjusted_momentum,
    evaluate_mean_reversion_filter,
    calculate_volume_profile,
    check_daily_drawdown_circuit_breaker,
    check_portfolio_exposure_caps,
    calculate_mansfield_rs,
    detect_ttm_squeeze,
    normalize_v7_sector,
    V7Regime,
    V7Archetype,
    DEFAULT_V7_CONFIG,
)

logger = logging.getLogger(__name__)


def close_campaign_and_log(pos: dict, exit_price: Decimal, cash: Decimal, campaign_log: list, reason: str) -> Decimal:
    """Liquidates remaining shares in `pos`, updates cash, and appends parent campaign record."""
    if pos["shares"] > 0:
        proceeds = (Decimal(str(pos["shares"])) * exit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        cash += proceeds
        pos["realized_proceeds"] += proceeds
        pos["shares"] = 0

    net_campaign_pnl = pos["realized_proceeds"] - pos["total_cost"]
    pnl_pct = (net_campaign_pnl / pos["total_cost"]) * Decimal("100.0") if pos["total_cost"] > Decimal("0") else Decimal("0.0")
    campaign_log.append({
        "campaign_id": pos["campaign_id"],
        "ticker": pos["ticker"],
        "action": "CAMPAIGN_CLOSED",
        "reason": reason,
        "entry_date": pos["entry_date"].strftime("%Y-%m-%d") if isinstance(pos["entry_date"], (date, datetime)) else str(pos["entry_date"]),
        "net_pnl": net_campaign_pnl,
        "is_win": net_campaign_pnl > Decimal("0.00"),
        "pnl_pct": pnl_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    })
    return cash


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
        stop_loss_pct: float = 5.0,
        profit_target_pct: float = 12.0,
        trailing_stop_pct: float = 3.5,
        max_positions: int = 5,
        strategy_type: str = "v5",
        slippage_mode: bool = False,
    ):
        self.initial_capital = float(initial_capital)
        self.max_capital_per_stock = float(max_capital_per_stock)
        self.stop_loss_pct = float(stop_loss_pct) / 100.0
        self.profit_target_pct = float(profit_target_pct) / 100.0
        self.trailing_stop_pct = float(trailing_stop_pct) / 100.0
        if strategy_type == "v6" and int(max_positions) == 5:
            self.max_positions = 25
        else:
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

        if self.strategy_type == "v5":
            return self._run_v5_simulation(
                start_date=start_date,
                sim_end_date=sim_end_date,
                all_dates=all_dates,
                stock_map=stock_map,
                stock_prices=stock_prices,
                spy_prices=spy_prices,
                spy_start_price=spy_start_price,
                rebalance_interval_days=rebalance_interval_days,
            )

        if self.strategy_type == "v6":
            return self._run_v6_simulation(
                start_date=start_date,
                sim_end_date=sim_end_date,
                all_dates=all_dates,
                stock_map=stock_map,
                stock_prices=stock_prices,
                spy_prices=spy_prices,
                spy_start_price=spy_start_price,
                rebalance_interval_days=rebalance_interval_days,
            )

        if self.strategy_type == "v7":
            return self._run_v7_simulation(
                start_date=start_date,
                sim_end_date=sim_end_date,
                all_dates=all_dates,
                stock_map=stock_map,
                stock_prices=stock_prices,
                spy_prices=spy_prices,
                spy_start_price=spy_start_price,
                rebalance_interval_days=rebalance_interval_days,
            )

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

    def _run_v5_simulation(
        self,
        start_date: date,
        sim_end_date: date,
        all_dates: List[date],
        stock_map: Dict[int, Stock],
        stock_prices: Dict[int, Dict[date, Dict[str, Any]]],
        spy_prices: Dict[date, Dict[str, Any]],
        spy_start_price: Optional[float],
        rebalance_interval_days: int = 5,
    ) -> Dict[str, Any]:
        """
        Hardened Zero-Lookahead Simulation Engine for Strategy V5:
        - Parent Campaign accounting (eliminates tranche win-rate inflation).
        - Continuous HWM protection and cash rebase preventing artificial deadlocks.
        - Pessimistic order evaluation (hardware stops evaluated first with 30 bps slippage).
        - Multi-horizon Sharpe + relative strength + trend + volume composite score (BREAKOUT, PULLBACK, TREND_LEADER).
        - Tri-tranche risk management (T1 +6.0%, Break-Even +12.0%, T2 +25.0%, T3 Moonbag 22% Chandelier trail).
        - Pyramiding into winners up 8%+ above 20-SMA in Strong Bull regimes.
        """
        cash = Decimal(str(self.initial_capital))
        active_hwm = cash
        rebased_hwm_anchor = cash
        in_cooldown = False
        cooldown_until = None
        recovery_mode = False
        positions = {}
        campaign_log = []
        trade_log = []
        equity_curve = []
        peak_equity = float(self.initial_capital)
        max_drawdown = 0.0
        campaign_counter = 0
        days_since_rebalance = rebalance_interval_days

        for bar_idx, current_date in enumerate(all_dates):
            is_final_bar = (bar_idx == len(all_dates) - 1)

            # 1. Promote Pending Ratchets from Previous Bar (Zero Same-Bar Lookahead)
            for sid, pos in positions.items():
                if "pending_stop_ratchet" in pos:
                    pos["current_stop"] = max(pos["current_stop"], pos.pop("pending_stop_ratchet"))

            # 2. Compute True Mark-to-Market Equity Using Morning Open (or Last Known Close if Halted/Missing)
            unrealized_value = Decimal("0.00")
            for sid, pos in positions.items():
                bar = stock_prices.get(sid, {}).get(current_date)
                if bar is not None and bar.get("open", 0) > 0:
                    pos["last_known_price"] = Decimal(str(bar["open"]))
                unrealized_value += Decimal(str(pos["shares"])) * pos.get("last_known_price", pos["avg_price"])

            mtm_equity = cash + unrealized_value

            if not in_cooldown and mtm_equity > active_hwm:
                active_hwm = mtm_equity

            if recovery_mode and mtm_equity >= (rebased_hwm_anchor * Decimal("1.02")):
                recovery_mode = False

            current_dd_pct = ((active_hwm - mtm_equity) / active_hwm) * Decimal("100.0") if active_hwm > Decimal("0") else Decimal("0.0")

            # SPY Macro Regime Detection at Morning Open (Prior Close up to current_date - 1)
            market_regime = "STRONG_BULL"
            if spy_prices:
                spy_history_morning = [(d, b["close"]) for d, b in spy_prices.items() if d < current_date]
                spy_history_morning.sort(key=lambda x: x[0])
                spy_closes_morning = [h[1] for h in spy_history_morning]
                if len(spy_closes_morning) >= 50:
                    spy_sma50 = sum(spy_closes_morning[-50:]) / 50.0
                    spy_sma20 = sum(spy_closes_morning[-20:]) / 20.0 if len(spy_closes_morning) >= 20 else spy_sma50
                    spy_now = spy_closes_morning[-1]
                    if spy_now >= spy_sma20 and spy_now >= spy_sma50:
                        market_regime = "STRONG_BULL"
                    elif spy_now >= spy_sma50:
                        market_regime = "BULL"
                    else:
                        market_regime = "BEAR"
                    if len(spy_closes_morning) >= 21:
                        c_prev21 = spy_closes_morning[-21]
                        spy_r1m = (spy_now - c_prev21) / c_prev21 if c_prev21 > 0 else 0.0
                        if spy_now < spy_sma50 and spy_r1m < -0.03:
                            market_regime = "BEAR"

            # 3. Evaluate Continuous HWM Circuit Breaker (Zero Lookahead)
            if not in_cooldown and current_dd_pct >= Decimal("15.00"):
                for sid, pos in list(positions.items()):
                    bar = stock_prices.get(sid, {}).get(current_date)
                    ref_price = Decimal(str(bar["open"])) if (bar and bar.get("open", 0) > 0) else pos.get("last_known_price", pos["avg_price"])
                    liq_price = (ref_price * Decimal("0.997")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cash = close_campaign_and_log(pos, liq_price, cash, campaign_log, "TIER3_HWM_CIRCUIT_BREAKER")
                    effective_sell_price = float((pos["realized_proceeds"] / Decimal(str(pos["original_shares"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if pos["original_shares"] > 0 else float(liq_price)
                    trade_log.append({
                        "ticker": pos["ticker"],
                        "action": "SELL",
                        "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                        "exit_date": current_date.strftime("%Y-%m-%d"),
                        "shares": pos["original_shares"],
                        "buy_price": float(pos["avg_price"]),
                        "sell_price": effective_sell_price,
                        "total_value": float(pos["realized_proceeds"]),
                        "pnl": float(campaign_log[-1]["net_pnl"]),
                        "pnl_pct": float(campaign_log[-1]["pnl_pct"]),
                        "reason": "TIER3_HWM_CIRCUIT_BREAKER",
                        "is_win": campaign_log[-1]["is_win"],
                    })
                    del positions[sid]
                in_cooldown = True
                recovery_mode = False
                cooldown_until = current_date + timedelta(days=7)

            if in_cooldown:
                if cooldown_until and current_date >= cooldown_until and market_regime in ["BULL", "STRONG_BULL"]:
                    in_cooldown = False
                    active_hwm = cash
                    rebased_hwm_anchor = cash
                    recovery_mode = True
                else:
                    # Still in cooldown: record daily equity curve and skip new positions/exits
                    peak_equity = max(peak_equity, float(cash))
                    dd = (peak_equity - float(cash)) / peak_equity if peak_equity > 0 else 0.0
                    max_drawdown = max(max_drawdown, dd)
                    spy_curr = spy_prices.get(current_date, {}).get("close")
                    spy_pct = ((spy_curr - spy_start_price) / spy_start_price * 100.0) if (spy_start_price and spy_curr and spy_start_price > 0) else 0.0
                    spy_equiv_val = self.initial_capital * (1.0 + (spy_pct / 100.0))
                    equity_curve.append({
                        "date": current_date.strftime("%Y-%m-%d"),
                        "equity": round(float(cash), 2),
                        "cash": round(float(cash), 2),
                        "open_positions": 0,
                        "benchmark": round(spy_equiv_val, 2),
                        "benchmark_pct": round(spy_pct, 2),
                        "return_pct": round(((float(cash) - self.initial_capital) / self.initial_capital) * 100.0, 2) if self.initial_capital > 0 else 0.0,
                    })
                    continue

            cb_sizing_mult = Decimal("1.00")
            tier2_tighten_active = False
            if len(positions) == 0 and current_dd_pct >= Decimal("3.50"):
                active_hwm = cash
                current_dd_pct = Decimal("0.0")
            elif current_dd_pct >= Decimal("4.50"):
                cb_sizing_mult = Decimal("0.35")
            elif current_dd_pct >= Decimal("3.00") or recovery_mode:
                cb_sizing_mult = Decimal("0.50")

            # 4. Evaluate Open Positions: Chronological & Pessimistic Order
            #    4A. Hardware Stops (Intraday Low <= current_stop, evaluated first with 30 bps slippage)
            #    4B. Intraday Profit Tranches (Resting limit orders at TP1/TP2 with 10 bps slippage)
            #    4C. Market Close Invalidations & Technical Exits on Remaining Shares (10 bps slippage)
            #    4D. End-of-Day Stop Ratchets (Queued for NEXT Day)
            #    4E. Final Simulation Bar Flush (10 bps slippage)
            for sid, pos in list(positions.items()):
                bar = stock_prices.get(sid, {}).get(current_date)
                if bar is None:
                    # Missing/halted bar guard: flush at last known price if final simulation day
                    if is_final_bar:
                        flush_price = (pos.get("last_known_price", pos["avg_price"]) * Decimal("0.999")).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        cash = close_campaign_and_log(
                            pos, flush_price, cash, campaign_log, "END_OF_SIMULATION_FLUSH"
                        )
                        effective_sell_price = float((pos["realized_proceeds"] / Decimal(str(pos["original_shares"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if pos["original_shares"] > 0 else float(flush_price)
                        trade_log.append({
                            "ticker": pos["ticker"],
                            "action": "SELL",
                            "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                            "exit_date": current_date.strftime("%Y-%m-%d"),
                            "shares": pos["original_shares"],
                            "buy_price": float(pos["avg_price"]),
                            "sell_price": effective_sell_price,
                            "total_value": float(pos["realized_proceeds"]),
                            "pnl": float(campaign_log[-1]["net_pnl"]),
                            "pnl_pct": float(campaign_log[-1]["pnl_pct"]),
                            "reason": "END_OF_SIMULATION_FLUSH",
                            "is_win": campaign_log[-1]["is_win"],
                        })
                        del positions[sid]
                    continue

                day_open = Decimal(str(bar["open"]))
                day_high = Decimal(str(bar["high"]))
                day_low = Decimal(str(bar["low"]))
                curr_close = Decimal(str(bar["close"]))

                # Calculate technical indicators from history up to current_date
                stk_bars = stock_prices.get(sid, {})
                stk_hist = [(d, b["close"], b["high"], b["low"]) for d, b in stk_bars.items() if d <= current_date]
                stk_hist.sort(key=lambda x: x[0])
                n_h = len(stk_hist)
                cls_list = [h[1] for h in stk_hist]
                if n_h >= 15:
                    trs = [max(stk_hist[i][2] - stk_hist[i][3], abs(stk_hist[i][2] - cls_list[i-1]), abs(stk_hist[i][3] - cls_list[i-1])) for i in range(-14, 0)]
                    atr_14 = Decimal(str(round(sum(trs) / 14.0, 4)))
                else:
                    atr_14 = (curr_close * Decimal("0.02")).quantize(Decimal("0.01"))

                ema_window = min(n_h, 42)
                ema_val = cls_list[-ema_window]
                mult_21 = 2.0 / (21.0 + 1.0)
                for c in (cls_list[-ema_window + 1 :] if ema_window > 1 else []):
                    ema_val = (c - ema_val) * mult_21 + ema_val
                ema_21 = Decimal(str(round(ema_val, 4)))

                pos["last_known_price"] = curr_close
                pos["days_held"] += 1
                pos["highest_high"] = max(pos["highest_high"], day_high)

                # Step 4A: Pessimistic Hardware Stop Check (Evaluated FIRST with 30 bps slippage)
                if day_low <= pos["current_stop"]:
                    actual_exit = (min(day_open, pos["current_stop"]) * Decimal("0.997")).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                    cash = close_campaign_and_log(pos, actual_exit, cash, campaign_log, "HARDWARE_STOP_LOSS")
                    effective_sell_price = float((pos["realized_proceeds"] / Decimal(str(pos["original_shares"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if pos["original_shares"] > 0 else float(actual_exit)
                    trade_log.append({
                        "ticker": pos["ticker"],
                        "action": "SELL",
                        "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                        "exit_date": current_date.strftime("%Y-%m-%d"),
                        "shares": pos["original_shares"],
                        "buy_price": float(pos["avg_price"]),
                        "sell_price": effective_sell_price,
                        "total_value": float(pos["realized_proceeds"]),
                        "pnl": float(campaign_log[-1]["net_pnl"]),
                        "pnl_pct": float(campaign_log[-1]["pnl_pct"]),
                        "reason": "HARDWARE_STOP_LOSS",
                        "is_win": campaign_log[-1]["is_win"],
                    })
                    del positions[sid]
                    continue

                # Step 4B: Intraday Profit Tranches (Resting limit orders evaluated at intraday high, 10 bps slippage)
                if not pos["t1_filled"] and day_high >= pos["tp1_price"]:
                    if pos["q1"] > 0 and pos["shares"] > 0:
                        fill_p = (max(day_open, pos["tp1_price"]) * Decimal("0.999")).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        sell_qty = min(pos["q1"], pos["shares"])
                        proceeds = (Decimal(str(sell_qty)) * fill_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        cash += proceeds
                        pos["shares"] -= sell_qty
                        pos["realized_proceeds"] += proceeds
                    pos["t1_filled"] = True
                    # Ratchet hardware stop to avg_price * 0.985 (risk cut to 1.5% below entry, providing a cushion for healthy breakout retests without premature stop-out)
                    t1_ratchet = (pos["avg_price"] * Decimal("0.985")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    pos["pending_stop_ratchet"] = max(
                        pos.get("pending_stop_ratchet", pos["current_stop"]), t1_ratchet
                    )

                # Cost Basis Break-Even Stop Lock
                gain_pct = (day_high - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else Decimal("0.0")
                if self.strategy_type == "v6":
                    if gain_pct >= Decimal("0.100"):
                        be_stop = (pos["avg_price"] * Decimal("1.005")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        pos["pending_stop_ratchet"] = max(
                            pos.get("pending_stop_ratchet", pos["current_stop"]), be_stop
                        )
                else:
                    if gain_pct >= Decimal("0.120"):
                        be_stop = (pos["avg_price"] * Decimal("1.0025")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        pos["pending_stop_ratchet"] = max(
                            pos.get("pending_stop_ratchet", pos["current_stop"]), be_stop
                        )

                # Tranche 2 Intraday Scale-Out (For V5: +25.0% Target Limit Order; For V6: Tranche 2 is the compounding moonbag runner, no limit exit)
                if self.strategy_type != "v6" and pos["t1_filled"] and not pos["t2_filled"] and day_high >= pos["tp2_price"]:
                    if pos["q2"] > 0 and pos["shares"] > pos["q3"]:
                        fill_p = (max(day_open, pos["tp2_price"]) * Decimal("0.999")).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        sell_qty = min(pos["q2"], pos["shares"] - pos["q3"]) if (pos["shares"] - pos["q3"]) > 0 else min(pos["q2"], pos["shares"])
                        proceeds = (Decimal(str(sell_qty)) * fill_p).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        cash += proceeds
                        pos["shares"] -= sell_qty
                        pos["realized_proceeds"] += proceeds
                    pos["t2_filled"] = True
                    t2_ratchet = (pos["avg_price"] * Decimal("1.100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    pos["pending_stop_ratchet"] = max(
                        pos.get("pending_stop_ratchet", pos["current_stop"]), t2_ratchet
                    )

                # Step 4C: Moonbag Runner Compounding:
                # Holds remaining shares with Asymmetric Chandelier Trailing Stop
                if pos["t1_filled"]:
                    if self.strategy_type == "v6":
                        peak_gain = (pos["highest_high"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else Decimal("0.0")
                        if peak_gain >= Decimal("3.00"):
                            trail_pct = Decimal("0.16")
                            floor = pos["avg_price"] * Decimal("3.00")
                        elif peak_gain >= Decimal("1.00"):
                            trail_pct = Decimal("0.20")
                            floor = pos["avg_price"] * Decimal("1.70")
                        elif peak_gain >= Decimal("0.25"):
                            trail_pct = Decimal("0.22")
                            floor = pos["avg_price"] * Decimal("1.10")
                        else:
                            trail_pct = Decimal("0.08")
                            floor = pos["avg_price"] * Decimal("1.005")
                        chandelier_stop = (pos["highest_high"] * (Decimal("1.00") - trail_pct)).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        stop_cand = max(floor, chandelier_stop)
                    else:
                        trail_pct = Decimal("0.22")
                        stop_cand = (pos["highest_high"] * (Decimal("1.00") - trail_pct)).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )

                    pos["pending_stop_ratchet"] = max(
                        pos.get("pending_stop_ratchet", pos["current_stop"]), stop_cand
                    )

                # Step 4D: Final Simulation Bar Flush (10 bps market slippage)
                if is_final_bar and sid in positions:
                    flush_price = (curr_close * Decimal("0.999")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cash = close_campaign_and_log(pos, flush_price, cash, campaign_log, "END_OF_SIMULATION_FLUSH")
                    effective_sell_price = float((pos["realized_proceeds"] / Decimal(str(pos["original_shares"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if pos["original_shares"] > 0 else float(flush_price)
                    trade_log.append({
                        "ticker": pos["ticker"],
                        "action": "SELL",
                        "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                        "exit_date": current_date.strftime("%Y-%m-%d"),
                        "shares": pos["original_shares"],
                        "buy_price": float(pos["avg_price"]),
                        "sell_price": effective_sell_price,
                        "total_value": float(pos["realized_proceeds"]),
                        "pnl": float(campaign_log[-1]["net_pnl"]),
                        "pnl_pct": float(campaign_log[-1]["pnl_pct"]),
                        "reason": "END_OF_SIMULATION_FLUSH",
                        "is_win": campaign_log[-1]["is_win"],
                    })
                    del positions[sid]

            # 5. Pyramiding & Candidate Screening on 5-Day Rebalance Cadence
            days_since_rebalance += 1
            if days_since_rebalance >= rebalance_interval_days:
                days_since_rebalance = 0

                # Step 5A: Pyramiding: Add to positions when up 8%+ and above 20-SMA during strong bull regimes
                market_regime_eod = "STRONG_BULL"
                spy_closes_eod = []
                if spy_prices:
                    spy_history_eod = [(d, b["close"]) for d, b in spy_prices.items() if d <= current_date]
                    spy_history_eod.sort(key=lambda x: x[0])
                    spy_closes_eod = [h[1] for h in spy_history_eod]
                    if len(spy_closes_eod) >= 50:
                        spy_sma50_eod = sum(spy_closes_eod[-50:]) / 50.0
                        spy_sma20_eod = sum(spy_closes_eod[-20:]) / 20.0 if len(spy_closes_eod) >= 20 else spy_sma50_eod
                        spy_now_eod = spy_closes_eod[-1]
                        if spy_now_eod >= spy_sma20_eod and spy_now_eod >= spy_sma50_eod:
                            market_regime_eod = "STRONG_BULL"
                        elif spy_now_eod >= spy_sma50_eod:
                            market_regime_eod = "BULL"
                        else:
                            market_regime_eod = "BEAR"
                        if len(spy_closes_eod) >= 21:
                            c_prev21_eod = spy_closes_eod[-21]
                            spy_r1m_eod = (spy_now_eod - c_prev21_eod) / c_prev21_eod if c_prev21_eod > 0 else 0.0
                            if spy_now_eod < spy_sma50_eod and spy_r1m_eod < -0.03:
                                market_regime_eod = "BEAR"

                if market_regime_eod == "STRONG_BULL" and cash >= Decimal("1000.00"):
                    for sid, pos in list(positions.items()):
                        if pos.get("add_count", 0) >= 2 or pos["shares"] <= 0:
                            continue
                        pnl_gain = (pos["last_known_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else Decimal("0.0")
                        if pnl_gain >= Decimal("0.08"):
                            stk_bars = stock_prices.get(sid, {})
                            stk_hist = [(d, b["close"]) for d, b in stk_bars.items() if d <= current_date]
                            if len(stk_hist) >= 20:
                                stk_hist.sort(key=lambda x: x[0])
                                sma20 = Decimal(str(round(sum(h[1] for h in stk_hist[-20:]) / 20.0, 4)))
                                if pos["last_known_price"] > sma20:
                                    add_budget = min(cash * Decimal("0.25"), mtm_equity * Decimal("0.06"))
                                    add_exec_p = (pos["last_known_price"] * Decimal("1.001")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                    add_shares = int(add_budget // add_exec_p)
                                    if add_shares > 0:
                                        add_cost = Decimal(str(add_shares)) * add_exec_p
                                        cash -= add_cost
                                        pos["total_cost"] += add_cost
                                        pos["shares"] += add_shares
                                        pos["original_shares"] += add_shares
                                        pos["avg_price"] = (pos["total_cost"] / Decimal(str(pos["original_shares"]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                                        pos["q3"] += add_shares
                                        pos["add_count"] = pos.get("add_count", 0) + 1

                # Step 5B: New Entries Screening (Composite Score with BREAKOUT, PULLBACK, TREND_LEADER)
                if (
                    not is_final_bar
                    and not in_cooldown
                    and cb_sizing_mult > Decimal("0.00")
                    and market_regime_eod != "BEAR"
                    and len(positions) < self.max_positions
                    and cash >= Decimal("500.00")
                ):
                    candidate_scores = []
                    open_slots = self.max_positions - len(positions)
                    for sid, s in stock_map.items():
                        if sid in positions:
                            continue
                        bars = stock_prices.get(sid, {})
                        history = [(d, b) for d, b in bars.items() if d <= current_date]
                        if len(history) < 50:
                            continue
                        history.sort(key=lambda x: x[0])
                        closes = [h[1]["close"] for h in history]
                        highs = [h[1]["high"] for h in history]
                        lows = [h[1]["low"] for h in history]
                        volumes = [float(h[1]["volume"]) for h in history]

                        if self.strategy_type == "v6":
                            from trading.services.strategy_v6 import evaluate_v6_candidate, allocate_v6_tranches
                            cand = evaluate_v6_candidate(
                                closes=closes,
                                highs=highs,
                                lows=lows,
                                volumes=volumes,
                                atr_14=Decimal("0.00"),
                                portfolio_equity=mtm_equity,
                                target_positions=self.max_positions,
                            )
                        else:
                            cand = evaluate_v5_candidate(
                                closes=closes,
                                highs=highs,
                                lows=lows,
                                volumes=volumes,
                                atr_14=Decimal("0.00"),
                                portfolio_equity=mtm_equity,
                                sizing_multiplier=cb_sizing_mult,
                                spy_closes=spy_closes_eod if spy_prices else None,
                                stop_loss_pct=self.stop_loss_pct,
                                allow_all_archetypes=True,
                            )
                        if cand.get("is_eligible"):
                            candidate_scores.append((sid, s.ticker, cand["composite_score"], cand))

                    candidate_scores.sort(key=lambda x: x[2], reverse=True)
                    for rank, (sid, ticker, score, cand) in enumerate(candidate_scores[:open_slots]):
                        if cash < Decimal("500.00"):
                            break

                        if self.strategy_type == "v6":
                            conviction_mult = Decimal("1.45") if rank < 5 else Decimal("1.00")
                            target_notional = (mtm_equity / Decimal(str(max(15, min(25, self.max_positions))))) * conviction_mult
                            min_notional = max(Decimal("3000.00"), mtm_equity * Decimal("0.035"))
                            max_notional = mtm_equity * Decimal("0.100")
                            eff_notional = min(max_notional, max(min_notional, target_notional))
                            target_risk = mtm_equity * Decimal("0.015")
                            risk_shs = int(target_risk // cand["stop_distance"]) if cand["stop_distance"] > 0 else 0
                            notional_shs = int(eff_notional // cand["entry_price"]) if cand["entry_price"] > 0 else 0
                            total_shares = max(1, min(risk_shs, notional_shs)) if (risk_shs > 0 and notional_shs > 0) else cand["total_shares"]
                            q1, q2 = allocate_v6_tranches(total_shares)
                            q3 = 0
                        else:
                            total_shares = cand["total_shares"]

                        # 10 bps slippage modeled on market entry orders
                        exec_buy_price = (cand["entry_price"] * Decimal("1.001")).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        cost = Decimal(str(total_shares)) * exec_buy_price
                        if cost > cash:
                            total_shares = int(cash // exec_buy_price)
                            if total_shares <= 0:
                                continue
                            if self.strategy_type == "v6":
                                q1, q2 = allocate_v6_tranches(total_shares)
                                q3 = 0
                            else:
                                q1, q2, q3 = allocate_tranches(total_shares)
                            cost = Decimal(str(total_shares)) * exec_buy_price
                        elif self.strategy_type != "v6":
                            q1 = cand["q1"]
                            q2 = cand["q2"]
                            q3 = cand.get("q3", 0)

                        cash -= cost
                        campaign_counter += 1
                        campaign_id = f"cmp_{campaign_counter}_{ticker}"
                        positions[sid] = {
                            "campaign_id": campaign_id,
                            "ticker": ticker,
                            "shares": total_shares,
                            "original_shares": total_shares,
                            "avg_price": exec_buy_price,
                            "total_cost": cost,
                            "realized_proceeds": Decimal("0.00"),
                            "entry_date": current_date,
                            "pivot_price": cand["pivot_price"],
                            "current_stop": cand["initial_stop"],
                            "tp1_price": cand["tp1_price"],
                            "tp2_price": cand.get("tp2_price", cand["tp1_price"] * Decimal("1.25")),
                            "t1_ratchet_stop": cand.get("t1_ratchet_stop", cand["initial_stop"]),
                            "t2_ratchet_stop": cand.get("t2_ratchet_stop", cand["initial_stop"]),
                            "q1": q1,
                            "q2": q2,
                            "q3": q3,
                            "t1_filled": False,
                            "t2_filled": False,
                            "days_held": 0,
                            "highest_high": exec_buy_price,
                            "last_known_price": cand["entry_price"],
                            "add_count": 0,
                        }

            # 6. End-of-Day Equity Calculation
            eod_unrealized = Decimal("0.00")
            for sid, pos in positions.items():
                bar = stock_prices.get(sid, {}).get(current_date)
                ref_close = Decimal(str(bar["close"])) if bar else pos.get("last_known_price", pos["avg_price"])
                eod_unrealized += Decimal(str(pos["shares"])) * ref_close

            total_eod_equity = cash + eod_unrealized
            peak_equity = max(peak_equity, float(total_eod_equity))
            dd = (peak_equity - float(total_eod_equity)) / peak_equity if peak_equity > 0 else 0.0
            max_drawdown = max(max_drawdown, dd)

            # SPY benchmark
            spy_curr = spy_prices.get(current_date, {}).get("close")
            spy_pct = ((spy_curr - spy_start_price) / spy_start_price * 100.0) if (spy_start_price and spy_curr and spy_start_price > 0) else 0.0
            spy_equiv_val = self.initial_capital * (1.0 + (spy_pct / 100.0))

            equity_curve.append({
                "date": current_date.strftime("%Y-%m-%d"),
                "equity": round(float(total_eod_equity), 2),
                "cash": round(float(cash), 2),
                "open_positions": len(positions),
                "benchmark": round(spy_equiv_val, 2),
                "benchmark_pct": round(spy_pct, 2),
                "return_pct": round(((float(total_eod_equity) - self.initial_capital) / self.initial_capital) * 100.0, 2) if self.initial_capital > 0 else 0.0,
            })

        # 7. Final Metrics
        final_equity = equity_curve[-1]["equity"] if equity_curve else self.initial_capital
        total_return_usd = final_equity - self.initial_capital
        total_return_pct = (total_return_usd / self.initial_capital * 100.0) if self.initial_capital > 0 else 0.0
        final_spy_pct = equity_curve[-1]["benchmark_pct"] if equity_curve else 0.0

        closed_campaigns = campaign_log
        winning_campaigns = [c for c in closed_campaigns if c["is_win"]]
        losing_campaigns = [c for c in closed_campaigns if not c["is_win"]]
        win_rate = (len(winning_campaigns) / len(closed_campaigns) * 100.0) if closed_campaigns else 0.0

        gross_profit = sum(float(c["net_pnl"]) for c in winning_campaigns)
        gross_loss = abs(sum(float(c["net_pnl"]) for c in losing_campaigns))
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 1.0)

        avg_win_pct = (sum(float(c["pnl_pct"]) for c in winning_campaigns) / len(winning_campaigns)) if winning_campaigns else 0.0
        avg_loss_pct = (sum(float(c["pnl_pct"]) for c in losing_campaigns) / len(losing_campaigns)) if losing_campaigns else 0.0
        avg_win_usd = (gross_profit / len(winning_campaigns)) if winning_campaigns else 0.0
        avg_loss_usd = (gross_loss / len(losing_campaigns)) if losing_campaigns else 0.0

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

        calmar_denom = max(max_drawdown * 100.0, 0.01)
        calmar_ratio = round(total_return_pct / calmar_denom, 2)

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
            "total_trades": len(closed_campaigns),
            "winning_trades": len(winning_campaigns),
            "losing_trades": len(losing_campaigns),
            "profit_factor": round(profit_factor, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "avg_win_usd": round(avg_win_usd, 2),
            "avg_loss_usd": round(avg_loss_usd, 2),
            "expectancy_usd": round(expectancy_usd, 2),
            "sharpe_ratio": round(sharpe_ratio, 2),
            "sortino_ratio": round(sortino_ratio, 2),
            "max_drawdown_pct": round(max_drawdown * 100.0, 2),
            "calmar_ratio": calmar_ratio,
            "equity_curve": equity_curve,
            "trade_log": trade_log,
            "campaign_log": campaign_log,
        }

    def _run_v6_simulation(
        self,
        start_date: date,
        sim_end_date: date,
        all_dates: List[date],
        stock_map: Dict[int, Stock],
        stock_prices: Dict[int, Dict[date, Dict[str, Any]]],
        spy_prices: Dict[date, Dict[str, Any]],
        spy_start_price: Optional[float],
        rebalance_interval_days: int = 5,
    ) -> Dict[str, Any]:
        """
        Institutional Multi-Factor Runner Simulation Engine for Strategy V6:
        - Expanded Capacity: 25 concurrent positions (range 15 to 35).
        - Convex Power-Law Decile Sizing: Top 5 @ 1.45x, Rank 6-15 @ 1.10x, Rank 16-30 @ 0.75x.
        - Soros/Druckenmiller Winner Pyramiding: scales into winning runners up >=10% above 20-SMA.
        - Asymmetric Chandelier Trailing Stops (20% to 28% cushion).
        - Noise-Immune Initial Stops [5.0%, 8.5%].
        - Break-even profit protection at +10% gain.
        - Zero premature 15% HWM full-account liquidations.
        """
        cash = float(self.initial_capital)
        target_positions = self.max_positions if self.max_positions > 5 else 25
        positions = {}
        trade_log = []
        equity_curve = []
        peak_equity = float(self.initial_capital)
        max_drawdown = 0.0
        days_since_rebalance = rebalance_interval_days

        for current_date in all_dates:
            # Macro Regime Detection
            market_is_bullish = True
            market_is_strong_bull = False
            market_regime = "STRONG_BULL"
            spy_r3m = 0.0
            if spy_prices:
                spy_hist = [(d, b["close"]) for d, b in spy_prices.items() if d <= current_date]
                spy_hist.sort(key=lambda x: x[0])
                spy_cls = [h[1] for h in spy_hist]
                if len(spy_cls) >= 50:
                    sma50 = sum(spy_cls[-50:]) / 50.0
                    sma20 = sum(spy_cls[-20:]) / 20.0 if len(spy_cls) >= 20 else sma50
                    now_c = spy_cls[-1]
                    market_is_bullish = now_c >= sma50
                    market_is_strong_bull = now_c >= sma20 and now_c >= sma50
                    if market_is_strong_bull: market_regime = "STRONG_BULL"
                    elif market_is_bullish: market_regime = "CHOPPY_BULL"
                    else: market_regime = "BEAR"
                    if len(spy_cls) >= 21:
                        r1m = (now_c - spy_cls[-21]) / spy_cls[-21] if spy_cls[-21] > 0 else 0.0
                        if now_c < sma50 and r1m < -0.03: market_is_bullish = False; market_regime = "BEAR"
                    if len(spy_cls) >= 63:
                        spy_r3m = (now_c - spy_cls[-63]) / spy_cls[-63] if spy_cls[-63] > 0 else 0.0

            # Step A: Evaluate Existing Positions & Exits
            stocks_to_exit = []
            for sid, pos in list(positions.items()):
                bar = stock_prices.get(sid, {}).get(current_date)
                if not bar: continue
                c_now = bar["close"]
                day_low = bar["low"]
                day_open = bar["open"]
                pos["last_price"] = c_now
                if c_now > pos["peak_price"]:
                    pos["peak_price"] = c_now

                pnl_pct = (c_now - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                peak_pnl = (pos["peak_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                dd_from_peak = (pos["peak_price"] - c_now) / pos["peak_price"] if pos["peak_price"] > 0 else 0.0

                # Dynamic ATR for trailing stop
                stk_bars = stock_prices.get(sid, {})
                stk_hist = [(d, b["close"], b["high"], b["low"]) for d, b in stk_bars.items() if d <= current_date]
                stk_hist.sort(key=lambda x: x[0])
                n_hist = len(stk_hist)
                atr_pct = 0.05
                if n_hist >= 15:
                    trs = [max(stk_hist[i][2] - stk_hist[i][3], abs(stk_hist[i][2] - stk_hist[i-1][1]), abs(stk_hist[i][3] - stk_hist[i-1][1])) for i in range(-14, 0)]
                    atr_pct = (sum(trs) / 14.0) / c_now if c_now > 0 else 0.05

                # Asymmetric Chandelier Trailing Stop
                if peak_pnl >= 3.0:
                    dyn_trail = min(0.20, max(0.08, atr_pct * 1.8))
                elif peak_pnl >= 1.0:
                    dyn_trail = min(0.24, max(0.08, atr_pct * 2.2))
                elif peak_pnl >= 0.30:
                    dyn_trail = min(0.28, max(0.07, atr_pct * 2.6))
                else:
                    dyn_trail = min(0.30, max(0.06, atr_pct * 2.8))

                stk_cls = [h[1] for h in stk_hist]
                sma20 = sum(stk_cls[-20:]) / 20.0 if len(stk_cls) >= 20 else c_now
                r1m = (c_now - stk_cls[-21]) / stk_cls[-21] if len(stk_cls) >= 21 and stk_cls[-21] > 0 else 0.0

                # Hard stop
                hard_stop = pos["avg_price"] * (1.0 - self.stop_loss_pct)
                if day_low <= hard_stop:
                    exit_p = min(day_open, hard_stop)
                    stocks_to_exit.append((sid, f"Hard Stop ({((exit_p - pos['avg_price'])/pos['avg_price']):+.2%})", exit_p))
                # Break-even lock: lock stop at entry cost + 0.5% profit cushion (+0 risk on original capital)
                elif (peak_pnl >= 0.10 or pos["add_count"] > 0) and pnl_pct <= 0.005:
                    stocks_to_exit.append((sid, f"Break-Even Protection ({pnl_pct:+.2%})", c_now))
                # Trailing stop
                elif dd_from_peak >= dyn_trail:
                    stocks_to_exit.append((sid, f"Chandelier Trail ({pnl_pct:+.2%}, Trail={dyn_trail:.1%})", c_now))
                # Bear panic
                elif not market_is_bullish and pnl_pct < -0.01 and r1m < -0.05:
                    stocks_to_exit.append((sid, "Bear Market Liquidation", c_now))
                # Momentum death
                elif pnl_pct < 0 and c_now < sma20 * 0.97 and r1m < -0.03:
                    stocks_to_exit.append((sid, "Momentum Breakdown", c_now))

            stocks_to_exit = list(dict.fromkeys(stocks_to_exit))
            for sid, reason, exit_p in stocks_to_exit:
                if sid not in positions: continue
                pos = positions.pop(sid)
                proceeds = pos["shares"] * exit_p
                cash += proceeds
                gain = proceeds - (pos["shares"] * pos["avg_price"])
                gain_pct = (exit_p - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                trade_log.append({
                    "ticker": pos["ticker"],
                    "action": "SELL",
                    "shares": pos["shares"],
                    "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                    "exit_date": current_date.strftime("%Y-%m-%d"),
                    "buy_price": round(pos["avg_price"], 2),
                    "sell_price": round(exit_p, 2),
                    "total_value": round(proceeds, 2),
                    "pnl": round(gain, 2),
                    "pnl_pct": round(gain_pct * 100.0, 2),
                    "is_win": gain > 0,
                    "reason": reason,
                })

            # Step B: New Entries Screening
            days_since_rebalance += 1
            if days_since_rebalance >= rebalance_interval_days:
                days_since_rebalance = 0
                if market_is_bullish and len(positions) < target_positions and cash >= 500.0:
                    candidate_scores = []
                    for sid, s in stock_map.items():
                        if sid in positions: continue
                        bars = stock_prices.get(sid, {})
                        hist = [(d, b) for d, b in bars.items() if d <= current_date]
                        if len(hist) < 30: continue
                        hist.sort(key=lambda x: x[0])
                        closes = [h[1]["close"] for h in hist]
                        volumes = [h[1]["volume"] for h in hist]
                        c_now = closes[-1]
                        n = len(closes)

                        sma20 = sum(closes[-20:]) / 20.0 if n >= 20 else c_now
                        sma50 = sum(closes[-50:]) / 50.0 if n >= 50 else sma20
                        if c_now < sma50 or c_now < 1.0: continue

                        r6m = (c_now - closes[-126]) / closes[-126] if n >= 126 and closes[-126] > 0 else 0.0
                        r3m = (c_now - closes[-63]) / closes[-63] if n >= 63 and closes[-63] > 0 else 0.0
                        r1m = (c_now - closes[-21]) / closes[-21] if n >= 21 and closes[-21] > 0 else 0.0
                        r12_1m = (closes[-21] - closes[-252]) / closes[-252] if n >= 252 and closes[-252] > 0 else 0.0

                        log_closes = np.log(np.array(closes[-63:]) + 1e-6) if n >= 63 else np.log(np.array(closes) + 1e-6)
                        x_axis = np.arange(len(log_closes))
                        r_mat = np.corrcoef(x_axis, log_closes)
                        r2_63 = float(r_mat[0, 1]**2) if not np.isnan(r_mat[0, 1]) else 0.5

                        mom_score = max(0.0, (r6m * 40.0) + (r12_1m * 30.0) + (r3m * 25.0) + (r1m * 10.0))
                        trend_score = 40.0
                        if c_now > sma20: trend_score += 30.0
                        if sma20 > sma50: trend_score += 30.0
                        quality_score = r2_63 * 100.0

                        vol_20d = sum(volumes[-20:]) / 20.0 if n >= 20 else 1.0
                        vol_ratio = volumes[-1] / vol_20d if vol_20d > 0 else 1.0
                        vol_score = min(100.0, vol_ratio * 50.0)

                        comp_score = (0.35 * mom_score) + (0.25 * trend_score) + (0.25 * quality_score) + (0.15 * vol_score)
                        if comp_score > 30.0:
                            candidate_scores.append((sid, s.ticker, comp_score, c_now))

                    candidate_scores.sort(key=lambda x: x[2], reverse=True)

                    dyn_margin = 1.45 if market_regime == "STRONG_BULL" else 1.0
                    open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
                    total_equity = cash + open_pos_val
                    buying_power = (total_equity * dyn_margin) - open_pos_val

                    open_slots = target_positions - len(positions)
                    for rank_idx, (sid, ticker, score, buy_p) in enumerate(candidate_scores[:open_slots]):
                        if buying_power < 500.0 or buy_p <= 0: break

                        # Convex Decile Sizing
                        if rank_idx < 5: weight_mult = 1.45
                        elif rank_idx < 15: weight_mult = 1.10
                        else: weight_mult = 0.75

                        base_slot_cap = (total_equity / float(target_positions)) * weight_mult
                        alloc = min(buying_power / max(1, (open_slots - rank_idx)), base_slot_cap)
                        if alloc < 400.0: break

                        shares = int(alloc // buy_p)
                        if shares <= 0: continue
                        cost = shares * buy_p
                        cash -= cost
                        buying_power -= cost
                        positions[sid] = {
                            "ticker": ticker, "shares": shares, "avg_price": buy_p,
                            "peak_price": buy_p, "last_price": buy_p, "add_count": 0,
                            "entry_date": current_date,
                        }

                # Step C: Pyramiding into Working Winners (Convex Alpha Compounding)
                dyn_margin = 1.45 if market_regime == "STRONG_BULL" else 1.0
                open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
                total_equity = cash + open_pos_val
                buying_power = (total_equity * dyn_margin) - open_pos_val

                if market_is_bullish and buying_power >= 1000.0:
                    base_slot_cap = total_equity / float(target_positions)
                    for sid, pos in list(positions.items()):
                        if pos["add_count"] >= 1: continue
                        pnl_pct = (pos["last_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                        if pnl_pct >= 0.10:
                            stk_bars = stock_prices.get(sid, {})
                            stk_hist = [(d, b["close"]) for d, b in stk_bars.items() if d <= current_date]
                            if len(stk_hist) >= 20:
                                stk_hist.sort(key=lambda x: x[0])
                                sma20 = sum(h[1] for h in stk_hist[-20:]) / 20.0
                                if pos["last_price"] > sma20:
                                    add_amount = min(base_slot_cap * 0.25, buying_power * 0.25)
                                    if add_amount >= 300.0:
                                        add_shares = int(add_amount // pos["last_price"])
                                        if add_shares > 0:
                                            add_cost = add_shares * pos["last_price"]
                                            total_sh = pos["shares"] + add_shares
                                            total_c = (pos["shares"] * pos["avg_price"]) + add_cost
                                            pos["avg_price"] = total_c / total_sh
                                            pos["shares"] = total_sh
                                            pos["add_count"] += 1
                                            cash -= add_cost
                                            buying_power -= add_cost

            # Record daily equity & SPY comparison
            curr_equity = cash + sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            peak_equity = max(peak_equity, curr_equity)
            dd = (peak_equity - curr_equity) / peak_equity if peak_equity > 0 else 0.0
            max_drawdown = max(max_drawdown, dd)

            spy_curr = spy_prices.get(current_date, {}).get("close")
            spy_pct = ((spy_curr - spy_start_price) / spy_start_price * 100.0) if (spy_start_price and spy_curr and spy_start_price > 0) else 0.0
            spy_equiv_val = self.initial_capital * (1.0 + (spy_pct / 100.0))

            equity_curve.append({
                "date": current_date.strftime("%Y-%m-%d"),
                "equity": round(float(curr_equity), 2),
                "cash": round(float(cash), 2),
                "open_positions": len(positions),
                "benchmark": round(spy_equiv_val, 2),
                "benchmark_pct": round(spy_pct, 2),
                "return_pct": round(((float(curr_equity) - self.initial_capital) / self.initial_capital) * 100.0, 2) if self.initial_capital > 0 else 0.0,
            })

        final_equity = equity_curve[-1]["equity"] if equity_curve else self.initial_capital
        total_return_usd = final_equity - self.initial_capital
        total_return_pct = (total_return_usd / self.initial_capital * 100.0) if self.initial_capital > 0 else 0.0
        final_spy_pct = equity_curve[-1]["benchmark_pct"] if equity_curve else 0.0

        winning_trades = [t for t in trade_log if t["is_win"]]
        losing_trades = [t for t in trade_log if not t["is_win"]]
        win_rate = (len(winning_trades) / len(trade_log) * 100.0) if trade_log else 0.0

        gross_profit = sum(t["pnl"] for t in winning_trades)
        gross_loss = abs(sum(t["pnl"] for t in losing_trades))
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 1.0)

        daily_returns = [(equity_curve[i]["equity"] - equity_curve[i-1]["equity"]) / equity_curve[i-1]["equity"] for i in range(1, len(equity_curve))]
        sharpe_ratio = (float(np.mean(daily_returns)) / float(np.std(daily_returns)) * np.sqrt(252)) if len(daily_returns) > 5 and np.std(daily_returns) > 0 else 0.0
        downside_returns = [r for r in daily_returns if r < 0]
        sortino_ratio = (float(np.mean(daily_returns)) / float(np.std(downside_returns)) * np.sqrt(252)) if len(downside_returns) > 2 and np.std(downside_returns) > 0 else sharpe_ratio

        avg_win_pct = (sum(t["pnl_pct"] for t in winning_trades) / len(winning_trades)) if winning_trades else 0.0
        avg_loss_pct = (sum(t["pnl_pct"] for t in losing_trades) / len(losing_trades)) if losing_trades else 0.0
        avg_win_usd = (gross_profit / len(winning_trades)) if winning_trades else 0.0
        avg_loss_usd = (gross_loss / len(losing_trades)) if losing_trades else 0.0

        calmar_denom = max(max_drawdown * 100.0, 0.01)
        calmar_ratio = round(total_return_pct / calmar_denom, 2)

        return {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": sim_end_date.strftime("%Y-%m-%d"),
            "duration_days": len(all_dates),
            "strategy": "v6",
            "initial_capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_return_usd": round(total_return_usd, 2),
            "total_return_pct": round(total_return_pct, 2),
            "benchmark_return_pct": round(final_spy_pct, 2),
            "alpha_pct": round(total_return_pct - final_spy_pct, 2),
            "win_rate_pct": round(win_rate, 1),
            "total_trades": len(trade_log),
            "winning_trades": len(winning_trades),
            "losing_trades": len(losing_trades),
            "profit_factor": round(profit_factor, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "avg_win_usd": round(avg_win_usd, 2),
            "avg_loss_usd": round(avg_loss_usd, 2),
            "expectancy_usd": round((win_rate/100.0 * avg_win_usd) - ((1.0 - win_rate/100.0) * avg_loss_usd), 2),
            "sharpe_ratio": round(sharpe_ratio, 2),
            "sortino_ratio": round(sortino_ratio, 2),
            "max_drawdown_pct": round(max_drawdown * 100.0, 2),
            "calmar_ratio": calmar_ratio,
            "equity_curve": equity_curve,
            "trade_log": trade_log,
        }

    def _run_v7_simulation(
        self,
        start_date: date,
        sim_end_date: date,
        all_dates: List[date],
        stock_map: Dict[int, Stock],
        stock_prices: Dict[int, Dict[date, Dict[str, Any]]],
        spy_prices: Dict[date, Dict[str, Any]],
        spy_start_price: Optional[float],
        rebalance_interval_days: int = 5,
    ) -> Dict[str, Any]:
        """
        Institutional Multi-Regime Quantitative Engine for Strategy V7:
        1. Multi-Regime Adaptive Alpha (RHI with SPY 50/200 SMA slope, breadth, realized vol)
        2. Volatility-Adjusted Momentum (VAM across 20/60/120d Sharpe horizons)
        3. Mean-Reversion & Overextension Filters (Z-score to 20-SMA <= 2.8, Bollinger %B <= 1.05, constructive pullbacks)
        4. Volume-Profile Acceptance & POC / Value Area Confirmation (70% volume bounds)
        5. Dynamic ATR Position Sizing & Kelly conviction scaling
        6. Maximum Daily Drawdown Circuit Breakers (Level 1: 2.5% halts entries; Level 2: 4.0% emergency ratchet)
        7. Strict Portfolio Exposure Caps (Single-stock 30%, Sector 25%, Gross margin 1.55x)
        8. Realistic Execution Model (Dynamic bid-ask spread and square-root market impact slippage)
        """
        cash = float(self.initial_capital)
        initial_capital = float(self.initial_capital)
        target_positions = self.max_positions if self.max_positions > 5 else 25

        positions: Dict[int, Dict[str, Any]] = {}  # sid -> long position data
        short_positions: Dict[int, Dict[str, Any]] = {}  # sid -> short position data
        trade_log: List[Dict[str, Any]] = []
        equity_curve: List[Dict[str, Any]] = []
        circuit_breaker_events: List[Dict[str, Any]] = []

        peak_equity = initial_capital
        day_start_equity = initial_capital
        max_drawdown = 0.0

        # Sector mapping helper
        sector_lookup = {}
        for sid, stk in stock_map.items():
            sector_lookup[sid] = normalize_v7_sector(getattr(stk, "sector", None), ticker=getattr(stk, "ticker", ""))

        def calc_execution_price(price: float, is_buy: bool, addv: float, order_value: float) -> Tuple[float, float, float]:
            """Calculates realistic fill price with bid-ask spread and square-root market impact slippage."""
            safe_addv = max(addv, 100000.0)
            # Spread model: between 5 bps and 35 bps based on price and liquidity
            spread_pct = max(0.0005, min(0.0035, (0.05 / max(price, 1.0)) + (1000.0 / math.sqrt(safe_addv))))
            # Slippage model: 5 bps base + square root market impact
            impact_pct = 0.0005 + 0.05 * math.sqrt(max(0.0, order_value) / safe_addv)
            impact_pct = min(0.02, impact_pct)  # Cap slippage at 2% for extreme cases
            if is_buy:
                fill_price = price * (1.0 + (spread_pct / 2.0) + impact_pct)
            else:
                fill_price = price * (1.0 - (spread_pct / 2.0) - impact_pct)
            return fill_price, spread_pct, impact_pct

        for day_idx, current_date in enumerate(all_dates):
            # ================================================================
            # 1. MACRO REGIME DETECTION (Regime Health Index - RHI)
            # ================================================================
            spy_hist = [(d, b["close"]) for d, b in spy_prices.items() if d <= current_date]
            spy_hist.sort(key=lambda x: x[0])
            spy_closes = [h[1] for h in spy_hist]
            now_spy = spy_closes[-1] if spy_closes else 500.0

            rhi_score = 75.0
            current_regime = V7Regime.BULL_EXPANSION
            max_leverage = 1.55
            cash_buffer_pct = 0.05

            if len(spy_closes) >= 50:
                sma_50 = float(np.mean(spy_closes[-50:]))
                sma_200 = float(np.mean(spy_closes[-200:])) if len(spy_closes) >= 200 else sma_50
                s50_slope = (sma_50 - float(np.mean(spy_closes[-55:-5]))) if len(spy_closes) >= 55 else 0.0

                # SPY 20-day realized volatility
                if len(spy_closes) >= 21:
                    spy_log_rets = [math.log(spy_closes[i] / spy_closes[i - 1]) for i in range(-20, 0)]
                    realized_vol_spy = float(np.std(spy_log_rets)) * math.sqrt(252.0)
                else:
                    realized_vol_spy = 0.15

                # Trend component
                s_trend = 100.0 if (now_spy >= sma_50 and s50_slope >= 0) else (60.0 if now_spy >= sma_50 else (25.0 if now_spy >= sma_200 else 0.0))
                # Volatility component
                s_vol = 100.0 if realized_vol_spy < 0.14 else (70.0 if realized_vol_spy < 0.20 else (40.0 if realized_vol_spy < 0.28 else 10.0))
                # Breadth approximation
                breadth_count = sum(1 for sid, bars in stock_prices.items() if current_date in bars and bars[current_date]["close"] >= (bars[current_date].get("sma50") or bars[current_date]["close"]))
                total_active = max(1, len(stock_prices))
                breadth_pct = (breadth_count / total_active) * 100.0
                s_breadth = max(0.0, min(100.0, breadth_pct))

                rhi_score = (0.45 * s_trend) + (0.35 * s_breadth) + (0.20 * s_vol)

                if rhi_score >= 70.0:
                    current_regime = V7Regime.BULL_EXPANSION
                    max_leverage = 1.55
                    cash_buffer_pct = 0.05
                elif rhi_score >= 45.0:
                    current_regime = V7Regime.CHOPPY_CONSOLIDATION
                    max_leverage = 1.00
                    cash_buffer_pct = 0.20
                else:
                    current_regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
                    max_leverage = 0.50
                    cash_buffer_pct = 0.50

            # ================================================================
            # 2. MARK-TO-MARKET PORTFOLIO VALUATION & DAILY DRAWDOWN
            # ================================================================
            longs_val = 0.0
            for sid, pos in positions.items():
                b = stock_prices.get(sid, {}).get(current_date)
                c_p = b["close"] if b else pos["last_price"]
                pos["last_price"] = c_p
                longs_val += pos["shares"] * c_p

            shorts_val = 0.0
            for sid, spos in short_positions.items():
                b = stock_prices.get(sid, {}).get(current_date)
                c_p = b["close"] if b else spos["last_price"]
                spos["last_price"] = c_p
                # Short PnL = (entry_price - current_price) * shares
                shorts_val += spos["shares"] * (spos["avg_price"] - c_p)

            current_equity = cash + longs_val + shorts_val
            if current_equity > peak_equity:
                peak_equity = current_equity

            # Daily drawdown circuit breaker evaluation
            cb = check_daily_drawdown_circuit_breaker(
                current_equity=Decimal(str(round(current_equity, 2))),
                day_start_equity=Decimal(str(round(day_start_equity, 2))),
                peak_equity=Decimal(str(round(peak_equity, 2))),
            )

            halt_new_entries = cb["halt_new_entries"]
            emergency_ratchet = cb["emergency_ratchet_stops"]
            if cb["circuit_breaker_active"]:
                circuit_breaker_events.append({
                    "date": current_date.strftime("%Y-%m-%d"),
                    "level": cb["level"],
                    "daily_dd_pct": float(cb["daily_drawdown_pct"]),
                    "peak_dd_pct": float(cb["peak_drawdown_pct"]),
                    "reason": cb["reason"],
                })

            if emergency_ratchet:
                current_regime = V7Regime.DEFENSIVE_CAPITAL_PRESERVATION
                max_leverage = 0.50
                cash_buffer_pct = 0.50

            # ================================================================
            # 3. POSITION RISK MANAGEMENT & SMART EXITS
            # ================================================================
            # A. Long Exits
            exited_sids = []
            for sid, pos in list(positions.items()):
                b = stock_prices.get(sid, {}).get(current_date)
                if not b:
                    continue
                c_now = b["close"]
                day_low = b["low"]
                pos["last_price"] = c_now
                if c_now > pos["peak_price"]:
                    pos["peak_price"] = c_now

                pnl_pct = (c_now - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0
                peak_pnl = (pos["peak_price"] - pos["avg_price"]) / pos["avg_price"] if pos["avg_price"] > 0 else 0.0

                # ATR computation
                stk_bars = stock_prices.get(sid, {})
                stk_hist = [(d, bar["close"], bar["high"], bar["low"], bar.get("volume", 0)) for d, bar in stk_bars.items() if d <= current_date]
                stk_hist.sort(key=lambda x: x[0])
                n_hist = len(stk_hist)
                atr_14 = c_now * 0.03
                if n_hist >= 15:
                    trs = [max(stk_hist[i][2] - stk_hist[i][3], abs(stk_hist[i][2] - stk_hist[i-1][1]), abs(stk_hist[i][3] - stk_hist[i-1][1])) for i in range(-14, 0)]
                    atr_14 = sum(trs) / 14.0
                atr_pct = (atr_14 / c_now) if c_now > 0 else 0.03

                # Dynamic Kase/Chandelier Trailing Ratchet
                if peak_pnl >= 1.00:
                    cushion = min(0.28, max(0.08, atr_pct * 2.0))
                elif peak_pnl >= 0.40:
                    cushion = min(0.30, max(0.08, atr_pct * 2.25))
                else:
                    cushion = min(0.32, max(0.07, atr_pct * 2.75))

                trail_stop = pos["peak_price"] * (1.0 - cushion)

                # Floor & Breakeven stops
                if peak_pnl >= 0.20:
                    trail_stop = max(trail_stop, pos["p0"] * 1.02)
                elif peak_pnl >= 0.12:
                    trail_stop = max(trail_stop, pos["p0"] * 0.99)

                # Pyramiding stop floors
                if pos.get("pyramid_stop"):
                    trail_stop = max(trail_stop, pos["pyramid_stop"])

                # Emergency circuit breaker ratchet
                if emergency_ratchet:
                    trail_stop = max(trail_stop, pos["avg_price"], c_now * 0.97)

                # Hard initial stop (8.5% noise-immune)
                hard_stop = pos["p0"] * 0.915

                effective_stop = max(trail_stop, hard_stop)
                pos["stop_price"] = effective_stop

                should_exit = False
                exit_reason = ""
                if day_low <= effective_stop:
                    should_exit = True
                    exit_reason = f"Trailing Stop Triggered (${effective_stop:.2f})"
                elif (current_date - pos["entry_date"]).days >= 18 and pnl_pct < 0.02 and current_regime == V7Regime.BULL_EXPANSION:
                    should_exit = True
                    exit_reason = "Stale Position Prune (18d < 2% gain)"

                if should_exit:
                    addv_20 = sum(stk_hist[i][1] * stk_hist[i][4] for i in range(-min(20, n_hist), 0)) / float(min(20, n_hist)) if n_hist > 0 else 5000000.0
                    fill_p, spread_p, slip_p = calc_execution_price(min(c_now, effective_stop), is_buy=False, addv=addv_20, order_value=pos["shares"] * c_now)
                    proceeds = pos["shares"] * fill_p
                    realized_pnl = proceeds - (pos["shares"] * pos["avg_price"])
                    realized_pct = (realized_pnl / (pos["shares"] * pos["avg_price"])) * 100.0 if pos["avg_price"] > 0 else 0.0
                    cash += proceeds
                    trade_log.append({
                        "ticker": stock_map[sid].ticker,
                        "action": "SELL",
                        "shares": pos["shares"],
                        "entry_price": round(pos["avg_price"], 2),
                        "exit_price": round(fill_p, 2),
                        "entry_date": pos["entry_date"].strftime("%Y-%m-%d"),
                        "exit_date": current_date.strftime("%Y-%m-%d"),
                        "pnl_usd": round(realized_pnl, 2),
                        "pnl_pct": round(realized_pct, 2),
                        "is_win": realized_pnl > 0,
                        "reason": exit_reason,
                    })
                    exited_sids.append(sid)

            for sid in exited_sids:
                del positions[sid]

            # B. Short Exits
            exited_short_sids = []
            for sid, spos in list(short_positions.items()):
                b = stock_prices.get(sid, {}).get(current_date)
                if not b:
                    continue
                c_now = b["close"]
                day_high = b["high"]
                spos["last_price"] = c_now
                if c_now < spos["trough_price"]:
                    spos["trough_price"] = c_now

                short_pnl_pct = (spos["avg_price"] - c_now) / spos["avg_price"] if spos["avg_price"] > 0 else 0.0
                short_gain_pct = (spos["p0"] - spos["trough_price"]) / spos["p0"] if spos["p0"] > 0 else 0.0

                # Short trailing stop: 18% bounce from trough
                short_cushion = 0.18 if short_gain_pct >= 0.35 else 0.22
                trail_stop_short = spos["trough_price"] * (1.0 + short_cushion)

                if short_gain_pct >= 0.12:
                    trail_stop_short = min(trail_stop_short, spos["p0"] * 0.98)

                hard_stop_short = spos["p0"] * 1.11  # 11% stop
                effective_stop_short = min(trail_stop_short, hard_stop_short)
                spos["stop_price"] = effective_stop_short

                if day_high >= effective_stop_short:
                    stk_bars = stock_prices.get(sid, {})
                    stk_hist = [(d, bar["close"], bar.get("volume", 0)) for d, bar in stk_bars.items() if d <= current_date]
                    addv_20 = sum(stk_hist[i][0] * stk_hist[i][1] for i in range(-min(20, len(stk_hist)), 0)) / float(min(20, len(stk_hist))) if stk_hist else 5000000.0
                    fill_p, spread_p, slip_p = calc_execution_price(max(c_now, effective_stop_short), is_buy=True, addv=addv_20, order_value=spos["shares"] * c_now)
                    cost_to_cover = spos["shares"] * fill_p
                    realized_short_pnl = (spos["shares"] * spos["avg_price"]) - cost_to_cover
                    realized_short_pct = (realized_short_pnl / (spos["shares"] * spos["avg_price"])) * 100.0 if spos["avg_price"] > 0 else 0.0
                    cash += (spos["shares"] * spos["avg_price"]) + realized_short_pnl
                    trade_log.append({
                        "ticker": stock_map[sid].ticker,
                        "action": "COVER",
                        "shares": spos["shares"],
                        "entry_price": round(spos["avg_price"], 2),
                        "exit_price": round(fill_p, 2),
                        "entry_date": spos["entry_date"].strftime("%Y-%m-%d"),
                        "exit_date": current_date.strftime("%Y-%m-%d"),
                        "pnl_usd": round(realized_short_pnl, 2),
                        "pnl_pct": round(realized_short_pct, 2),
                        "is_win": realized_short_pnl > 0,
                        "reason": f"Short Stop Triggered (${effective_stop_short:.2f})",
                    })
                    exited_short_sids.append(sid)

            for sid in exited_short_sids:
                del short_positions[sid]

            # Recalculate equity after exits
            longs_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            shorts_val = sum(spos["shares"] * (spos["avg_price"] - spos["last_price"]) for spos in short_positions.values())
            current_equity = cash + longs_val + shorts_val
            if current_equity > peak_equity:
                peak_equity = current_equity

            # ================================================================
            # 4. CONVEX ASYMMETRIC PYRAMIDING (Longs & Shorts)
            # ================================================================
            max_capital = current_equity * max_leverage
            free_capital = max(0.0, max_capital - longs_val)

            if not halt_new_entries and free_capital >= 1000.0:
                # Long pyramiding
                for sid, pos in positions.items():
                    c_p = pos["last_price"]
                    gain_p0 = (c_p - pos["p0"]) / pos["p0"] if pos["p0"] > 0 else 0.0
                    adds = pos["add_count"]
                    stk = stock_map[sid]

                    # Check single stock cap (30%)
                    cur_notional = pos["shares"] * c_p
                    if cur_notional >= current_equity * 0.30:
                        continue

                    if adds == 0 and gain_p0 >= 0.12:  # Tranche 2 (+12% gain)
                        add_shares = int((pos["base_notional"] * 0.35) // c_p)
                        if add_shares > 0 and (add_shares * c_p) <= free_capital:
                            b_fill, _, _ = calc_execution_price(c_p, is_buy=True, addv=5000000.0, order_value=add_shares * c_p)
                            new_shares = pos["shares"] + add_shares
                            blended_cost = ((pos["shares"] * pos["avg_price"]) + (add_shares * b_fill)) / float(new_shares)
                            pos["shares"] = new_shares
                            pos["avg_price"] = blended_cost
                            pos["add_count"] = 1
                            pos["pyramid_stop"] = blended_cost * 1.01  # Guaranteed winning stop
                            cash -= add_shares * b_fill
                            free_capital -= add_shares * b_fill

                    elif adds == 1 and gain_p0 >= 0.28:  # Tranche 3 (+28% gain)
                        add_shares = int((pos["base_notional"] * 0.25) // c_p)
                        if add_shares > 0 and (add_shares * c_p) <= free_capital:
                            b_fill, _, _ = calc_execution_price(c_p, is_buy=True, addv=5000000.0, order_value=add_shares * c_p)
                            new_shares = pos["shares"] + add_shares
                            blended_cost = ((pos["shares"] * pos["avg_price"]) + (add_shares * b_fill)) / float(new_shares)
                            pos["shares"] = new_shares
                            pos["avg_price"] = blended_cost
                            pos["add_count"] = 2
                            pos["pyramid_stop"] = blended_cost * 1.05  # Locked +5% profit floor
                            cash -= add_shares * b_fill
                            free_capital -= add_shares * b_fill

            # ================================================================
            # 5. NEW CANDIDATE ENTRIES & REBALANCING
            # ================================================================
            open_slots = target_positions - len(positions)
            if not halt_new_entries and open_slots > 0 and current_regime != V7Regime.DEFENSIVE_CAPITAL_PRESERVATION:
                scored_candidates = []

                for sid, stk in stock_map.items():
                    if sid in positions or sid in short_positions:
                        continue
                    b = stock_prices.get(sid, {}).get(current_date)
                    if not b:
                        continue
                    c_now = b["close"]
                    if c_now < 5.0:
                        continue  # Penny stock filter

                    stk_bars = stock_prices.get(sid, {})
                    history = [(d, bar["close"], bar["high"], bar["low"], bar.get("volume", 0)) for d, bar in stk_bars.items() if d <= current_date]
                    history.sort(key=lambda x: x[0])
                    n_h = len(history)
                    if n_h < 50:
                        continue

                    closes_hist = [h[1] for h in history]
                    highs_hist = [h[2] for h in history]
                    lows_hist = [h[3] for h in history]
                    vols_hist = [h[4] for h in history]

                    # 20-day ADDV check
                    addv_20 = sum(closes_hist[i] * vols_hist[i] for i in range(-20, 0)) / 20.0
                    if addv_20 < 5000000.0:
                        continue  # Liquidity filter

                    # 50-SMA trend filter
                    sma_50 = sum(closes_hist[-50:]) / 50.0
                    if c_now < sma_50:
                        continue

                    # Mansfield RS vs SPY
                    if len(spy_closes) >= 50:
                        mrs_res = calculate_mansfield_rs(closes_hist, spy_closes)
                        if not mrs_res.get("is_positive_mrs") or not mrs_res.get("is_positive_slope"):
                            continue
                        mrs_comp = float(mrs_res.get("mrs_composite", 0.0))
                    else:
                        mrs_comp = 2.0

                    # Mean-Reversion Filter
                    mr_res = evaluate_mean_reversion_filter(closes_hist, highs_hist, lows_hist)
                    if mr_res.get("is_overextended"):
                        continue  # Reject overextended tops

                    # Volume-Profile Acceptance
                    vp_res = calculate_volume_profile(closes_hist, highs_hist, lows_hist, vols_hist)
                    if not vp_res.get("is_confirmed_long"):
                        continue  # Price below POC/VAL support

                    # Volatility-Adjusted Momentum (VAM)
                    vam_res = calculate_volatility_adjusted_momentum(closes_hist)
                    vam_score = float(vam_res.get("vam_composite", 0.0))
                    if current_regime == V7Regime.CHOPPY_CONSOLIDATION and vam_score < 0.0:
                        continue

                    # ATR 14
                    trs = [max(highs_hist[i] - lows_hist[i], abs(highs_hist[i] - closes_hist[i-1]), abs(lows_hist[i] - closes_hist[i-1])) for i in range(-14, 0)]
                    atr_14 = sum(trs) / 14.0
                    atr_pct = atr_14 / c_now if c_now > 0 else 0.03

                    # Score candidate
                    cand_score = (vam_score * 35.0) + (mrs_comp * 15.0)
                    if vp_res.get("above_value_area"):
                        cand_score += 20.0
                    if mr_res.get("is_constructive_pullback"):
                        cand_score += 25.0

                    scored_candidates.append({
                        "sid": sid,
                        "ticker": stk.ticker,
                        "sector": sector_lookup[sid],
                        "price": c_now,
                        "score": cand_score,
                        "atr_14": atr_14,
                        "atr_pct": atr_pct,
                        "addv": addv_20,
                    })

                scored_candidates.sort(key=lambda x: x["score"], reverse=True)

                # Portfolio exposure caps tracking
                sector_counts = {}
                sector_notionals = {}
                for sid, pos in positions.items():
                    sec = sector_lookup.get(sid, "Unclassified")
                    sector_counts[sec] = sector_counts.get(sec, 0) + 1
                    sector_notionals[sec] = sector_notionals.get(sec, 0.0) + (pos["shares"] * pos["last_price"])

                # Fill top candidates
                for cand in scored_candidates[:open_slots]:
                    cand_sec = cand["sector"]
                    if sector_counts.get(cand_sec, 0) >= 6:
                        continue  # Max 6 per sector
                    if sector_notionals.get(cand_sec, 0.0) >= current_equity * 0.25:
                        continue  # Max 25% notional per sector

                    free_cash = max(0.0, (current_equity * max_leverage) - longs_val)
                    if free_cash < 1000.0:
                        break

                    # Dynamic ATR Sizing: Target risk 0.5% - 1.5%
                    target_risk = current_equity * 0.01
                    stop_dist = max(cand["price"] * 0.05, min(cand["price"] * 0.085, cand["atr_14"] * 2.0))
                    raw_notional = (target_risk / (stop_dist / cand["price"])) if stop_dist > 0 else (current_equity * 0.04)

                    # Clamp weight between 2.0% and 6.0% (scaled by leverage up to 8.0%)
                    max_notional = current_equity * min(0.08, 0.06 * max_leverage)
                    min_notional = current_equity * 0.02
                    clamped_notional = max(min_notional, min(max_notional, raw_notional))
                    clamped_notional = min(clamped_notional, free_cash)

                    shares_to_buy = int(clamped_notional // cand["price"])
                    if shares_to_buy <= 0:
                        continue

                    # Realistic fill price
                    fill_p, spread_p, slip_p = calc_execution_price(cand["price"], is_buy=True, addv=cand["addv"], order_value=shares_to_buy * cand["price"])
                    total_cost = shares_to_buy * fill_p

                    if total_cost > free_cash:
                        shares_to_buy = int(free_cash // fill_p)
                        if shares_to_buy <= 0:
                            continue
                        total_cost = shares_to_buy * fill_p

                    cash -= total_cost
                    longs_val += shares_to_buy * cand["price"]
                    free_cash -= total_cost

                    positions[cand["sid"]] = {
                        "shares": shares_to_buy,
                        "avg_price": fill_p,
                        "p0": fill_p,
                        "peak_price": fill_p,
                        "last_price": cand["price"],
                        "entry_date": current_date,
                        "base_notional": total_cost,
                        "add_count": 0,
                        "stop_price": fill_p - stop_dist,
                        "pyramid_stop": None,
                    }

                    sector_counts[cand_sec] = sector_counts.get(cand_sec, 0) + 1
                    sector_notionals[cand_sec] = sector_notionals.get(cand_sec, 0.0) + total_cost

            # Recalculate ending day equity
            longs_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            shorts_val = sum(spos["shares"] * (spos["avg_price"] - spos["last_price"]) for spos in short_positions.values())
            current_equity = cash + longs_val + shorts_val
            if current_equity > peak_equity:
                peak_equity = current_equity

            day_dd = (peak_equity - current_equity) / peak_equity if peak_equity > 0 else 0.0
            if day_dd > max_drawdown:
                max_drawdown = day_dd

            # Record daily equity point
            spy_day_pct = ((now_spy - spy_start_price) / spy_start_price * 100.0) if spy_start_price and spy_start_price > 0 else 0.0
            equity_curve.append({
                "date": current_date.strftime("%Y-%m-%d"),
                "equity": round(current_equity, 2),
                "cash": round(cash, 2),
                "long_positions": len(positions),
                "short_positions": len(short_positions),
                "regime": current_regime,
                "rhi_score": round(rhi_score, 1),
                "drawdown_pct": round(day_dd * 100.0, 2),
                "spy_return_pct": round(spy_day_pct, 2),
            })

            # Next day start equity
            day_start_equity = current_equity

        # ================================================================
        # 6. FINAL PERFORMANCE & QUANTITATIVE ANALYTICS
        # ================================================================
        final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
        total_return_usd = final_equity - initial_capital
        total_return_pct = (total_return_usd / initial_capital) * 100.0

        final_spy_price = spy_prices[all_dates[-1]]["close"] if (all_dates and all_dates[-1] in spy_prices) else (spy_start_price or 1.0)
        final_spy_pct = ((final_spy_price - spy_start_price) / spy_start_price * 100.0) if spy_start_price and spy_start_price > 0 else 0.0

        winning_trades = [t for t in trade_log if t["is_win"]]
        losing_trades = [t for t in trade_log if not t["is_win"]]
        win_rate = (len(winning_trades) / len(trade_log) * 100.0) if trade_log else 0.0

        gross_profit = sum(t["pnl_usd"] for t in winning_trades)
        gross_loss = abs(sum(t["pnl_usd"] for t in losing_trades))
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

        daily_returns = [(equity_curve[i]["equity"] - equity_curve[i-1]["equity"]) / equity_curve[i-1]["equity"] for i in range(1, len(equity_curve))]
        sharpe_ratio = (float(np.mean(daily_returns)) / float(np.std(daily_returns)) * math.sqrt(252.0)) if len(daily_returns) > 5 and np.std(daily_returns) > 0 else 0.0
        downside_returns = [r for r in daily_returns if r < 0]
        sortino_ratio = (float(np.mean(daily_returns)) / float(np.std(downside_returns)) * math.sqrt(252.0)) if len(downside_returns) > 2 and np.std(downside_returns) > 0 else sharpe_ratio

        calmar_denom = max(max_drawdown * 100.0, 0.01)
        calmar_ratio = round(total_return_pct / calmar_denom, 2)

        avg_win_pct = (sum(t["pnl_pct"] for t in winning_trades) / len(winning_trades)) if winning_trades else 0.0
        avg_loss_pct = (sum(t["pnl_pct"] for t in losing_trades) / len(losing_trades)) if losing_trades else 0.0
        avg_win_usd = (gross_profit / len(winning_trades)) if winning_trades else 0.0
        avg_loss_usd = (gross_loss / len(losing_trades)) if losing_trades else 0.0

        return {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": sim_end_date.strftime("%Y-%m-%d"),
            "duration_days": len(all_dates),
            "strategy": "v7",
            "initial_capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_return_usd": round(total_return_usd, 2),
            "total_return_pct": round(total_return_pct, 2),
            "benchmark_return_pct": round(final_spy_pct, 2),
            "alpha_pct": round(total_return_pct - final_spy_pct, 2),
            "win_rate_pct": round(win_rate, 1),
            "total_trades": len(trade_log),
            "winning_trades": len(winning_trades),
            "losing_trades": len(losing_trades),
            "profit_factor": round(profit_factor, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "avg_win_usd": round(avg_win_usd, 2),
            "avg_loss_usd": round(avg_loss_usd, 2),
            "expectancy_usd": round((win_rate / 100.0 * avg_win_usd) - ((1.0 - win_rate / 100.0) * avg_loss_usd), 2),
            "sharpe_ratio": round(sharpe_ratio, 2),
            "sortino_ratio": round(sortino_ratio, 2),
            "max_drawdown_pct": round(max_drawdown * 100.0, 2),
            "calmar_ratio": calmar_ratio,
            "equity_curve": equity_curve,
            "trade_log": trade_log,
            "circuit_breaker_events": circuit_breaker_events,
        }


