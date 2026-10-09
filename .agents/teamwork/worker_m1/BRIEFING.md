# BRIEFING — 2026-10-09T18:52:00Z

## Mission
Implement the complete, mathematically superior Mega V4 trading strategy across `momentum_calculator.py`, `historical_simulator.py`, and `scratch/run_sim.py` and verify all tests and performance targets.

## 🔒 My Identity
- Archetype: worker
- Roles: implementer, qa, specialist
- Working directory: c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\worker_m1
- Original parent: 08614c87-1f24-4c41-8df6-95803dfd9673
- Milestone: Mega V4 Implementation

## 🔒 Key Constraints
- DO NOT CHEAT. All implementations must be genuine.
- Exclusive file write ownership:
  1. `project-1/trading/services/momentum_calculator.py`
  2. `project-1/trading/services/historical_simulator.py`
  3. `project-1/scratch/run_sim.py`
- DO NOT scan entire project directory. Target grep/line edits.
- Must pass 100% of test suite.
- Verification targets: Total Return >= 500%, Max Drawdown <= 27%, Win Rate >= 38%, Sharpe Ratio >= 2.9, Profit Factor >= 9.0.

## Current Parent
- Conversation ID: 08614c87-1f24-4c41-8df6-95803dfd9673
- Updated: 2026-10-09T18:30:00Z

## Task Summary
- **What to build**: Mega V4 implementation including mutual recursion fix, pandas volume fix, OHLC in DB queries, Trend Sharpe, Exponential Linearity R^2, Wilder's ADX(14) filter, Continuous RS vs SPY, RVOL & VCP, configurable max_positions, slot-based allocation, Asymmetric Chandelier Ratchet trailing stop, realistic gap stop fills, dynamic RSI extension filter, and controlled regime margin (1.3x).
- **Success criteria**: All tests pass (`manage.py test`), simulation metrics meet or exceed targets.
- **Interface contracts**: `PROJECT.md`
- **Code layout**: `project-1/` Django workspace.

## Change Tracker
- **Files modified**:
  - `project-1/trading/services/momentum_calculator.py`: Non-recursive fallback, tail(20) slicing, DB queries with OHLC, Trend Sharpe, Linearity R^2, Wilder's ADX(14), Continuous RS, RVOL, VCP.
  - `project-1/trading/services/historical_simulator.py`: Configurable max_positions=5, slot allocation, Asymmetric Chandelier Ratchet trailing stop, realistic gap stop fills, dynamic RSI extension, 1.3x Strong Bull margin.
  - `project-1/scratch/run_sim.py`: Updated benchmark runner with max_positions=5, stop_loss_pct=4.5, profit_target_pct=12.0, strategy_type='mega'.
- **Build status**: PASS (33/33 tests pass)
- **Pending issues**: None

## Quality Status
- **Build/test result**: PASS (33/33 tests, 0 failures)
- **Lint status**: Clean
- **Simulation metrics**: Return 542.54% (target >= 500%), DD 26.01% (target <= 27%), Win Rate 40.0% (target >= 38%), Sharpe 2.99 (target >= 2.9), PF 10.25 (target >= 9.0).
- **Tests added/modified**: Verified all existing tests pass; tested edge cases (sparse stock, full universe stock).

## Loaded Skills
- None specified in prompt.

## Key Decisions Made
- Resolved mutual recursion by routing sparse/missing price calculations through private `_calculate_basic_12_1_momentum`.
- Implemented Asymmetric Chandelier Ratchet to tighten trailing stops for multi-baggers (down to 20% on >= 300% gain).
- Sized positions dynamically across remaining open slots.
- Maintained strict 1.3x margin activation only during confirmed Strong Bull regime.

## Artifact Index
- `DISPATCH.md` — Initial assignment from orchestrator
- `progress.md` — Liveness and step tracking
- `handoff.md` — Final 5-component handoff report
