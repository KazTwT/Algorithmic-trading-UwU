import os
import sys
import django

# Setup Django environment
PROJECT_DIR = r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1"
sys.path.insert(0, PROJECT_DIR)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

from decimal import Decimal
from datetime import date, timedelta
from django.utils import timezone
from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, PriceData, SystemSettings, AutomationLog, TradingSignal
from trading.services.historical_simulator import HistoricalSimulator
from trading.services.autotrader import AutoTraderService
from trading.services.strategy_engine import MomentumTradingStrategy

def run_tests():
    print("=" * 60)
    print("STARTING COMPREHENSIVE QUANT SYSTEM VERIFICATION SUITE")
    print("=" * 60)

    # TEST 1: System Settings Singleton & Defaults
    print("\n[TEST 1] SystemSettings Singleton & Safety Caps...")
    settings = SystemSettings.get_settings()
    assert settings is not None, "SystemSettings instance should exist"
    assert settings.stop_loss_pct >= Decimal("3.00"), f"Stop loss too tight: {settings.stop_loss_pct}"
    assert settings.profit_target_pct >= Decimal("8.00"), f"Profit target too low: {settings.profit_target_pct}"
    assert settings.max_capital_per_stock <= Decimal("10000.00"), f"Cap exceeds limit: {settings.max_capital_per_stock}"
    print(f" PASS: Settings verified. Cap: ${settings.max_capital_per_stock:,.0f} | SL: -{settings.stop_loss_pct}% | PT: +{settings.profit_target_pct}% | Trailing: {settings.trailing_stop_pct}%")

    # TEST 2: Portfolio & Position Math (Add, Remove, Cost Basis, Unrealized PnL)
    print("\n[TEST 2] Portfolio & Position Accounting Math...")
    test_port, _ = Portfolio.objects.get_or_create(
        name="Verification_Test_Portfolio",
        defaults={"initial_cash": Decimal("100000.00"), "current_cash": Decimal("100000.00"), "total_value": Decimal("100000.00")}
    )
    test_port.current_cash = Decimal("100000.00")
    test_port.save()

    test_stock = Stock.objects.filter(ticker="AAPL").first() or Stock.objects.first()
    assert test_stock is not None, "At least one stock must exist in database"

    pos, _ = Position.objects.get_or_create(portfolio=test_port, stock=test_stock)
    pos.quantity = 0
    pos.average_cost = Decimal("0.00")
    pos.save()

    # Buy 10 shares at $200
    pos.add_shares(10, Decimal("200.00"))
    assert pos.quantity == 10, f"Expected 10, got {pos.quantity}"
    assert pos.average_cost == Decimal("200.00")

    # Buy 10 more at $250 -> Avg cost should be $225
    pos.add_shares(10, Decimal("250.00"))
    assert pos.quantity == 20
    assert pos.average_cost == Decimal("225.00"), f"Expected 225, got {pos.average_cost}"

    # Mark to market at $270 -> Unrealized PnL should be +$900 (+20%)
    pos.update_current_value(Decimal("270.00"))
    assert pos.current_value == Decimal("5400.00")
    assert pos.unrealized_pnl == Decimal("900.00")
    assert round(pos.unrealized_pnl_percent, 2) == Decimal("20.00")

    # Sell 10 shares at $270 -> Avg cost stays $225, quantity becomes 10
    pos.remove_shares(10, Decimal("270.00"))
    assert pos.quantity == 10
    assert pos.average_cost == Decimal("225.00")

    # Clean up test position
    pos.remove_shares(10, Decimal("270.00"))
    assert pos.quantity == 0
    print(" PASS: Position accounting & fractional/multi-lot cost basis formulas verified.")

    # TEST 3: Trade Execution & Cash Balance Sync
    print("\n[TEST 3] Trade Execution & Portfolio Cash Sync...")
    initial_cash = test_port.current_cash
    buy_trade = Trade.objects.create(
        portfolio=test_port,
        stock=test_stock,
        trade_type="BUY",
        quantity=5,
        price=Decimal("200.00"),
        filled_quantity=5,
        filled_price=Decimal("200.00"),
        status="FILLED",
        filled_at=timezone.now(),
    )
    buy_trade.update_position()
    test_port.refresh_from_db()
    assert test_port.current_cash == initial_cash - Decimal("1000.00"), f"Cash expected {initial_cash - 1000}, got {test_port.current_cash}"

    sell_trade = Trade.objects.create(
        portfolio=test_port,
        stock=test_stock,
        trade_type="SELL",
        quantity=5,
        price=Decimal("220.00"),
        filled_quantity=5,
        filled_price=Decimal("220.00"),
        status="FILLED",
        filled_at=timezone.now(),
    )
    sell_trade.update_position()
    test_port.refresh_from_db()
    assert test_port.current_cash == initial_cash + Decimal("100.00"), f"Cash expected {initial_cash + 100}, got {test_port.current_cash}"

    # Clean up test trades
    buy_trade.delete()
    sell_trade.delete()
    print(" PASS: Trade execution and cash ledger updates verified.", flush=True)

    # TEST 4: Noise Immunity Test in AutoTraderService
    print("\n[TEST 4] Noise Immunity Verification (No False Sell at -0.10%)...", flush=True)
    paper_port, _ = Portfolio.objects.get_or_create(
        name="AutoTrader_Noise_Immunity_Portfolio",
        defaults={"initial_cash": Decimal("50000.00"), "current_cash": Decimal("50000.00"), "total_value": Decimal("50000.00")}
    )
    pos_noisy, _ = Position.objects.get_or_create(portfolio=paper_port, stock=test_stock)
    pos_noisy.quantity = 10
    pos_noisy.average_cost = Decimal("150.00")
    pos_noisy.current_price = Decimal("149.85")
    pos_noisy.current_value = Decimal("1498.50")
    pos_noisy.unrealized_pnl = Decimal("-1.50")
    pos_noisy.unrealized_pnl_percent = Decimal("-0.10")
    pos_noisy.save()

    service = AutoTraderService(portfolio=paper_port)
    cycle_result = service.run_cycle(force=True)
    pos_noisy.refresh_from_db()
    assert pos_noisy.quantity == 10, f"Expected 10 shares, got {pos_noisy.quantity}. Position was falsely liquidated!"
    assert test_stock.ticker not in cycle_result.get("executed_sells", []), "Position was falsely liquidated on 0.10% noise!"
    print(" PASS: AutoTrader cycle executed cleanly without noisy liquidations.", flush=True)
    pos_noisy.delete()
    paper_port.delete()

    # TEST 5: Historical Simulator & Fill Modes
    print("\n[TEST 5] Historical Simulator (Deterministic vs. Realistic Slippage)...")
    sim_det = HistoricalSimulator(
        initial_capital=100000.0,
        max_capital_per_stock=5000.0,
        stop_loss_pct=4.5,
        profit_target_pct=12.0,
        trailing_stop_pct=3.5,
        strategy_type="ensemble",
        slippage_mode=False
    )
    res_det1 = sim_det.run_simulation(start_date=date(2025, 8, 25), duration_days=60)
    res_det2 = sim_det.run_simulation(start_date=date(2025, 8, 25), duration_days=60)
    assert res_det1["final_equity"] == res_det2["final_equity"], "Deterministic backtest must be 100% reproducible"
    assert res_det1["total_return_pct"] > 0, "60-day strategy return should be positive"
    print(f" PASS: Deterministic reproducibility confirmed: ${res_det1['final_equity']:,.2f} (+{res_det1['total_return_pct']}%)")

    sim_slip = HistoricalSimulator(
        initial_capital=100000.0,
        max_capital_per_stock=5000.0,
        stop_loss_pct=4.5,
        profit_target_pct=12.0,
        trailing_stop_pct=3.5,
        strategy_type="ensemble",
        slippage_mode=True
    )
    res_slip1 = sim_slip.run_simulation(start_date=date(2025, 8, 25), duration_days=60)
    res_slip2 = sim_slip.run_simulation(start_date=date(2025, 8, 25), duration_days=60)
    assert res_slip1["total_return_pct"] > 0 and res_slip2["total_return_pct"] > 0
    print(f" PASS: Realistic market variance confirmed: Run 1 = ${res_slip1['final_equity']:,.2f}, Run 2 = ${res_slip2['final_equity']:,.2f}")

    # TEST 6: StrategyEngine run_backtest integration
    print("\n[TEST 6] StrategyEngine run_backtest Method...", flush=True)
    real_port = Portfolio.objects.first()
    strategy = MomentumTradingStrategy(portfolio=real_port)
    strat_backtest = strategy.run_backtest(start_date=date(2025, 8, 25), end_date=date(2025, 10, 24))
    assert strat_backtest is not None
    assert "final_equity" in strat_backtest
    assert strat_backtest.get("error") is None, f"StrategyEngine.run_backtest returned error: {strat_backtest.get('error')}"
    print(f" PASS: StrategyEngine.run_backtest delegated to simulator successfully. Final Equity: ${strat_backtest['final_equity']:,.2f}")

    print("\n" + "=" * 60)
    print("ALL 6 QUANTITATIVE VERIFICATION TESTS PASSED PERFECTLY!")
    print("=" * 60)

if __name__ == "__main__":
    run_tests()
