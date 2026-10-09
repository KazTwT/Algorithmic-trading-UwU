import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import Stock, PriceData

# Check ORKA and LITE on 2025-11-11
d = date(2025, 11, 11)
orka = Stock.objects.filter(ticker="ORKA").first()
lite = Stock.objects.filter(ticker="LITE").first()

p_orka = list(PriceData.objects.filter(stock=orka, date__lte=d).order_by("date").values("date", "close", "high", "low", "volume"))
p_lite = list(PriceData.objects.filter(stock=lite, date__lte=d).order_by("date").values("date", "close", "high", "low", "volume"))

print(f"ORKA on {d}: close={p_orka[-1]['close']}, 20-high={max(p['high'] for p in p_orka[-20:])}")
print(f"LITE on {d}: close={p_lite[-1]['close']}, 20-high={max(p['high'] for p in p_lite[-20:])}")
