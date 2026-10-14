import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock
from scratch.test_remediation import RemediationSim

# Let's inspect what happened between 2025-02-20 and end of 120 days for 2024-12-17
# Why didn't it enter a new position?
sim = RemediationSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)

# Let's see the equity curve and open positions
res0 = sim.run_simulation(date(2024, 12, 17), 120)
print(f"End date: {res0['end_date']}")
print(f"Total days: {res0['duration_days']}")
eq = res0['equity_curve']
print("Equity on 2025-02-20:", [e for e in eq if e['date'] == '2025-02-20'])
print("Equity on last 5 days:")
for e in eq[-5:]:
    print("  ", e)
