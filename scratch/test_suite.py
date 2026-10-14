import os
import sys
import django
sys.path.insert(0, os.getcwd())
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()



from django.test import Client
from django.urls import reverse
from trading.models import Stock
from portfolio.models import Portfolio

client = Client()

print("1. Testing GET / (Dashboard)...")
res = client.get(reverse('trading:dashboard'))
assert res.status_code == 200, f"Dashboard failed: {res.status_code}"
assert b'app.css' in res.content, "app.css missing from dashboard"
print("   [OK] Dashboard 200 OK")

print("2. Testing GET /signals/ (Trading Signals)...")
res = client.get(reverse('trading:trading_signals'))
assert res.status_code == 200, f"Signals failed: {res.status_code}"
assert b'executeSellAll' in res.content, "executeSellAll missing"
assert b'openBuyAllModal' in res.content, "openBuyAllModal missing"
assert b'$5k' in res.content or b'5,000' in res.content, "$5,000 cap label missing"
print("   [OK] Trading Signals 200 OK")


print("3. Testing GET /momentum/ (Rankings with Modals)...")
res = client.get(reverse('trading:momentum_scores'))
assert res.status_code == 200, f"Momentum failed: {res.status_code}"
assert b'addStocksModal' in res.content, "addStocksModal missing"
assert b'marketScanModal' in res.content, "marketScanModal missing"
assert b'openAddStocksModal' in res.content, "openAddStocksModal missing"
assert b'runMarketScan' in res.content, "runMarketScan missing"
print("   [OK] Momentum Scores 200 OK with both modals")

print("4. Testing GET /portfolios/...")
res = client.get(reverse('trading:portfolio_list'))
assert res.status_code == 200, f"Portfolios failed: {res.status_code}"
print("   [OK] Portfolios 200 OK")

print("5. Testing Rename Portfolio endpoint...")
p = Portfolio.objects.first()
if p:
    old_name = p.name
    res = client.post(reverse('trading:rename_portfolio', args=[p.id]), {'name': 'Alpha Quant Leader', 'description': 'Renamed test'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
    assert res.status_code == 200, f"Rename failed: {res.status_code}"
    p.refresh_from_db()
    assert p.name == 'Alpha Quant Leader'
    print(f"   [OK] Successfully renamed portfolio to: {p.name}")
    # Restore
    client.post(reverse('trading:rename_portfolio', args=[p.id]), {'name': old_name}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

print("6. Testing POST /universe/add/ validation...")
res = client.post(reverse('trading:add_custom_stock'), {'tickers': ''})
assert res.status_code == 200
data = res.json()
assert data['success'] is False
print("   [OK] Empty ticker input handled gracefully")

print("ALL TESTS PASSED SUCCESSFULLY!")
