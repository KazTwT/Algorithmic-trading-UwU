# Backtest Baseline Explorer Handoff Report

## 1. Observation

### Script Configuration (`project-1/scratch/run_sim.py`)
Lines 1–15 of `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1\scratch\run_sim.py`:
```python
import sys, os
sys.path.insert(0, os.path.abspath('.'))
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from datetime import date
from trading.services.historical_simulator import HistoricalSimulator
sim = HistoricalSimulator(initial_capital=100000, stop_loss_pct=1.0, profit_target_pct=12.0, strategy_type='mega')
results = sim.run_simulation(start_date=date(2025, 10, 6), duration_days=252)

print(f"Total Return: {results['total_return_pct']:.2f}%")
print(f"Max Drawdown: {results['max_drawdown_pct']:.2f}%")
print(f"Win Rate: {results['win_rate_pct']:.2f}%")
```

- **Environment**: Python 3.14.7, Django 6.1.2, Pandas 3.0.6, Numpy 2.5.3 located in `project-1\.venv\Scripts\python.exe`.
- **Date Range**: `start_date = 2025-10-06`, `duration_days = 252`, ending on `2026-10-06` (the exact latest date available in `PriceData`).
- **Warmup Data**: 400 days prior (`2024-10-07` through `2025-10-03`, 249 trading days).
- **Universe**: 67 active stocks in SQLite DB (`Stock.objects.filter(is_active=True).exclude(ticker="SPY")`), benchmarked against `SPY`.

### Baseline Performance Metrics
Direct output from running `scratch/run_sim.py` and querying `results`:
- **Total Return (%)**: `58.42%` (+$58,423.90 USD)
- **Initial Capital**: `$100,000.00`
- **Final Equity**: `$158,423.90`
- **Benchmark Return (SPY)**: `16.00%` (Equity equivalent: `$116,003.34`)
- **Alpha (%)**: `+42.42%`
- **Max Drawdown (%)**: `36.36%`
- **Win Rate (%)**: `25.0%` (1 win out of 4 closed trades; Note: 1 open winning position at termination)
- **Profit Factor**: `169.18`
- **Total Closed Trades**: `4` (Winning: 1, Losing: 3)
- **Average Win (%)**: `+880.78%` (+$53,072.31 USD)
- **Average Loss (%)**: `-3.12%` (-$104.57 USD)
- **Expectancy (USD)**: `+$13,189.65`
- **Sharpe Ratio**: `1.23`
- **Sortino Ratio**: `1.59`

