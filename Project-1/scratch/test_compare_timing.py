import sys, os
sys.path.insert(0, os.path.abspath('.'))
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from datetime import date
from trading.services.historical_simulator import HistoricalSimulator

with open("trading/services/historical_simulator.py") as f:
    orig_code = f.read()

# Test new timing in HistoricalSimulator
old_timing = """                        # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback
                        s_breakout = 95.0 if (is_breakout and vol_ratio > 1.2) else (80.0 if is_breakout else (60.0 if is_near_breakout else 0.0))
                        pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.02 <= pct_from_sma20 <= 0.02 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 60: s_pullback += 20.0
                        
                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)"""

new_timing = """                        # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback with Volume Confirmation
                        if is_breakout:
                            s_breakout = 95.0 if vol_ratio > 1.2 else (75.0 if vol_ratio >= 1.0 else 35.0)
                        elif is_near_breakout:
                            s_breakout = 60.0 if vol_ratio >= 1.0 else 25.0
                        else:
                            s_breakout = 0.0

                        pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.04 <= pct_from_sma20 <= 0.03 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 65: s_pullback += 20.0
                        
                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)"""

assert old_timing in orig_code, "old_timing block not found in historical_simulator.py"
mod_code = orig_code.replace(old_timing, new_timing)

scope = {}
exec(mod_code, scope)
OptimizedSim = scope["HistoricalSimulator"]

sim_base = HistoricalSimulator(initial_capital=100000, stop_loss_pct=1.0, profit_target_pct=12.0, strategy_type='mega')
res_base = sim_base.run_simulation(start_date=date(2025, 10, 6), duration_days=252)

sim_opt = OptimizedSim(initial_capital=100000, stop_loss_pct=1.0, profit_target_pct=12.0, strategy_type='mega')
res_opt = sim_opt.run_simulation(start_date=date(2025, 10, 6), duration_days=252)

print("--- BASELINE ---")
print(f"Total Return: {res_base['total_return_pct']:.2f}%")
print(f"Max Drawdown: {res_base['max_drawdown_pct']:.2f}%")
print(f"Win Rate:     {res_base['win_rate_pct']:.2f}%")
print(f"Sharpe Ratio: {res_base['sharpe_ratio']:.2f}")

print("\n--- OPTIMIZED ---")
print(f"Total Return: {res_opt['total_return_pct']:.2f}%")
print(f"Max Drawdown: {res_opt['max_drawdown_pct']:.2f}%")
print(f"Win Rate:     {res_opt['win_rate_pct']:.2f}%")
print(f"Sharpe Ratio: {res_opt['sharpe_ratio']:.2f}")
