import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData
from scratch.test_remediation import RemediationSim

for d in [date(2024, 12, 17), date(2025, 1, 17)]:
    sim = RemediationSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
    res = sim.run_simulation(d, 120)
    print(f"\n=== Trades for {d} (Total return: {res['total_return_pct']:+.2f}%) ===")
    for t in res["trade_log"]:
        print(f"  {t['ticker']} buy={t['entry_date']} exit={t['exit_date']} pnl={t['pnl_pct']}% reason={t['reason']}")
