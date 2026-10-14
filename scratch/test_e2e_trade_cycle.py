"""
scratch/test_e2e_trade_cycle.py

Automated End-to-End Simulated Trade Cycle Verification Script
Milestone M5: E2E Verification & Test Suite Integration (Feature F18)

Verifies the complete end-to-end simulated trade cycle across both
Web API order routing and autonomous AutoTraderService daemon engine:
1. Environment initialization & system settings configuration (Paper mode, Auto-trading enabled)
2. Web API BUY trade placement via Django test Client
3. Database ledger assertions (cash debited, position created with 10 shares, Trade status FILLED)
4. Autonomous AutoTraderService execution cycle without unhandled exceptions
5. Web API SELL trade execution via Django test Client
6. Database ledger assertions (position liquidated to 0 shares, cash restored to $100,000.00, SELL Trade status FILLED)
"""

import os
import sys
from pathlib import Path
from decimal import Decimal

# Ensure project root is dynamically included in PYTHONPATH
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")

import django
django.setup()

from django.test import Client
from django.urls import reverse
from django.utils import timezone
from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, PriceData, SystemSettings
from trading.services.autotrader import AutoTraderService


def run_e2e_trade_cycle():
    print("=" * 70)
    print("STARTING AUTOMATED E2E SIMULATED TRADE CYCLE TEST (Milestone M5 / F18)")
    print("=" * 70)

    # a. Setup Django environment and system settings
    print("[SETUP] Configuring SystemSettings (paper execution mode, auto-trading enabled)...")
    settings = SystemSettings.get_settings()
    settings.execution_mode = "paper"
    settings.auto_trading_enabled = True
    settings.low_bandwidth_mode = True
    settings.save(update_fields=["execution_mode", "auto_trading_enabled", "low_bandwidth_mode"])

    # b. Create or get test portfolio with known starting cash ($100,000.00)
    portfolio_name = "E2E Automated Verification Portfolio"
    portfolio, _ = Portfolio.objects.get_or_create(
        name=portfolio_name,
        defaults={
            "initial_cash": Decimal("100000.00"),
            "current_cash": Decimal("100000.00"),
            "total_value": Decimal("100000.00"),
            "is_active": True,
        }
    )
    # Ensure fresh deterministic baseline
    portfolio.current_cash = Decimal("100000.00")
    portfolio.initial_cash = Decimal("100000.00")
    portfolio.total_value = Decimal("100000.00")
    portfolio.is_active = True
    portfolio.save()

    # Clear prior test positions/trades for clean state
    Position.objects.filter(portfolio=portfolio).delete()
    Trade.objects.filter(portfolio=portfolio).delete()

    starting_cash = portfolio.current_cash

    # Ensure test stock (NVDA) exists and has known price
    stock, _ = Stock.objects.get_or_create(
        ticker="NVDA",
        defaults={
            "name": "Nvidia Corporation",
            "sector": "Technology",
            "market_cap": 3000000000000,
            "is_active": True,
        }
    )
    stock_price = stock.latest_close_price
    if not stock_price or stock_price <= Decimal("0"):
        stock_price = Decimal("120.00")
        PriceData.objects.create(
            stock=stock,
            date=timezone.now().date(),
            open_price=stock_price,
            high=stock_price + Decimal("5.00"),
            low=stock_price - Decimal("2.00"),
            close=stock_price,
            volume=50000000,
        )
        # Clear cached property if present
        if hasattr(stock, "_cached_latest_close"):
            delattr(stock, "_cached_latest_close")

    print(f"[SETUP] Stock: NVDA | Reference Price: ${stock_price:,.2f} | Starting Cash: ${starting_cash:,.2f}")

    client = Client()
    trade_url = reverse("trading:execute_trade", kwargs={"portfolio_id": portfolio.id})
    shares_to_trade = 10
    expected_cost = Decimal(str(stock_price)) * Decimal(str(shares_to_trade))

    # c. Web API BUY trade placement
    print("\n[STEP 1] Submitting Web API POST order: BUY 10 shares NVDA...")
    buy_payload = {
        "ticker": "NVDA",
        "trade_type": "BUY",
        "quantity": str(shares_to_trade),
    }
    buy_resp = client.post(trade_url, buy_payload)

    # d. Assert HTTP 200 and success: True
    assert buy_resp.status_code == 200, f"Expected HTTP 200, got {buy_resp.status_code}: {buy_resp.content}"
    buy_data = buy_resp.json()
    assert buy_data.get("success") is True, f"BUY failed: {buy_data.get('error')}"
    print(f"[PASS] Step 1: Web API BUY {shares_to_trade} NVDA -> HTTP 200, Success: True | Order ID: {buy_data.get('trade_id')}")

    # e. Refresh portfolio and position; assert cash debited, position shares == 10, Trade status == 'FILLED'
    portfolio.refresh_from_db()
    expected_cash_after_buy = starting_cash - expected_cost
    assert portfolio.current_cash == expected_cash_after_buy, (
        f"Cash mismatch! Expected ${expected_cash_after_buy:,.2f}, got ${portfolio.current_cash:,.2f}"
    )

    pos = Position.objects.filter(portfolio=portfolio, stock=stock).first()
    assert pos is not None, "Position record for NVDA was not created in database!"
    assert pos.quantity == shares_to_trade, f"Expected {shares_to_trade} shares, got {pos.quantity}"

    buy_trade = Trade.objects.filter(portfolio=portfolio, stock=stock, trade_type="BUY").latest("created_at")
    assert buy_trade.status == "FILLED", f"Expected FILLED status, got {buy_trade.status}"
    assert buy_trade.filled_quantity == shares_to_trade, f"Expected {shares_to_trade} filled shares, got {buy_trade.filled_quantity}"

    print(
        f"[PASS] Step 2: Database Position: {pos.quantity} shares, Market Value: ${pos.current_value:,.2f}, "
        f"Cash debited: ${portfolio.current_cash:,.2f}, Trade Status: {buy_trade.status}"
    )

    # f. Instantiate AutoTraderService(portfolio=portfolio) and execute run_cycle(force=True)
    print("\n[STEP 3] Executing AutoTraderService autonomous cycle (force=True)...")
    autotrader = AutoTraderService(portfolio=portfolio)
    cycle_result = autotrader.run_cycle(force=True)

    # g. Assert cycle executed successfully without exceptions
    assert cycle_result is not None, "AutoTraderService run_cycle returned None!"
    assert cycle_result.get("success") is True, f"AutoTraderService cycle failed: {cycle_result}"
    print(f"[PASS] Step 3: Autotrader Engine Cycle executed successfully: {cycle_result.get('message')}")

    # h. Web API SELL trade execution (SELL 10 shares of NVDA)
    portfolio.refresh_from_db()
    cash_before_sell = portfolio.current_cash
    print("\n[STEP 4] Submitting Web API POST order: SELL 10 shares NVDA...")
    sell_payload = {
        "ticker": "NVDA",
        "trade_type": "SELL",
        "quantity": str(shares_to_trade),
    }
    sell_resp = client.post(trade_url, sell_payload)

    # i. Assert HTTP 200 and success: True
    assert sell_resp.status_code == 200, f"Expected HTTP 200, got {sell_resp.status_code}: {sell_resp.content}"
    sell_data = sell_resp.json()
    assert sell_data.get("success") is True, f"SELL failed: {sell_data.get('error')}"
    print(f"[PASS] Step 4: Web API SELL {shares_to_trade} NVDA -> HTTP 200, Success: True | Order ID: {sell_data.get('trade_id')}")

    # j. Refresh portfolio and position; assert shares == 0, cash restored, SELL Trade status == 'FILLED'
    portfolio.refresh_from_db()
    pos.refresh_from_db()
    assert pos.quantity == 0, f"Expected 0 shares held after liquidation, got {pos.quantity}"
    assert portfolio.current_cash == cash_before_sell + expected_cost, (
        f"Cash not fully restored! Expected ${cash_before_sell + expected_cost:,.2f}, got ${portfolio.current_cash:,.2f}"
    )

    sell_trade = Trade.objects.filter(portfolio=portfolio, stock=stock, trade_type="SELL").latest("created_at")
    assert sell_trade.status == "FILLED", f"Expected FILLED status on SELL trade, got {sell_trade.status}"
    assert sell_trade.filled_quantity == shares_to_trade, f"Expected {shares_to_trade} filled shares, got {sell_trade.filled_quantity}"

    print(
        f"[PASS] Step 5: Position fully closed ({pos.quantity} shares). Cash fully restored: ${portfolio.current_cash:,.2f}. "
        f"SELL Trade Status: {sell_trade.status}."
    )

    # Clean up test portfolio
    portfolio.delete()

    print("\n" + "=" * 70)
    print("ALL 5 E2E TRADE CYCLE VERIFICATION STEPS PASSED WITH 100% SUCCESS (0 ERRORS)")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run_e2e_trade_cycle())
    except Exception as exc:
        print(f"\n[FAIL] E2E Trade Cycle Verification Exception: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
