import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import code_v3

# Let's test wider ATR mult (e.g. 4.0 at 10% gain) and Bear Market exit requiring spy_r1m < -0.03
old_snippet = """                # ==== SMART VOLATILITY EXITS (Chandelier Stop V3 Remediation) ====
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
                    stocks_to_exit.append((sid, f"Bear Market Exit", curr_close))"""

new_snippet = """                # ==== SMART VOLATILITY EXITS (Chandelier Stop V3 Remediation) ====
                if pnl_pct >= 0.50:
                    atr_mult = 5.0  # Big winners massive room
                elif pnl_pct >= 0.20:
                    atr_mult = 4.5  # Emerging winners wide room
                elif pnl_pct >= 0.05:
                    atr_mult = 3.5  # Standard runner room
                else:
                    atr_mult = 2.5  # Base stop

                dynamic_trail_pct = max(0.05, atr_pct * atr_mult)
                
                # Stock's own 1-month momentum
                stk_closes = [h[1] for h in stk_history]
                stk_r1m = (curr_close - stk_closes[-21]) / stk_closes[-21] if len(stk_closes) >= 21 and stk_closes[-21] > 0 else 0.0
                stk_sma20 = sum(stk_closes[-20:]) / 20.0 if len(stk_closes) >= 20 else curr_close
                
                # EXIT 1: Chandelier Trailing Stop
                if drawdown_from_peak >= dynamic_trail_pct:
                    stocks_to_exit.append((sid, f"ATR Trailing Stop ({pnl_pct:+.2%}, Trail={dynamic_trail_pct:.1%})", curr_close))
                    
                # EXIT 2: Bear market panic - if market in severe bear regime and stock is underwater
                elif market_regime == "BEAR" and pnl_pct < -0.03 and stk_r1m < -0.05:
                    stocks_to_exit.append((sid, f"Bear Market Exit", curr_close))"""

test_code = code_v3.replace(old_snippet, new_snippet)
scope = {}
exec(test_code, scope)
WiderSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
results = []
for sd in test_starts:
    try:
        sim = WiderSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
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
