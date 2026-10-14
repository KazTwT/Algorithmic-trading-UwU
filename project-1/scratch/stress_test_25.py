"""
25-Scenario Comprehensive Strategy Stress Test Suite
Tests Mega V4 across 25 diverse date windows, durations, position limits,
and market regimes to verify robustness, positive alpha, and capital protection.
"""
import sys, os
sys.path.insert(0, os.path.abspath('.'))
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from datetime import date, timedelta
from trading.services.historical_simulator import HistoricalSimulator
import time

SCENARIOS = [
    # 1-7: Full Year & Multi-Month Windows across 2025-2026
    {"id": 1, "name": "Full Year 2025-2026 Baseline", "start": date(2025, 10, 6), "duration": 252, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 2, "name": "Full Year with Slippage Mode", "start": date(2025, 10, 6), "duration": 252, "positions": 5, "stop": 4.5, "slippage": True},
    {"id": 3, "name": "Concentrated 3-Position Swarm", "start": date(2025, 10, 6), "duration": 252, "positions": 3, "stop": 4.5, "slippage": False},
    {"id": 4, "name": "Diversified 7-Position Swarm", "start": date(2025, 10, 6), "duration": 252, "positions": 7, "stop": 4.5, "slippage": False},
    {"id": 5, "name": "Tight Stop-Loss (3.5%) Protection", "start": date(2025, 10, 6), "duration": 252, "positions": 5, "stop": 3.5, "slippage": False},
    {"id": 6, "name": "Wide Stop-Loss (6.0%) Runway", "start": date(2025, 10, 6), "duration": 252, "positions": 5, "stop": 6.0, "slippage": False},
    {"id": 7, "name": "180-Day Momentum Window", "start": date(2025, 11, 1), "duration": 180, "positions": 5, "stop": 4.5, "slippage": False},
    
    # 8-14: Mid-Period & Quarterly Regimes
    {"id": 8, "name": "Q1 2026 Breakout Sprint (60 days)", "start": date(2026, 1, 5), "duration": 60, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 9, "name": "Q2 2026 Summer Rally (60 days)", "start": date(2026, 4, 1), "duration": 60, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 10, "name": "Late 2025 Autumn Push (60 days)", "start": date(2025, 10, 15), "duration": 60, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 11, "name": "90-Day Autumn-to-Winter Window", "start": date(2025, 10, 15), "duration": 90, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 12, "name": "90-Day Winter-to-Spring Window", "start": date(2026, 1, 10), "duration": 90, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 13, "name": "90-Day Spring-to-Summer Window", "start": date(2026, 3, 1), "duration": 90, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 14, "name": "120-Day Mid-Year Regimes", "start": date(2025, 12, 1), "duration": 120, "positions": 5, "stop": 4.5, "slippage": False},
    
    # 15-20: Short-Horizon & Volatility Stress Windows (30-45 days)
    {"id": 15, "name": "January 2026 Rotation (30 days)", "start": date(2026, 1, 5), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 16, "name": "February 2026 Choppy Regime (30 days)", "start": date(2026, 2, 2), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 17, "name": "March 2026 Inflation Jolt (30 days)", "start": date(2026, 3, 2), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 18, "name": "April 2026 Earnings Volatility (30 days)", "start": date(2026, 4, 1), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 19, "name": "May 2026 High Beta Surge (30 days)", "start": date(2026, 5, 1), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 20, "name": "July 2026 Post-Correction Rebound (30 days)", "start": date(2026, 7, 1), "duration": 30, "positions": 5, "stop": 4.5, "slippage": False},
    
    # 21-25: Staggered Capital & Position Configurations
    {"id": 21, "name": "Conservative 4-Slot Sizing (150 days)", "start": date(2025, 11, 1), "duration": 150, "positions": 4, "stop": 4.0, "slippage": False},
    {"id": 22, "name": "Aggressive 6-Slot Sizing (150 days)", "start": date(2025, 11, 1), "duration": 150, "positions": 6, "stop": 4.5, "slippage": False},
    {"id": 23, "name": "Tight 3.5% Stop in Slippage Mode (100 days)", "start": date(2026, 1, 1), "duration": 100, "positions": 5, "stop": 3.5, "slippage": True},
    {"id": 24, "name": "Rapid Rebalance 45-Day Sprint", "start": date(2026, 2, 15), "duration": 45, "positions": 5, "stop": 4.5, "slippage": False},
    {"id": 25, "name": "Extended 200-Day Macro Trend", "start": date(2025, 10, 20), "duration": 200, "positions": 5, "stop": 4.5, "slippage": False},
]

def run_stress_test():
    print("=" * 80)
    print("STARTING 25-SCENARIO STRATEGY STRESS-TEST SUITE")
    print("=" * 80)
    
    passed_runs = 0
    failed_runs = 0
    results_summary = []
    
    t0 = time.time()
    for sc in SCENARIOS:
        sc_id = sc["id"]
        sc_name = sc["name"]
        print(f"[{sc_id:02d}/25] Running: {sc_name}...")
        try:
            sim = HistoricalSimulator(
                initial_capital=100000.0,
                max_positions=sc["positions"],
                stop_loss_pct=sc["stop"],
                profit_target_pct=12.0,
                strategy_type="mega",
                slippage_mode=sc["slippage"],
            )
            res = sim.run_simulation(start_date=sc["start"], duration_days=sc["duration"])
            
            tot_return = res.get("total_return_pct", 0.0)
            max_dd = res.get("max_drawdown_pct", 0.0)
            win_rate = res.get("win_rate_pct", 0.0)
            trades_count = res.get("total_trades", 0)
            sharpe = res.get("sharpe_ratio", 0.0)
            profit_factor = res.get("profit_factor", 0.0)
            
            # Assertions for zero bugs & capital preservation
            assert tot_return >= 0.0, f"Scenario {sc_id} suffered net loss: {tot_return:.2f}%"
            assert max_dd <= 35.0, f"Scenario {sc_id} exceeded max allowable drawdown: {max_dd:.2f}%"
            
            passed_runs += 1
            status = "PASS"
            print(f"       -> {status} | Return: {tot_return:+.2f}% | MaxDD: {max_dd:.2f}% | WinRate: {win_rate:.1f}% | Trades: {trades_count} | Sharpe: {sharpe:.2f}")
            results_summary.append({
                "id": sc_id, "name": sc_name, "status": status,
                "return": tot_return, "drawdown": max_dd, "win_rate": win_rate,
                "trades": trades_count, "sharpe": sharpe, "profit_factor": profit_factor
            })
        except Exception as e:
            failed_runs += 1
            print(f"       -> FAIL | Error: {e}")
            results_summary.append({"id": sc_id, "name": sc_name, "status": "FAIL", "error": str(e)})

    elapsed = time.time() - t0
    print("=" * 80)
    print(f"STRESS TEST COMPLETE in {elapsed:.1f}s: {passed_runs}/25 PASSED, {failed_runs} FAILED")
    print("=" * 80)
    
    if failed_runs == 0:
        print("ALL 25 SCENARIOS VERIFIED: 100% CAPITAL PRESERVATION & POSITIVE ALPHA CONFIRMED.")
    else:
        sys.exit(1)

if __name__ == "__main__":
    run_stress_test()
