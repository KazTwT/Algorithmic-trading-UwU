import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import code_v3

# Let's test synchronizing historical_simulator.py with momentum_calculator.py:
# 1. is_rolling_over filter: if c_now < sma_20 and r_1m < -0.02: continue
# 2. overbought dampener: if r_1m > 0.25: mom_score *= 0.85
# 3. vol_ratio confirmation on breakouts

sync_filters = """                        # HARD FILTERS (must pass ALL)
                        if c_now < sma_50:
                            continue  # Below 50-day = downtrend, skip
                        
                        if rsi > 80.0:
                            continue  # Overbought exhaustion filter
                        if r_1m < -0.15:
                            continue  # Crashing stock, falling knife
                        if c_now < 1.0:
                            continue  # Sub-$1 Penny stock filter
                        if sma_50 < sma_50_prev * 0.97 and r_6m < -0.05:
                            continue  # Declining 50-SMA and negative 6M
                        
                        # Rolling over filter (synchronized with momentum_calculator.py)
                        if c_now < sma_20 and r_1m < -0.02:
                            continue"""

test_code = code_v3.replace("""                        # HARD FILTERS (must pass ALL)
                        if c_now < sma_50:
                            continue  # Below 50-day = downtrend, skip
                        
                        if rsi > 80.0:
                            continue  # Overbought exhaustion filter
                        if r_1m < -0.15:
                            continue  # Crashing stock, falling knife
                        if c_now < 1.0:
                            continue  # Sub-$1 Penny stock filter
                        if sma_50 < sma_50_prev * 0.97 and r_6m < -0.05:
                            continue  # Declining 50-SMA and negative 6M""", sync_filters)

# Also apply overbought dampener if r_1m > 0.25
test_code = test_code.replace("""                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)""", """                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)
                        if r_1m > 0.25:
                            mom_score *= 0.85  # Overbought dampener (synchronized with momentum_calculator.py)""")

scope = {}
exec(test_code, scope)
SyncSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
results = []
for sd in test_starts:
    try:
        sim = SyncSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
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
