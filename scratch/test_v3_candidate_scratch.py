"""
Scratch test for Unified Mega V3 Candidate
"""
import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

import math, random
from datetime import date, timedelta
import numpy as np
from trading.models import Stock, PriceData
from trading.services.historical_simulator import HistoricalSimulator

class MegaV3CandidateSimulator(HistoricalSimulator):
    def run_simulation(self, start_date: date, duration_days: int = 120, rebalance_interval_days: int = 5):
        all_dates = list(
            PriceData.objects.filter(date__gte=start_date)
            .values_list("date", flat=True)
            .distinct()
            .order_by("date")[:duration_days]
        )
        if not all_dates:
            raise ValueError(f"No price data found starting at {start_date}.")

        sim_end_date = all_dates[-1]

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
            stock_prices[sid][d] = {
                "close": float(row["close"]),
                "open": float(row["open_price"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "volume": int(row["volume"]),
            }

        spy_prices = stock_prices.get(spy_stock.id, {}) if spy_stock else {}
        spy_start_price = None
        for d in all_dates:
            if d in spy_prices:
                spy_start_price = spy_prices[d]["close"]
                break

        cash = self.initial_capital
        positions = {}
        trade_log = []
        equity_curve = []
        peak_equity = self.initial_capital
        max_drawdown = 0.0
        days_since_rebalance = rebalance_interval_days

        for current_date in all_dates:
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
                    market_regime = "STRONG_BULL" if market_is_strong_bull else ("CHOPPY_BULL" if market_is_bullish else "BEAR")
                    if len(spy_closes) >= 21:
                        spy_r1m = (spy_now - spy_closes[-21]) / spy_closes[-21]
                        if spy_now < spy_sma50 and spy_r1m < -0.03:
                            market_is_bullish = False
                            market_regime = "BEAR"
                    if len(spy_closes) >= 63:
                        spy_r3m = (spy_now - spy_closes[-63]) / spy_closes[-63]

            # STEP A: Manage Existing Positions (Exits)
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

                pnl_pct = (curr_close - pos["avg_price"]) / pos["avg_price"]
                peak_pnl_pct = (pos["peak_price"] - pos["avg_price"]) / pos["avg_price"]
                drawdown_from_peak = (pos["peak_price"] - curr_close) / pos["peak_price"] if pos["peak_price"] > 0 else 0.0

                stk_history = [(d, bar["close"], bar.get("high", bar["close"]), bar.get("low", bar["close"])) 
                               for d, bar in stock_prices.get(sid, {}).items() if d <= current_date]
                stk_history.sort(key=lambda x: x[0])
                
                atr_14 = curr_close * 0.05
                n_hist = len(stk_history)
                if n_hist >= 15:
                    trs = []
                    for i in range(-14, 0):
                        h, l, pc = stk_history[i][2], stk_history[i][3], stk_history[i-1][1]
                        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
                    atr_14 = sum(trs) / 14.0
                    
                atr_pct = atr_14 / curr_close

                # ATR Multiplier Clamping: max 3.5x, max trail 30%
                if pnl_pct >= 1.0: atr_mult = 3.5
                elif pnl_pct >= 0.30: atr_mult = 3.5
                elif pnl_pct >= 0.10: atr_mult = 3.0
                else: atr_mult = 2.5

                dynamic_trail_pct = min(0.30, max(0.04, atr_pct * atr_mult))
                
                stk_closes = [h[1] for h in stk_history]
                stk_r1m = (curr_close - stk_closes[-21]) / stk_closes[-21] if len(stk_closes) >= 21 and stk_closes[-21] > 0 else 0.0
                stk_sma20 = sum(stk_closes[-20:]) / 20.0 if len(stk_closes) >= 20 else curr_close

                # EXIT LOGIC WITH PRIORITY & RATCHET
                exited = False
                
                # 1. Hard Initial Stop Loss Floor (-6.0%)
                if pnl_pct <= -0.06:
                    stocks_to_exit.append((sid, f"Initial Stop Floor ({pnl_pct:+.2%})", curr_close))
                    exited = True
                
                # 2. Dynamic Profit-Lock Ratchet Stop (lock in >=60% of peak profit when peak return >=30%)
                elif peak_pnl_pct >= 0.30 and pnl_pct < (peak_pnl_pct * 0.60):
                    stocks_to_exit.append((sid, f"Profit-Lock Ratchet (Peak={peak_pnl_pct:+.2%}, PnL={pnl_pct:+.2%})", curr_close))
                    exited = True

                # 3. Dynamic Chandelier ATR Trailing Stop
                elif drawdown_from_peak >= dynamic_trail_pct:
                    stocks_to_exit.append((sid, f"ATR Trailing Stop ({pnl_pct:+.2%}, Trail={dynamic_trail_pct:.1%})", curr_close))
                    exited = True

                # 4. Bear Market Panic Exit
                elif not market_is_bullish and pnl_pct < -0.01 and stk_r1m < -0.05:
                    stocks_to_exit.append((sid, f"Bear Market Exit", curr_close))
                    exited = True

                # 5. Momentum Death
                elif pnl_pct < 0 and curr_close < stk_sma20 * 0.97 and stk_r1m < -0.03:
                    stocks_to_exit.append((sid, f"Momentum Death ({pnl_pct:+.2%})", curr_close))
                    exited = True

                positions_value += pos["shares"] * curr_close

            # Deduplicate exits (prevent collision bug)
            seen_sids = set()
            dedup_exits = []
            for item in stocks_to_exit:
                if item[0] not in seen_sids:
                    seen_sids.add(item[0])
                    dedup_exits.append(item)
            stocks_to_exit = dedup_exits

            # STEP B: Execute Sells
            for sid, exit_reason, exit_price in stocks_to_exit:
                if sid not in positions:
                    continue
                if self.slippage_mode:
                    exit_price = round(exit_price * (1.0 - random.uniform(0.001, 0.004)), 2)
                pos = positions.pop(sid)
                proceeds = pos["shares"] * exit_price
                cash += proceeds
                gain = proceeds - (pos["shares"] * pos["avg_price"])
                gain_pct = (exit_price - pos["avg_price"]) / pos["avg_price"]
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

            # STEP C: Scanner with Enhanced Scoring Engine V3
            days_since_rebalance += 1
            if days_since_rebalance >= rebalance_interval_days:
                days_since_rebalance = 0

                if market_is_bullish and len(positions) < self.max_positions and cash >= 500.0:
                    candidate_scores = []
                    
                    for sid, s in stock_map.items():
                        if sid in positions: continue
                        bars = stock_prices.get(sid, {})
                        history = [(d, bar) for d, bar in bars.items() if d <= current_date]
                        if len(history) < 30: continue

                        history.sort(key=lambda x: x[0])
                        closes = [h[1]["close"] for h in history]
                        volumes = [h[1]["volume"] for h in history]
                        highs = [h[1]["high"] for h in history]
                        
                        c_now = closes[-1]
                        n = len(closes)
                        
                        c_5d = closes[-5] if n >= 5 else closes[0]
                        c_10d = closes[-10] if n >= 10 else closes[0]
                        c_1m = closes[-21] if n >= 21 else closes[0]
                        c_2m = closes[-42] if n >= 42 else closes[0]
                        c_3m = closes[-63] if n >= 63 else closes[0]
                        c_6m = closes[-126] if n >= 126 else closes[0]
                        c_12m = closes[-252] if n >= 252 else closes[0]

                        r_5d = (c_now - c_5d) / c_5d if c_5d > 0 else 0.0
                        r_10d = (c_now - c_10d) / c_10d if c_10d > 0 else 0.0
                        r_1m = (c_now - c_1m) / c_1m if c_1m > 0 else 0.0
                        r_3m = (c_now - c_3m) / c_3m if c_3m > 0 else 0.0
                        r_6m = (c_now - c_6m) / c_6m if c_6m > 0 else 0.0
                        r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0
                        
                        sma_20 = sum(closes[-20:]) / 20.0 if n >= 20 else c_now
                        sma_50 = sum(closes[-50:]) / 50.0 if n >= 50 else sma_20
                        sma_50_prev = sum(closes[-70:-20]) / 50.0 if n >= 70 else sma_50

                        rsi = 50.0
                        if n >= 15:
                            diffs = [closes[i] - closes[i-1] for i in range(-14, 0)]
                            gains_list = [d for d in diffs if d > 0]
                            losses_list = [abs(d) for d in diffs if d < 0]
                            avg_g = sum(gains_list) / 14.0 if gains_list else 0.0001
                            avg_l = sum(losses_list) / 14.0 if losses_list else 0.0001
                            rsi = 100.0 - (100.0 / (1.0 + avg_g/avg_l))

                        atr_val = c_now * 0.05
                        if n >= 15:
                            trs = [max(highs[i] - history[i][1]["low"], abs(highs[i] - closes[i-1]), abs(history[i][1]["low"] - closes[i-1])) for i in range(-14, 0)]
                            atr_val = sum(trs) / 14.0

                        vol_now = volumes[-1] if volumes else 0
                        vol_20d_avg = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else vol_now
                        vol_ratio = vol_now / vol_20d_avg if vol_20d_avg > 0 else 1.0

                        high_20d = max(highs[-20:]) if len(highs) >= 20 else max(highs)
                        is_near_breakout = c_now >= high_20d * 0.98
                        is_breakout = c_now >= high_20d

                        # --- HARD FILTERS ---
                        if c_now < sma_50: continue
                        extension_atr = (c_now - sma_20) / atr_val if atr_val > 0 else 0.0
                        if rsi > 85.0 and extension_atr > 3.0: continue
                        elif rsi > 88.0: continue
                        if r_1m < -0.15: continue
                        if c_now < 1.0: continue
                        if sma_50 < sma_50_prev * 0.97 and r_6m < -0.05: continue

                        # --- COMPOSITE SCORING ENGINE V3 ---
                        # 1. Uncapped Momentum with 6M Alpha Horizon
                        m_6m = min(40.0, max(-10.0, r_6m * 50.0))
                        m_12_1m = min(30.0, max(-10.0, r_12_1m * 30.0))
                        m_3m = min(20.0, max(-10.0, r_3m * 40.0))
                        m_1m = min(10.0, max(-10.0, r_1m * 30.0))
                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)

                        # 2. Relative Strength vs SPY
                        rs_3m = r_3m - spy_r3m
                        rs_score = 100.0 if rs_3m > 0.40 else (75.0 if rs_3m > 0.20 else (50.0 if rs_3m > 0.05 else (30.0 if rs_3m > 0 else 0.0)))

                        # 3. Trend Alignment
                        trend_score = 0.0
                        if c_now > sma_20: trend_score += 35
                        if sma_20 > sma_50: trend_score += 35
                        if sma_50 >= sma_50_prev: trend_score += 15
                        if r_5d > 0: trend_score += 15

                        # 4. Directional Volume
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

                        # 5. Decoupled Timing
                        s_breakout = 95.0 if (is_breakout and vol_ratio > 1.2) else (80.0 if is_breakout else (60.0 if is_near_breakout else 0.0))
                        pct_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.02 <= pct_sma20 <= 0.02 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 60: s_pullback += 20.0

                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)

                        final_score = (
                            0.35 * mom_score +
                            0.15 * rs_score +
                            0.20 * trend_score +
                            0.15 * vol_score +
                            0.15 * timing_score
                        )

                        if market_is_strong_bull: final_score *= 1.15
                        if final_score < 25.0: continue

                        candidate_scores.append((sid, s.ticker, final_score, c_now, "MEGA V3"))

                    candidate_scores.sort(key=lambda x: x[2], reverse=True)

                    dynamic_margin = 3.0 if market_regime == "STRONG_BULL" else (2.0 if market_regime == "CHOPPY_BULL" else 1.0)
                    open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
                    total_equity = cash + open_pos_val
                    buying_power = (total_equity * dynamic_margin) - open_pos_val

                    # Equity-Proportional Compounding Sizing
                    current_max_cap = max(self.initial_capital, total_equity)

                    open_slots = self.max_positions - len(positions)
                    for sid, ticker, score, buy_price, strat_label in candidate_scores[:open_slots]:
                        if buying_power < 500.0: break
                        alloc = min(buying_power, current_max_cap)
                        if alloc < 500.0: break
                        shares = int(math.floor(alloc / buy_price))
                        if shares <= 0: continue
                        cost = shares * buy_price
                        cash -= cost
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

            # STEP D: SCALE INTO WINNERS
            dynamic_margin = 3.0 if market_regime == "STRONG_BULL" else (2.0 if market_regime == "CHOPPY_BULL" else 1.0)
            open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            total_equity = cash + open_pos_val
            buying_power = (total_equity * dynamic_margin) - open_pos_val
            if market_is_strong_bull and buying_power >= 2000.0:
                current_max_cap = max(self.initial_capital, total_equity)
                for sid, pos in list(positions.items()):
                    if pos["add_count"] >= 2: continue
                    pnl_pct = (pos["last_price"] - pos["avg_price"]) / pos["avg_price"]
                    if pnl_pct >= 0.08:
                        stk_bars = stock_prices.get(sid, {})
                        stk_hist = [(d, bar["close"]) for d, bar in stk_bars.items() if d <= current_date]
                        if len(stk_hist) >= 20:
                            stk_hist.sort(key=lambda x: x[0])
                            stk_cls = [h[1] for h in stk_hist]
                            stk_sma20 = sum(stk_cls[-20:]) / 20.0
                            if pos["last_price"] > stk_sma20:
                                add_amount = min(current_max_cap * 0.5, buying_power * 0.20)
                                if add_amount >= 500.0:
                                    add_shares = int(math.floor(add_amount / pos["last_price"]))
                                    if add_shares > 0:
                                        add_cost = add_shares * pos["last_price"]
                                        total_shares = pos["shares"] + add_shares
                                        pos["avg_price"] = ((pos["shares"] * pos["avg_price"]) + add_cost) / total_shares
                                        pos["shares"] = total_shares
                                        pos["add_count"] += 1
                                        cash -= add_cost
                                        buying_power -= add_cost

            open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            total_equity = cash + open_pos_val
            peak_equity = max(peak_equity, total_equity)
            dd = (peak_equity - total_equity) / peak_equity if peak_equity > 0 else 0.0
            max_drawdown = max(max_drawdown, dd)
            equity_curve.append({
                "date": current_date.strftime("%Y-%m-%d"),
                "equity": round(total_equity, 2),
            })

        final_equity = equity_curve[-1]["equity"] if equity_curve else self.initial_capital
        total_return_pct = ((final_equity - self.initial_capital) / self.initial_capital) * 100.0
        closed_trades = [t for t in trade_log if t["action"] == "SELL"]
        winning_trades = [t for t in closed_trades if t["is_win"]]
        win_rate = (len(winning_trades) / len(closed_trades) * 100.0) if closed_trades else 0.0

        return {
            "total_return_pct": round(total_return_pct, 2),
            "final_equity": round(final_equity, 2),
            "win_rate_pct": round(win_rate, 1),
            "max_drawdown_pct": round(max_drawdown * 100.0, 2),
            "total_trades": len(closed_trades),
        }

