import os
import sys
import pathlib

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from scratch.test_v6_experiment import load_data, run_v6_backtest

dates, sm, sp, spy = load_data()

print("=" * 110)
print(f"{'Config':<40} | {'Return':<9} | {'WinRate':<8} | {'PF':<6} | {'MaxDD':<7} | {'AvgPos':<7} | {'Trades':<6}")
print("=" * 110)

for interval in [2, 3, 5]:
    for stop_min, stop_max in [(0.05, 0.085), (0.06, 0.085), (0.065, 0.085)]:
        res = run_v6_backtest(
            dates, sm, sp, spy,
            start_date=dates[-252],
            duration_days=252,
            target_positions=15,
            min_atr_stop_pct=stop_min,
            max_atr_stop_pct=stop_max,
            scan_interval=interval
        )
        cfg = f"Scan={interval}d, Stop=[{stop_min*100:.1f}%, {stop_max*100:.1f}%]"
        print(f"{cfg:<40} | {res['total_return_pct']:+7.2f}% | {res['win_rate_pct']:6.1f}% | {res['profit_factor']:5.2f} | {res['max_drawdown_pct']:5.2f}% | {res['avg_positions']:5.1f}   | {res['total_trades']:5d}")
print("=" * 110)
