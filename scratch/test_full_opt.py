import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import code_v3

# Replace in code_v3:
# 1. is_breakout with c_now >= sma_20
# 2. rolling over hard filter
# 3. new entry timing logic

old_section = """                        # 20-day high breakout detection
                        high_20d = max(highs[-20:]) if len(highs) >= 20 else max(highs)
                        is_near_breakout = c_now >= high_20d * 0.98
                        is_breakout = c_now >= high_20d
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
                        
                        if rsi > 80.0:
                            continue"""

new_section = """                        # 20-day high breakout detection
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
                        
                        if rsi > 80.0:
                            continue"""

old_timing = """                        # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback
                        s_breakout = 95.0 if (is_breakout and vol_ratio > 1.2) else (80.0 if is_breakout else (60.0 if is_near_breakout else 0.0))
                        pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.02 <= pct_from_sma20 <= 0.02 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 60: s_pullback += 20.0
                        
                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)"""

new_timing = """                        # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback with Volume Confirmation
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
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)"""

mod_code = code_v3.replace(old_section, new_section).replace(old_timing, new_timing)
scope = {}
exec(mod_code, scope)
FullSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

results = []
print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
for sd in test_starts:
    try:
        sim = FullSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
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
