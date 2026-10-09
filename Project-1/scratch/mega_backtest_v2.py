"""
MEGA STRATEGY BACKTEST
Goal: >100% return in 120 days.
"""
import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date, timedelta
from trading.services.historical_simulator import HistoricalSimulator
from trading.models import PriceData

# Get available date range
all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
print(f"Total trading days in DB: {len(all_dates)}")

# Start dates to test 120-day returns
test_starts = []
for i in range(50, len(all_dates) - 130, 20):
    test_starts.append(all_dates[i])

print(f"\nTesting {len(test_starts)} start dates for 120-day duration.")

# We just run the MEGA strategy.
dur = 120

results = []
for sd in test_starts:
    try:
        sim = HistoricalSimulator(
            initial_capital=100000.0,
            max_capital_per_stock=100000.0, # Will be overridden by sizing logic anyway
            stop_loss_pct=4.5,
            profit_target_pct=999.0, # Let winners run
            trailing_stop_pct=4.5,
            max_positions=10,
            strategy_type="mega",
            slippage_mode=False,
        )
        res = sim.run_simulation(start_date=sd, duration_days=dur)
        results.append({
            "start": sd,
            "ret": res["total_return_pct"],
            "wr": res["win_rate_pct"],
            "trades": res["total_trades"],
            "dd": res["max_drawdown_pct"],
            "alpha": res["alpha_pct"],
            "final_equity": res["final_equity"],
        })
        print(f"  {sd} -> {res['total_return_pct']:+7.2f}% | Final: ${res['final_equity']:+10,.2f} | WR: {res['win_rate_pct']:.0f}% | DD: {res['max_drawdown_pct']:.1f}%")
    except Exception as e:
        print(f"Error on {sd}: {e}")

if results:
    avg_ret = sum(r["ret"] for r in results) / len(results)
    avg_wr = sum(r["wr"] for r in results) / len(results)
    avg_dd = sum(r["dd"] for r in results) / len(results)
    
    positive_results = [r for r in results if r["ret"] > 0]
    positive_pct = len(positive_results) / len(results) * 100
    
    doubles = [r for r in results if r["ret"] >= 100]
    doubles_pct = len(doubles) / len(results) * 100

    print("\n" + "=" * 80)
    print(f"MEGA STRATEGY SUMMARY ({len(results)} tests)")
    print(f"Avg Return:     {avg_ret:+.2f}%")
    print(f"Avg Win Rate:   {avg_wr:.1f}%")
    print(f"Avg Max DD:     {avg_dd:.1f}%")
    print(f"Profitable:     {positive_pct:.0f}%")
    print(f">100% Returns:  {doubles_pct:.0f}%")
    print("=" * 80)
