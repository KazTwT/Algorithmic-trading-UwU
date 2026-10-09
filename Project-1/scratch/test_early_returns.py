import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock

# Let's test what stocks would be chosen on 2024-12-17 and 2025-01-17 if we scale returns or filter out overextended stocks
# Let's see what stocks existed on 2024-12-17
d = date(2024, 12, 17)
# On 2024-12-17, who was the leader? PLTR!
# And what did PLTR do from 2024-12-17 for 120 days?
pltr = Stock.objects.filter(ticker="PLTR").first()
p_pltr = list(PriceData.objects.filter(stock=pltr, date__gte=d).order_by("date")[:120].values_list("date", "close"))
ret_pltr = (p_pltr[-1][1] - p_pltr[0][1]) / p_pltr[0][1]
print(f"PLTR 120-day return from 2024-12-17: {ret_pltr:+.2%}")

# And what did other top stocks do from 2024-12-17?
stocks = Stock.objects.filter(is_active=True).exclude(ticker="SPY")
best_forward = []
for s in stocks:
    prices = list(PriceData.objects.filter(stock=s, date__gte=d).order_by("date")[:120].values_list("date", "close"))
    if len(prices) >= 120:
        ret = (prices[-1][1] - prices[0][1]) / prices[0][1]
        best_forward.append((s.ticker, ret))
best_forward.sort(key=lambda x: x[1], reverse=True)
print("Top 5 120-day forward performers from 2024-12-17:")
for t, r in best_forward[:5]:
    print(f"  {t}: {r:+.2%}")
