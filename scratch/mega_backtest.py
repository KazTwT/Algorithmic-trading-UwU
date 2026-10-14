"""
MEGA BACKTEST: Tests every strategy across many historical dates to find real performance.
Goal: 100% return in ~120 trading days (6 months).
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
print(f"Date range: {all_dates[0]} to {all_dates[-1]}")

# Pick test start dates spread across the range
# Need at least 60 days warmup + 120 days forward
test_starts = []
for i in range(80, len(all_dates) - 130, 30):  # every ~30 trading days
    test_starts.append(all_dates[i])

print(f"\nTesting {len(test_starts)} start dates")
print("=" * 120)

strategies = ["ensemble", "dip_buyer", "trend_leader"]
durations = [60, 120]
configs = [
    # (name, max_cap, stop_loss, profit_target, trailing_stop, max_positions)
    ("Default",       5000, 4.5, 12.0, 3.5, 10),
    ("Aggressive",   10000, 6.0, 20.0, 5.0, 8),
    ("Concentrated", 15000, 5.0, 25.0, 4.0, 6),
    ("YoloConc",     25000, 7.0, 30.0, 5.0, 4),
    ("WideBig",      12000, 5.5, 18.0, 4.5, 12),
]

best_overall = {"config": None, "strat": None, "avg_ret": -999}

for config_name, max_cap, sl, pt, ts, max_pos in configs:
    for strat in strategies:
        for dur in durations:
            results = []
            for sd in test_starts:
                try:
                    sim = HistoricalSimulator(
                        initial_capital=100000.0,
                        max_capital_per_stock=max_cap,
                        stop_loss_pct=sl,
                        profit_target_pct=pt,
                        trailing_stop_pct=ts,
                        max_positions=max_pos,
                        strategy_type=strat,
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
                    })
                except Exception as e:
                    pass

            if not results:
                continue

            avg_ret = sum(r["ret"] for r in results) / len(results)
            avg_wr = sum(r["wr"] for r in results) / len(results)
            avg_dd = sum(r["dd"] for r in results) / len(results)
            avg_alpha = sum(r["alpha"] for r in results) / len(results)
            min_ret = min(r["ret"] for r in results)
            max_ret = max(r["ret"] for r in results)
            positive_pct = sum(1 for r in results if r["ret"] > 0) / len(results) * 100

            if avg_ret > best_overall["avg_ret"]:
                best_overall = {"config": config_name, "strat": strat, "dur": dur, "avg_ret": avg_ret, "max_ret": max_ret, "min_ret": min_ret, "positive_pct": positive_pct}

            print(f"[{config_name:12s}] {strat:14s} {dur:3d}d | AvgRet: {avg_ret:+7.2f}% | WinRate: {avg_wr:.1f}% | MaxDD: {avg_dd:.1f}% | Alpha: {avg_alpha:+.1f}% | Min/Max: {min_ret:+.1f}/{max_ret:+.1f}% | Positive: {positive_pct:.0f}% ({len(results)} tests)")

print("\n" + "=" * 120)
print(f"BEST OVERALL: {best_overall}")
print("=" * 120)

# Now test per-date breakdown for the best config
print(f"\n--- Detailed per-date for BEST ({best_overall['config']}, {best_overall['strat']}, {best_overall.get('dur',120)}d) ---")
cfg = None
for c in configs:
    if c[0] == best_overall["config"]:
        cfg = c
        break

if cfg:
    for sd in test_starts:
        try:
            sim = HistoricalSimulator(
                initial_capital=100000.0,
                max_capital_per_stock=cfg[1],
                stop_loss_pct=cfg[2],
                profit_target_pct=cfg[3],
                trailing_stop_pct=cfg[4],
                max_positions=cfg[5],
                strategy_type=best_overall["strat"],
            )
            res = sim.run_simulation(start_date=sd, duration_days=best_overall.get("dur", 120))
            print(f"  {sd} -> {res['total_return_pct']:+7.2f}% | ${res['total_return_usd']:+10,.2f} | WR: {res['win_rate_pct']:.0f}% | Trades: {res['total_trades']:2d} | DD: {res['max_drawdown_pct']:.1f}% | Alpha: {res['alpha_pct']:+.1f}%")
        except:
            pass
