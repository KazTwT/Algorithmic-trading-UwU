import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import code_v3

# Let's fix macro regime logic so Bear market genuinely requires SPY < 50-SMA AND falling:
old_macro = """                    market_is_bullish = spy_now >= spy_sma50
                    market_is_strong_bull = spy_now >= spy_sma20 and spy_now >= spy_sma50
                    
                    if market_is_strong_bull:
                        market_regime = "STRONG_BULL"
                    elif market_is_bullish:
                        market_regime = "CHOPPY_BULL"
                    else:
                        market_regime = "BEAR"
                    
                    # Bear market: SPY below 50-SMA AND falling
                    if len(spy_closes) >= 21:
                        spy_r1m = (spy_now - spy_closes[-21]) / spy_closes[-21]
                        if spy_now < spy_sma50 and spy_r1m < -0.03:
                            market_is_bullish = False
                            market_regime = "BEAR\""""

new_macro = """                    spy_r1m = (spy_now - spy_closes[-21]) / spy_closes[-21] if len(spy_closes) >= 21 else 0.0
                    market_is_strong_bull = spy_now >= spy_sma20 and spy_now >= spy_sma50
                    # Bear market: SPY below 50-SMA AND falling (< -3% over 1 month)
                    market_is_bear = (spy_now < spy_sma50) and (spy_r1m < -0.03)
                    market_is_bullish = not market_is_bear
                    
                    if market_is_strong_bull:
                        market_regime = "STRONG_BULL"
                    elif market_is_bullish:
                        market_regime = "CHOPPY_BULL"
                    else:
                        market_regime = "BEAR\""""

test_code = code_v3.replace(old_macro, new_macro)
scope = {}
exec(test_code, scope)
TestSim = scope["HistoricalSimulator"]

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"{'Date':<12} | {'Return':<10} | {'Final Equity':<15} | {'WR':<6} | {'DD':<6}")
print("-" * 60)
results = []
for sd in test_starts:
    try:
        sim = TestSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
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
