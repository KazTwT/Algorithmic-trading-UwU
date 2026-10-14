import os, sys, django

sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

from django.test import Client
from portfolio.models import Portfolio, Position
from trading.models import Stock, TradingSignal
from decimal import Decimal

client = Client()

print("==================================================")
print("1. Testing GET requests for ALL templates")
print("==================================================")

p = Portfolio.objects.filter(is_active=True).first()
if not p:
    p = Portfolio.objects.create(name="Test Portfolio", initial_cash=100000, current_cash=100000, total_value=100000)

urls_to_test = [
    ('/', 'dashboard'),
    ('/signals/', 'trading_signals'),
    ('/momentum/', 'momentum_scores'),
    ('/portfolios/', 'portfolio_list'),
    ('/portfolios/create/', 'create_portfolio'),
    (f'/portfolio/{p.id}/', 'portfolio_detail'),
    (f'/portfolio/{p.id}/delete/', 'delete_portfolio'),
]

all_passed = True
for url, name in urls_to_test:
    resp = client.get(url)
    content = resp.content.decode('utf-8', errors='ignore')
    has_app_css = 'app.css' in content
    has_bs_css = 'bootstrap.min.css' in content
    has_bs_js = 'bootstrap.bundle.min.js' in content
    status = resp.status_code

    ok = (status == 200) and has_app_css and has_bs_css and has_bs_js
    print(f"[{'PASS' if ok else 'FAIL'}] {name:20} -> Status: {status}, app.css: {has_app_css}, bs_css: {has_bs_css}, bs_js: {has_bs_js}")
    if not ok:
        all_passed = False

print("\n==================================================")
print("2. Testing Portfolio Rename Endpoint")
print("==================================================")
old_name = p.name
new_test_name = f"Renamed Alpha {p.id}"
resp_rename = client.post(f'/portfolio/{p.id}/rename/', {'name': new_test_name, 'description': 'Updated desc'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
print("Rename response:", resp_rename.status_code, resp_rename.json())
p.refresh_from_db()
print(f"Portfolio name in DB: '{p.name}' (Expected: '{new_test_name}')")
assert p.name == new_test_name, "Rename failed to update DB!"

# Revert name
client.post(f'/portfolio/{p.id}/rename/', {'name': old_name}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
p.refresh_from_db()
print(f"Reverted name in DB: '{p.name}'")

print("\n==================================================")
print("3. Testing Trade Execution & $5,000 Sizing")
print("==================================================")
from django.conf import settings
print("MAX_PER_STOCK_CAPITAL:", getattr(settings, 'MAX_PER_STOCK_CAPITAL', None))

stock = Stock.objects.filter(is_active=True).first()
sig = TradingSignal.objects.filter(stock=stock, signal_type='BUY').first()
if not sig:
    sig = TradingSignal.objects.create(
        stock=stock,
        signal_date=p.created_at.date(),
        signal_type='BUY',
        target_value=Decimal('3500.00'),
        target_quantity=10,
        is_executed=False
    )
sig.is_executed = False
sig.target_value = Decimal('3500.00')
sig.save()

# Call execute_signal_trade with trade_value=0 (should use target_value 3500, NOT $100 fallback!)
resp_sig = client.post(f'/signal/{sig.id}/execute/', {'portfolio_id': p.id, 'trade_value': '0'})
print("Single trade execution:", resp_sig.status_code, resp_sig.json())

print("\nVerification script finished successfully!")
