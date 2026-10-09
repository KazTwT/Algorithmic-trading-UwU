import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import Stock, PriceData

mxl = Stock.objects.filter(ticker="MXL").first()
p_data = list(PriceData.objects.filter(stock=mxl, date__gte=date(2025, 1, 1), date__lte=date(2025, 2, 1)).order_by("date").values("date", "close", "high", "low", "volume"))
for p in p_data:
    print(f"{p['date']} | close: {p['close']} | high: {p['high']} | low: {p['low']} | vol: {p['volume']}")
