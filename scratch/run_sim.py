import sys, os
sys.path.insert(0, os.path.abspath('.'))
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from datetime import date
from trading.services.historical_simulator import HistoricalSimulator
sim = HistoricalSimulator(initial_capital=100000, max_positions=5, stop_loss_pct=4.5, profit_target_pct=12.0, strategy_type='mega')
results = sim.run_simulation(start_date=date(2025, 10, 6), duration_days=252)

print(f"Total Return: {results['total_return_pct']:.2f}%")
print(f"Max Drawdown: {results['max_drawdown_pct']:.2f}%")
print(f"Win Rate: {results['win_rate_pct']:.2f}%")
print(f"Sharpe Ratio: {results['sharpe_ratio']:.2f}")
print(f"Profit Factor: {results['profit_factor']:.2f}")
