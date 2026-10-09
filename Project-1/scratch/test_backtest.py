import os
import sys
import django
import datetime

sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from trading.services.historical_simulator import HistoricalSimulator
from trading.models import Stock

spy = Stock.objects.filter(ticker="SPY").first()
if spy and not spy.is_active:
    spy.is_active = True
    spy.save(update_fields=['is_active'])

dates = [
    datetime.date(2025, 2, 10),
    datetime.date(2025, 3, 17),
    datetime.date(2025, 5, 5),
    datetime.date(2025, 6, 20),
    datetime.date(2025, 8, 1),
    datetime.date(2025, 9, 15),
    datetime.date(2025, 11, 3),
    datetime.date(2025, 12, 15),
    datetime.date(2026, 2, 2),
    datetime.date(2026, 4, 1),
]

print("=== TEST DIFFERENT TRAILING STOPS ===")
for trail_thresh in [0.03, 0.05, 0.08]:
    total_ret = 0
    print(f"\n--- Trailing Stop Activation: {trail_thresh:+.0%} ---")
    for d in [datetime.date(2025, 2, 10), datetime.date(2025, 5, 5), datetime.date(2025, 8, 1), datetime.date(2025, 11, 3), datetime.date(2026, 2, 2)]:
        sim = HistoricalSimulator(initial_capital=100000, max_capital_per_stock=5000, strategy_type='ensemble', trailing_stop_pct=3.5)
        # Override trail threshold
        sim.trail_activation_pct = trail_thresh
        res = sim.run_simulation(d, 60)
        print(f"{d} | Ret%: {res['total_return_pct']:+.2f}% | WinRate: {res['win_rate_pct']:.1f}% | Trades: {res['total_trades']}")

