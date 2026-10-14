import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock
from scratch.test_remediation import RemediationSim

# Let's see what happens to PLTR on 2024-12-17
# Let's test different exit conditions on 2024-12-17
pltr = Stock.objects.filter(ticker="PLTR").first()
p_pltr = list(PriceData.objects.filter(stock=pltr, date__gte=date(2024, 12, 17), date__lte=date(2025, 4, 1)).order_by("date").values("date", "close", "high", "low"))
print(f"PLTR start price on {p_pltr[0]['date']}: {p_pltr[0]['close']}")
for p in p_pltr[:25]:
    pnl = (float(p['close']) - float(p_pltr[0]['close'])) / float(p_pltr[0]['close'])
    print(f"{p['date']} | close: {p['close']} | pnl: {pnl:+6.2%}")