### Runtime & Footprint
- **Native Runtime**: `5.55 seconds` (`Measure-Command { .\.venv\Scripts\python.exe scratch\run_sim.py }`)
- **Instrumentation Runtime (tracemalloc)**: `13.055 seconds`
- **Peak Traced Memory**: `37.15 MB` (Preloads all 67 stocks' price rows across 501 trading days into memory)

### Complete Trade Log & Open Positions
```
1. AXTI: SELL | Entry: 2025-10-06 ($5.40) | Exit: 2025-10-07 ($5.31) | PnL: -$49.95 (-1.67%) | Reason: Hard Stop Loss (-1.67%)
2. SNDK: SELL | Entry: 2025-10-13 ($134.61) | Exit: 2025-10-14 ($127.29) | PnL: -$161.04 (-5.44%) | Reason: Hard Stop Loss (-5.44%)
3. AXTI: SELL | Entry: 2025-10-20 ($5.83) | Exit: 2026-07-10 ($57.21) | PnL: +$53,072.31 (+880.78%) | Reason: ATR Trailing Stop (+880.78%, Trail=57.2%)
4. TXG:  SELL | Entry: 2026-07-10 ($42.73) | Exit: 2026-07-13 ($41.77) | PnL: -$102.72 (-2.25%) | Reason: Hard Stop Loss (-2.25%)
5. TWST: OPEN | Entry: 2026-07-14 (~$90-$92) | Held on 2026-10-06 ($166.97) | 88 shares | Market Value: $14,693.36 (Unrealized gain ~+$6,600)
```

### Direct Code Observations in `historical_simulator.py`
1. **Hardcoded Max Positions**: Line 38 of `trading/services/historical_simulator.py`:
   ```python
   self.max_positions = 1
   ```
   Overwrites the constructor argument `max_positions: int = 10`.
2. **Severely Restricted Position Sizing**: Lines 498 & 536 of `historical_simulator.py`:
   ```python
   current_max_cap = total_equity * 0.03
   alloc = min(buying_power, current_max_cap)
   ```
   Limits any single position to at most 3% of total equity. Because `max_positions = 1`, 97% of capital remains idle in cash.
3. **Dead Parameter `profit_target_pct`**:
   Passed as `profit_target_pct=12.0` in `scratch/run_sim.py` and saved to `self.profit_target_pct = 0.12` (line 36), but referenced zero times in the simulation loop. The simulator uses adaptive ATR trailing stops instead.
4. **Dead Parameter `trailing_stop_pct` and `margin_multiplier`**:
   `self.trailing_stop_pct` is stored but unused (Chandelier ATR stop overrides it). `dynamic_margin` is hardcoded to `1.0` (line 486).
5. **Static Stop Loss vs. Core Service Dynamic ATR Stop**:
   `scratch/run_sim.py` passes `stop_loss_pct=1.0` (1% static drop). In contrast, `trading/services/autotrader.py` line 301 implements:
   ```python
   elif pnl_pct <= -max(Decimal("5.0"), atr_pct * Decimal("2.0") * Decimal("100")):
   ```
   Dynamic 2x ATR with a minimum 5% floor.
6. **Trailing Stop Discrepancy**:
   `historical_simulator.py` lines 247-253 uses ATR multipliers of 2.5x to 3.5x for runners. In `autotrader.py` line 286, multipliers scale up to 5.0x for runners with PnL >= 100%.
7. **Metric Calculation Omission**:
   Lines 597–600 only count closed trades (`action == "SELL"`). Winning open positions at the end of the 252 days (e.g. TWST) are excluded from `win_rate_pct`, `total_trades`, and `profit_factor`.

---

## 2. Logic Chain

1. **Trade Count Bottleneck**: Because `self.max_positions = 1`, the engine holds only one asset at a time. When AXTI was entered on 2025-10-20 and held until 2026-07-10 (180+ trading days), `len(positions) < self.max_positions` was False on every subsequent 5-day rebalance scan, preventing entry into any other candidate during an 8-month bull run.
2. **Capital Under-utilization**: Position allocation is constrained by `current_max_cap = total_equity * 0.03`. AXTI's initial purchase was only ~$3,000 of the $100,000 account. Even with 2 add-ons and an 880% surge to $59,097, the portfolio gained +58.42% overall rather than the 500%+ mentioned in `ORIGINAL_REQUEST.md` (which historically ran with higher position sizes or 2-3x margin).
3. **Premature Stop-Outs**: The 1% stop loss parameter in `run_sim.py` caused immediate exits on SNDK (-5.44% on gap/bar), AXTI (-1.67%), and TXG (-2.25%) within 1-2 trading days due to daily price fluctuations exceeding 1%.
4. **Simulation Speed & Efficiency**: The 252-day run takes 5.55 seconds natively and uses 37 MB RAM because all price data is preloaded into a nested dict. This is efficient for single runs, but vectorized or batch calculation would be needed if running thousands of parameter permutations.

---

## 3. Caveats

1. **Single Parameter Set**: Baseline was executed with the exact parameters defined in `scratch/run_sim.py` (`initial_capital=100000`, `stop_loss_pct=1.0`, `profit_target_pct=12.0`, `start_date=2025-10-06`, `duration=252`).
2. **Execution Timing / Lookahead**: The simulation executes buys and sells on `close` of the signal day. In live trading (`autotrader.py`), orders are submitted for subsequent market execution.
3. **Slippage**: `slippage_mode` was `False` in baseline (per `run_sim.py` default).

---

## 4. Conclusion

1. **Current Baseline**: The current `scratch/run_sim.py` configuration delivers **+58.42% Total Return**, **36.36% Max Drawdown**, **25.0% Win Rate** (4 closed trades: 1 win, 3 losses, plus 1 active runner in TWST), **169.18 Profit Factor**, **1.23 Sharpe**, and **1.59 Sortino** over 252 trading days (2025-10-06 to 2026-10-06) beating SPY (+16.0%) by **+42.42% Alpha**.
2. **Core Discrepancies**:
   - `self.max_positions = 1` and `current_max_cap = total_equity * 0.03` severely bottleneck capital deployment (97% idle cash).
   - `profit_target_pct=12.0` is ignored in simulator logic.
   - `stop_loss_pct=1.0` is unrealistically tight compared to the 2x ATR / 5% rule in `autotrader.py`.
   - Chandelier trail multiplier in simulator maxes at 3.5x ATR, whereas `autotrader.py` allows up to 5.0x ATR for 100%+ runners.

---

## 5. Verification Method

To independently reproduce and verify this baseline:
```powershell
cd "c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1"
.\.venv\Scripts\python.exe scratch\run_sim.py
```
Expected output:
```
Total Return: 58.42%
Max Drawdown: 36.36%
Win Rate: 25.00%
```

To verify the full metrics dictionary, trade logs, and open positions:
```powershell
@'
import sys, os
sys.path.insert(0, os.path.abspath('.'))
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()
from datetime import date
from trading.services.historical_simulator import HistoricalSimulator
sim = HistoricalSimulator(initial_capital=100000, stop_loss_pct=1.0, profit_target_pct=12.0, strategy_type='mega')
res = sim.run_simulation(start_date=date(2025, 10, 6), duration_days=252)
for k, v in res.items():
    if k not in ('equity_curve', 'trade_log'):
        print(f"{k}: {v}")
'@ | .\.venv\Scripts\python.exe
```

Invalidation conditions:
- Changes to price data in SQLite `PriceData` table for 2024-10-07 to 2026-10-06.
- Modifications to `historical_simulator.py` sizing caps (`0.03`) or `max_positions = 1`.
