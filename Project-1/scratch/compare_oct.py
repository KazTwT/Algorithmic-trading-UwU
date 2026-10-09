import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import RemediationSim
from scratch.test_timing import TimingSim

d = date(2025, 10, 7)
r_sim = RemediationSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
res_r = r_sim.run_simulation(d, 120)
print(f"RemediationSim on {d}: {res_r['total_return_pct']:+.2f}%")
for t in res_r['trade_log']:
    print(f"  {t['ticker']} buy={t['entry_date']} exit={t['exit_date']} pnl={t['pnl_pct']}% reason={t['reason']}")

t_sim = TimingSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
res_t = t_sim.run_simulation(d, 120)
print(f"\nTimingSim on {d}: {res_t['total_return_pct']:+.2f}%")
for t in res_t['trade_log']:
    print(f"  {t['ticker']} buy={t['entry_date']} exit={t['exit_date']} pnl={t['pnl_pct']}% reason={t['reason']}")
