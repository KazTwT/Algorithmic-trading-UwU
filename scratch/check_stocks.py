import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from trading.models import Stock

stocks = ["MXL", "PLTR", "LITE", "NVDA", "TSLA", "AMZN"]
for t in stocks:
    s = Stock.objects.filter(ticker=t).first()
    print(f"{t:6} | market_cap={s.market_cap} | sector={s.sector}")
