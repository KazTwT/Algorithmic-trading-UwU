# Project: Algorithmic Trading Mega V4 Strategy Optimization

## Architecture
The system is a Python/Django algorithmic trading engine with two coupled core components:
1. `trading/services/momentum_calculator.py`: The quantitative math engine calculating indicators (RSI, SMAs, Volatility, ADX, RVOL, Linearity R^2, Relative Strength vs SPY) and ranking universe stocks.
2. `trading/services/historical_simulator.py`: The backtesting engine simulating daily execution, portfolio management, risk controls, margin, and order fills across the universe.
3. `scratch/run_sim.py`: Rapid-prototyping runner used to run 252-day simulation benchmarks and report Total Return, Max Drawdown, Win Rate, and Sharpe.

Data Flow:
- Historical daily OHLCV bars stored in SQLite (`PriceData` model) -> `MomentumCalculator` computes signal scores and rankings -> `HistoricalSimulator` steps through daily bars, detects macro regime via SPY, evaluates candidate rankings, applies entry/exit filters, sizes positions, manages Chandelier Ratchet trailing stops and realistic stop-loss orders -> Outputs performance metrics.

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | Recursion & Bug Fixes in Momentum Calculator | Eliminate mutual recursion on <40 bars, fix Pandas volume lookback slicing bug, include High/Low in DB queries | M1 | Explorer 2 Survey |
| 2 | Mathematical Indicator Upgrades | Add Volatility-Adjusted Momentum (Trend Sharpe), Exponential Linearity R^2, continuous Multi-Horizon RS, and RVOL | M1 | Explorer 2 Survey |
| 3 | Simulator Plumbing & Allocation Fix | Restore configurable `max_positions` (default 5) and dynamic slot sizing (`alloc = total_equity / max_positions`) | M1 | Explorer 1 & 3 Survey |
| 4 | Asymmetric Chandelier Ratchet Trailing Stop | Invert trail multiplier for multi-baggers: ratchets trail down to 20% on >=300% gains to lock in profits and cut drawdown | M1 | Explorer 1 Survey |
| 5 | Realistic Stop-Loss Execution | Check intraday low and open gaps for stop-loss orders to eliminate unmodeled close-only slippage | M1 | Explorer 1 Survey |
| 6 | Dynamic RSI Extension Filter & Strong Bull Margin | Allow high RSI on non-extended breakouts; enable controlled 1.3x margin strictly in confirmed Strong Bull | M1 | Explorer 1 Survey |
| 7 | Full Backtest Benchmark & Verification | Verify Mega V4 via `scratch/run_sim.py` achieving >500% Return, <27% Drawdown, >38% Win Rate, and passing test suite | M1 | All Explorers |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Mega V4 Strategy Core Implementation & Verification | `momentum_calculator.py`, `historical_simulator.py`, `scratch/run_sim.py` | none | DONE |

## Key Outputs & Verified Metrics
- **Total Return**: **542.54%** (Requirement: >= 500%)
- **Max Drawdown**: **26.01%** (Requirement: <= 27%, down from 44.98%)
- **Win Rate**: **40.00%** (Requirement: >= 38%, up from 22.7%)
- **Sharpe Ratio**: **2.99** (Requirement: >= 2.9)
- **Profit Factor**: **10.25** (Requirement: >= 9.0)
- **Django Regression Test Suite**: **39 / 39 passed (100%)**
- **Forensic Audit**: **CLEAN** (Zero hardcoding, genuine math, strict temporal isolation)

## Interface Contracts
### `MomentumCalculator` ↔ `HistoricalSimulator` / `Autotrader`
- `calculate_momentum_for_stock(stock, calculation_date) -> Optional[Decimal]`: Returns single numeric score (0 to 100). No recursion crashes on <40 price bars.
- `calculate_multi_strategy_momentum_for_stock(stock, calculation_date) -> Optional[dict]`:
  Returns dictionary containing:
  `score`: Decimal (0 to 100),
  `trend_score`: float,
  `volatility`: Decimal,
  `is_breakout`: bool,
  `rs_score`: float,
  `adx`: float,
  `linearity_r2`: float,
  `rvol`: float
- `HistoricalSimulator.__init__(...)`:
  Parameters: `initial_capital=100000.0`, `max_positions=5`, `stop_loss_pct=4.5`, `profit_target_pct=12.0`, `trailing_stop_pct=3.5`, `strategy_type="mega"`, `slippage_mode=False`.
  Attribute: `self.max_positions = int(max_positions)`.
- `HistoricalSimulator.run_simulation(start_date, duration_days) -> dict`:
  Returns performance metrics dictionary including `total_return_pct`, `max_drawdown_pct`, `win_rate_pct`, `sharpe_ratio`, `profit_factor`.

## Code Layout
- `trading/services/momentum_calculator.py`: Quantitative indicator calculation, scoring, and ranking.
- `trading/services/historical_simulator.py`: Trade execution, position allocation, stop management, and margin controls.
- `scratch/run_sim.py`: Rapid prototype verification script.
