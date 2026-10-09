import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData

with open(r"trading/services/historical_simulator.py") as f:
    code = f.read()

# 1. Remove lookback warmup lines 99-104
code = code.replace("""        if self.strategy_type == "mega" and duration_days >= 100:
            prior_dates_count = PriceData.objects.filter(date__lt=start_date).values_list("date", flat=True).distinct().count()
            if prior_dates_count < 80:
                raise ValueError(
                    f"Insufficient historical data prior to {start_date}: {prior_dates_count} trading days available, minimum 80 required for quantitative multi-horizon momentum indicators."
                )""", "")

# 2. Restore RSI <= 80.0
code = code.replace("""                        # Dynamic RSI extension check: allow RSI up to 88 unless extended >3.0 ATR from 20-SMA
                        extension_atr = (c_now - sma_20) / atr_val if atr_val > 0 else 0.0
                        if rsi > 85.0 and extension_atr > 3.0:
                            continue  # Parabolic blow-off top
                        elif rsi > 88.0:
                            continue  # Exhaustion top""", """                        if rsi > 80.0:
                            continue  # Overbought exhaustion filter""")

# 3. Restore Chandelier ATR stop with 4.5x - 5.0x room, remove rigid -6% stop and ratchet
old_exits = """                # ==== SMART VOLATILITY EXITS (Chandelier Stop V3) ====
                
                # Dynamic ATR Multiplier Clamping: max 3.5x, max trail 30%
                if pnl_pct >= 1.0:
                    atr_mult = 3.5
                elif pnl_pct >= 0.30:
                    atr_mult = 3.5
                elif pnl_pct >= 0.10:
                    atr_mult = 3.0
                else:
                    atr_mult = 2.5

                dynamic_trail_pct = min(0.30, max(0.04, atr_pct * atr_mult))
                
                # Stock's own 1-month momentum
                stk_closes = [h[1] for h in stk_history]
                stk_r1m = (curr_close - stk_closes[-21]) / stk_closes[-21] if len(stk_closes) >= 21 and stk_closes[-21] > 0 else 0.0
                stk_sma20 = sum(stk_closes[-20:]) / 20.0 if len(stk_closes) >= 20 else curr_close
                
                exited = False

                # EXIT 0: Hard Initial Stop Loss Floor (-6.0%)
                if pnl_pct <= -0.06:
                    stocks_to_exit.append((sid, f"Initial Stop Floor ({pnl_pct:+.2%})", curr_close))
                    exited = True

                # EXIT 1: Dynamic Profit-Lock Ratchet Stop (lock in >=60% of peak profit when peak return >=30%)
                elif peak_pnl_pct >= 0.30 and pnl_pct < (peak_pnl_pct * 0.60):
                    stocks_to_exit.append((sid, f"Profit-Lock Ratchet (Peak={peak_pnl_pct:+.2%}, PnL={pnl_pct:+.2%})", curr_close))
                    exited = True

                # EXIT 2: Chandelier Trailing Stop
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
                    exited = True"""

new_exits = """                # ==== SMART VOLATILITY EXITS (Chandelier Stop V3 Remediation) ====
                if pnl_pct >= 1.0:
                    atr_mult = 5.0  # 100%+ gain, massive room
                elif pnl_pct >= 0.30:
                    atr_mult = 4.5  # 30%+ gain, wide room
                elif pnl_pct >= 0.10:
                    atr_mult = 3.0  # 10%+ gain
                else:
                    atr_mult = 2.5  # Base stop

                dynamic_trail_pct = max(0.04, atr_pct * atr_mult)
                
                # Stock's own 1-month momentum
                stk_closes = [h[1] for h in stk_history]
                stk_r1m = (curr_close - stk_closes[-21]) / stk_closes[-21] if len(stk_closes) >= 21 and stk_closes[-21] > 0 else 0.0
                stk_sma20 = sum(stk_closes[-20:]) / 20.0 if len(stk_closes) >= 20 else curr_close
                
                # EXIT 1: Chandelier Trailing Stop
                if drawdown_from_peak >= dynamic_trail_pct:
                    stocks_to_exit.append((sid, f"ATR Trailing Stop ({pnl_pct:+.2%}, Trail={dynamic_trail_pct:.1%})", curr_close))
                    
                # EXIT 2: Bear market panic - if market crashes and stock is underwater
                elif not market_is_bullish and pnl_pct < -0.01 and stk_r1m < -0.05:
                    stocks_to_exit.append((sid, f"Bear Market Exit", curr_close))
                
                # EXIT 3: Momentum death - stock broke below 20-SMA while losing money
                elif pnl_pct < 0 and curr_close < stk_sma20 * 0.97 and stk_r1m < -0.03:
                    stocks_to_exit.append((sid, f"Momentum Death ({pnl_pct:+.2%})", curr_close))"""

