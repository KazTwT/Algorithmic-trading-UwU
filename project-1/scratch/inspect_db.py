import os, sys, django
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()
from django.db.models import Count, Min, Max
from trading.models import Stock, PriceData, MomentumScore, TradingSignal
from portfolio.models import Portfolio, Position

print("stocks:", Stock.objects.count(), "active:", Stock.objects.filter(is_active=True).count())
print("SPY present:", Stock.objects.filter(ticker="SPY").exists())
agg = PriceData.objects.aggregate(mn=Min("date"), mx=Max("date"), n=Count("id"))
print("price bars:", agg)
per = (PriceData.objects.values("stock__ticker").annotate(n=Count("id"), mn=Min("date"), mx=Max("date")).order_by("n"))
lst = list(per)
print("bars/stock min:", lst[:3])
print("bars/stock max:", lst[-3:])
print("momentum dates:", list(MomentumScore.objects.values_list("calculation_date", flat=True).distinct().order_by("-calculation_date")[:5]))
print("signals:", TradingSignal.objects.count(), "pending:", TradingSignal.objects.filter(is_executed=False).count())
print("signal dates:", list(TradingSignal.objects.values("signal_date","signal_type").annotate(n=Count("id")).order_by("-signal_date")[:6]))
for p in Portfolio.objects.all():
    print("portfolio:", p.id, p.name, "active" if p.is_active else "inactive", "cash", p.current_cash, "total", p.total_value, "broker", bool(p.snaptrade_account_id))
    for pos in p.positions.filter(quantity__gt=0):
        print("   pos", pos.stock.ticker, pos.quantity, "avg", pos.average_cost, "cur", pos.current_price, "pnl%", pos.unrealized_pnl_percent)
from django.conf import settings
print("MAX_ALGORITHM_CAPITAL:", getattr(settings, "MAX_ALGORITHM_CAPITAL", None))
print("STATIC:", settings.STATIC_URL, getattr(settings, "STATICFILES_DIRS", None), settings.DEBUG)
