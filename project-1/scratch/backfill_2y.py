"""One-off: extend price history to ~2 years for the 50-stock universe + SPY (benchmark only).
Respects Massive's 5 calls/min via MassiveAPIClient._rate_limit. Only fetches the missing older range."""
import os, sys, django
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

from datetime import date, timedelta
from decimal import Decimal
from django.db.models import Min
from trading.models import Stock, PriceData
from trading.services.massive_client import get_massive_client

client = get_massive_client()
target_start = date.today() - timedelta(days=730)

# SPY is stored inactive so it is never ranked or traded; it is only a backtest benchmark.
spy, _ = Stock.objects.get_or_create(ticker="SPY", defaults={"name": "SPDR S&P 500 ETF", "sector": "ETF", "is_active": False})

stocks = list(Stock.objects.filter(is_active=True).order_by("ticker")) + [spy]
for i, s in enumerate(stocks, 1):
    earliest = s.price_data.aggregate(m=Min("date"))["m"]
    end = (earliest - timedelta(days=1)) if earliest else date.today()
    if earliest and earliest <= target_start + timedelta(days=5):
        print(f"[{i}/{len(stocks)}] {s.ticker}: already has history from {earliest}, skip", flush=True)
        continue
    try:
        rows = client.fetch_stock_data(s.ticker, target_start.isoformat(), end.isoformat(), use_cache=False)
    except Exception as e:
        print(f"[{i}/{len(stocks)}] {s.ticker}: ERROR {e}", flush=True)
        continue
    existing = set(s.price_data.values_list("date", flat=True))
    objs = [PriceData(stock=s, date=r["date"], open_price=Decimal(str(r["open"])), high=Decimal(str(r["high"])),
                      low=Decimal(str(r["low"])), close=Decimal(str(r["close"])), volume=int(r["volume"] or 0),
                      adjusted_close=Decimal(str(r["close"]))) for r in rows if r["date"] not in existing]
    PriceData.objects.bulk_create(objs)
    print(f"[{i}/{len(stocks)}] {s.ticker}: +{len(objs)} bars ({target_start} -> {end})", flush=True)
print("DONE", flush=True)