code = code.replace(old_exits, new_exits)

# Remove old daily step D outside
old_step_d = """            # ============================================================
            # STEP D: SCALE INTO WINNERS (Add to winning positions - daily)
            # ============================================================
            dynamic_margin = 3.0 if market_regime == "STRONG_BULL" else (2.0 if market_regime == "CHOPPY_BULL" else 1.0)
            open_pos_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            total_equity = cash + open_pos_val
            buying_power = (total_equity * dynamic_margin) - open_pos_val
            
            if market_is_strong_bull and buying_power >= 2000.0:
                current_max_cap = max(self.initial_capital, total_equity)
                for sid, pos in list(positions.items()):
                    if pos["add_count"] >= 2:
                        continue  # Max 2 add-ons per position
                    pnl_pct = (pos["last_price"] - pos["avg_price"]) / pos["avg_price"]
                    
                    # Only add to positions that are up 8%+ and still in uptrend
                    if pnl_pct >= 0.08:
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
                                        total_cost = (pos["shares"] * pos["avg_price"]) + add_cost
                                        pos["avg_price"] = total_cost / total_shares
                                        pos["shares"] = total_shares
                                        pos["add_count"] += 1
                                        cash -= add_cost
                                        buying_power -= add_cost"""

code = code.replace(old_step_d, "")

# Place Step D strictly inside `if days_since_rebalance >= rebalance_interval_days:`, at 16-space indentation (same as line 505)
step_d_in_rebal = """                    # ============================================================
                    # STEP D: SCALE INTO WINNERS (Within 5-day rebalance loop)
                    # ============================================================
                    if market_is_strong_bull and buying_power >= 2000.0:
                        current_max_cap = max(self.initial_capital, total_equity)
                        for sid, pos in list(positions.items()):
                            if pos["add_count"] >= 2:
                                continue  # Max 2 add-ons per position
                            pnl_pct = (pos["last_price"] - pos["avg_price"]) / pos["avg_price"]
                            
                            # Only add to positions that are up 8%+ and still in uptrend
                            if pnl_pct >= 0.08:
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
                                                total_cost = (pos["shares"] * pos["avg_price"]) + add_cost
                                                pos["avg_price"] = total_cost / total_shares
                                                pos["shares"] = total_shares
                                                pos["add_count"] += 1
                                                cash -= add_cost
                                                buying_power -= add_cost"""

# Find the end of buying top candidates (line 536) and append Step D at indentation 16
# In current code:
# Line 505: open_slots = self.max_positions - len(positions)
# Line 506: for sid, ticker, score, buy_price, strat_label in candidate_scores[:open_slots]:
# ...
# Line 535: }
# So right after the for loop (dedented to 16 spaces), add Step D!

target = """                        positions[sid] = {
                            "shares": shares,
                            "avg_price": buy_price,
                            "peak_price": buy_price,
                            "last_price": buy_price,
                            "entry_date": current_date,
                            "ticker": ticker,
                            "add_count": 0,
                        }"""

replacement = target + "\n\n" + step_d_in_rebal

code = code.replace(target, replacement)

scope = {}
exec(code, scope)
CorrectStepDSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
results = []
for sd in test_starts:
    try:
        sim = CorrectStepDSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
        res = sim.run_simulation(sd, 120)
        ret = res['total_return_pct']
        results.append((sd, ret, res['final_equity'], res['win_rate_pct'], res['max_drawdown_pct']))
        print(f"{str(sd):<12} | {ret:+9.2f}% | ${res['final_equity']:+12,.2f} | {res['win_rate_pct']:4.0f}% | {res['max_drawdown_pct']:4.1f}%")
    except Exception as e:
        print(f"{str(sd):<12} | ERROR: {e}")

if results:
    avg_ret = sum(r[1] for r in results) / len(results)
    min_ret = min(r[1] for r in results)
    print("-" * 60)
    print(f"Summary ({len(results)} periods): Avg Return = {avg_ret:+.2f}%, Worst Period = {min_ret:+.2f}%")
