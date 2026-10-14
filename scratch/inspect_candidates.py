import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import Stock, PriceData

# Check all active stocks and their price histories around 2024-12-17 and 2025-01-17
stocks = Stock.objects.filter(is_active=True).exclude(ticker="SPY")
print(f"Total active stocks: {stocks.count()}")
d = date(2025, 1, 17)
for s in stocks:
    cnt = PriceData.objects.filter(stock=s, date__lte=d).count()
    if cnt < 50:
        continue
    # Let's see price change over prior 50 days
    prices = list(PriceData.objects.filter(stock=s, date__lte=d).order_by("date").values_list("date", "close"))
    r = (prices[-1][1] - prices[0][1]) / prices[0][1]
    # Also check what return they had over the NEXT 120 days
    forward = list(PriceData.objects.filter(stock=s, date__gte=d).order_by("date")[:120].values_list("date", "close"))
    f_ret = (forward[-1][1] - forward[0][1]) / forward[0][1] if forward else 0
    print(f"{s.ticker:6} | history bars: {cnt:3} | past return: {r:+6.1%} | forward 120d return: {f_ret:+6.1%}")
