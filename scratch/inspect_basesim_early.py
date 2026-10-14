import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData

with open(r"trading/services/historical_simulator.py.bak") as f:
    base_code = f.read()

base_code_fixed = base_code.replace("pos = positions.pop(sid)", "if sid not in positions: continue\n                pos = positions.pop(sid)")
scope = {}
exec(base_code_fixed, scope)
BaseSim = scope["HistoricalSimulator"]

for d in [date(2024, 12, 17), date(2025, 1, 17)]:
    sim = BaseSim(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, "mega", False)
    res = sim.run_simulation(d, 120)
    print(f"\n=== BaseSim Trades for {d} (Total return: {res['total_return_pct']:+.2f}%) ===")
    for t in res["trade_log"]:
        print(f"  {t['ticker']} buy={t['entry_date']} exit={t['exit_date']} pnl={t['pnl_pct']}% reason={t['reason']}")