if __name__ == "__main__":
    all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
    test_starts = [all_dates[i] for i in range(50, len(all_dates) - 130, 20)]

    # The 14 exact dates evaluated in baseline:
    baseline_starts = [sd for sd in test_starts if sd not in [date(2024, 12, 17), date(2025, 1, 17), date(2025, 9, 9)]]

    print("Running Unified Mega V3 Candidate on the 14 baseline test periods...")
    results_14 = []
    for sd in baseline_starts:
        sim = MegaV3CandidateSimulator(
            initial_capital=100000.0,
            max_capital_per_stock=100000.0,
            stop_loss_pct=4.5,
            profit_target_pct=999.0,
            trailing_stop_pct=4.5,
            max_positions=10,
            strategy_type="mega",
            slippage_mode=False,
        )
        res = sim.run_simulation(start_date=sd, duration_days=120)
        results_14.append({"start": sd, "ret": res["total_return_pct"], "wr": res["win_rate_pct"], "dd": res["max_drawdown_pct"], "final": res["final_equity"]})
        print(f"  {sd} -> {res['total_return_pct']:+7.2f}% | Final: ${res['final_equity']:+10,.2f} | WR: {res['win_rate_pct']:.0f}% | DD: {res['max_drawdown_pct']:.1f}%")

    avg_ret_14 = sum(r["ret"] for r in results_14) / len(results_14)
    min_ret_14 = min(r["ret"] for r in results_14)
    avg_wr_14 = sum(r["wr"] for r in results_14) / len(results_14)
    avg_dd_14 = sum(r["dd"] for r in results_14) / len(results_14)

    print("\n" + "=" * 80)
    print(f"UNIFIED MEGA V3 (14 Baseline Periods Summary)")
    print(f"Avg Return:     {avg_ret_14:+.2f}%  (Target: > +124.59%)")
    print(f"Worst Period:   {min_ret_14:+.2f}%  (Target: > +30.57%)")
    print(f"Avg Win Rate:   {avg_wr_14:.1f}%")
    print(f"Avg Max DD:     {avg_dd_14:.1f}%")
    print("=" * 80)

    print("\nAlso testing all 17 periods (including previously errored dates)...")
    results_17 = []
    for sd in test_starts:
        try:
            sim = MegaV3CandidateSimulator(
                initial_capital=100000.0,
                max_capital_per_stock=100000.0,
                stop_loss_pct=4.5,
                profit_target_pct=999.0,
                trailing_stop_pct=4.5,
                max_positions=10,
                strategy_type="mega",
                slippage_mode=False,
            )
            res = sim.run_simulation(start_date=sd, duration_days=120)
            results_17.append({"start": sd, "ret": res["total_return_pct"]})
            print(f"  {sd} -> {res['total_return_pct']:+7.2f}%")
        except Exception as e:
            print(f"  Error on {sd}: {e}")
    avg_ret_17 = sum(r["ret"] for r in results_17) / len(results_17)
    print(f"All {len(results_17)}/17 completed! Avg Return: {avg_ret_17:+.2f}%, Worst: {min(r['ret'] for r in results_17):+.2f}%")
