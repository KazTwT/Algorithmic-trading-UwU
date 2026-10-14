import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock
from scratch.test_remediation import RemediationSim

sim = RemediationSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
res0 = sim.run_simulation(date(2024, 12, 17), 120)
print(f"2024-12-17: Final equity = {res0['final_equity']}, Return = {res0['total_return_pct']}%")
for t in res0["trade_log"]:
    print("  ", t)

res1 = sim.run_simulation(date(2025, 1, 17), 120)
print(f"\n2025-01-17: Final equity = {res1['final_equity']}, Return = {res1['total_return_pct']}%")
for t in res1["trade_log"]:
    print("  ", t)
