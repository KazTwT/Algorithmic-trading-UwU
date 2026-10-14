import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import code_v3

# Let's adjust momentum lookback scaling when n < 126 or n < 252
old_mom = """                        # 1. MOMENTUM SCORE (35% weight) - Uncapped Multi-Horizon with 6M
                        m_6m = min(40.0, max(-10.0, r_6m * 50.0))
                        m_12_1m = min(30.0, max(-10.0, r_12_1m * 30.0))
                        m_3m = min(20.0, max(-10.0, r_3m * 40.0))
                        m_1m = min(10.0, max(-10.0, r_1m * 30.0))
                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)"""

new_mom = """                        # 1. MOMENTUM SCORE (35% weight) - Uncapped Multi-Horizon with Horizon Scaling
                        # Scale factor if history is shorter than full horizon to prevent triple-counting short moves
                        scale_6m = min(1.0, n / 126.0) if n > 0 else 1.0
                        scale_12m = min(1.0, max(0.0, (n - 21) / 231.0)) if n > 21 else 0.0
                        scale_3m = min(1.0, n / 63.0) if n > 0 else 1.0

                        m_6m = min(40.0, max(-10.0, r_6m * scale_6m * 50.0))
                        m_12_1m = min(30.0, max(-10.0, r_12_1m * scale_12m * 30.0))
                        m_3m = min(20.0, max(-10.0, r_3m * scale_3m * 40.0))
                        m_1m = min(10.0, max(-10.0, r_1m * 30.0))
                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)"""

test_code = code_v3.replace(old_mom, new_mom)
scope = {}
exec(test_code, scope)
ScaleSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
results = []
for sd in test_starts:
    try:
        sim = ScaleSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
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
