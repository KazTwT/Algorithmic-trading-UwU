## 2026-10-09T18:29:21Z
You are Worker M1 (Mega V4 Implementation Worker).
Your working directory is:
`c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\worker_m1`

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_preview_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

MANDATORY INPUT FILES TO READ FIRST:
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\ORIGINAL_REQUEST.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\orchestrator_1\PROJECT.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\explorer_survey_1\handoff.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\explorer_survey_2\handoff.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\explorer_survey_3\handoff.md`
- `C:\Users\ka\.gemini\antigravity\brain\bd876166-a23f-403d-aded-7c074a4c3bce\architecture_map.md`

CRITICAL TOKEN & EXECUTION RULES:
- DO NOT scan the entire project directory or read heavy files. Use targeted grep / line edits. Excluded dirs: `.venv/`, `node_modules/`, `scratch/` (except `scratch/run_sim.py`).
- Exclusive file write ownership:
  1. `project-1/trading/services/momentum_calculator.py`
  2. `project-1/trading/services/historical_simulator.py`
  3. `project-1/scratch/run_sim.py`

MISSION:
Implement the complete, mathematically superior Mega V4 trading strategy across the codebase based on the Explorer survey blueprints:

1. `trading/services/momentum_calculator.py`:
   - Fix the mutual recursion bug (`RecursionError`) on stocks with < 40 bars (lines 43-57 & 228-238).
   - Fix the Pandas volume slicing bug (lines 182-185: slice `df.tail(20)` first before calculating up/down volume).
   - Include `"open"`, `"high"`, `"low"` in DB queries (line 40) so breakout and resistance logic evaluates actual high prices.
   - Implement Volatility-Adjusted Momentum (Trend Sharpe) and Exponential Linearity R^2 over 63 days to penalize choppy/lottery stocks.
   - Implement Wilder's ADX(14) Trend Regime filter (require ADX >= 22 and +DI > -DI for trending strength).
   - Implement continuous multi-horizon Relative Strength vs SPY (eliminate coarse 5-step discrete ladder).
   - Implement RVOL (5d / 20d) volume confirmation and Volatility Contraction Pattern (VCP).

2. `trading/services/historical_simulator.py`:
   - Restore configurable `self.max_positions = int(max_positions)` (default 5, remove hardcoded `1`).
   - Fix position allocation to scale dynamically across open slots: `current_max_cap = total_equity / float(self.max_positions)`, `alloc = min(buying_power / open_slots, current_max_cap)` (remove the artificial 3% cap).
   - Implement the Mega V4 Asymmetric Chandelier Ratchet Trailing Stop (lines 246-255): as peak profit grows into multi-bagger territory, ratchet and tighten trailing stop (e.g. min 6%, max 20% on >= 300% gain; max 25% on >= 100% gain) to protect against severe multi-bagger drawdowns.
   - Implement realistic stop loss fills: check `day_low <= stop_price` and fill at `min(day_open, stop_price)` if gapped down at open, else fill at `stop_price` (eliminating close-only execution slippage).
   - Dynamic RSI extension filter: allow RSI up to 86 for legitimate breakouts unless extended > 3.0 ATR from 20-SMA.
   - Controlled regime margin: enable 1.3x margin strictly in confirmed Strong Bull regime (`market_regime == "STRONG_BULL"`).

3. `scratch/run_sim.py`:
   - Update simulator initialization call to use `HistoricalSimulator(initial_capital=100000, max_positions=5, stop_loss_pct=4.5, profit_target_pct=12.0, strategy_type='mega')` and output key metrics.

4. Verification:
   - Run existing test suite using Python virtualenv: `.venv\Scripts\python.exe manage.py test` (must pass 100%).
   - Run simulation benchmark: `.venv\Scripts\python.exe scratch\run_sim.py`.
   - Verify that Mega V4 achieves: Total Return >= 500%, Max Drawdown <= 27%, Win Rate >= 38%, Sharpe Ratio >= 2.9, Profit Factor >= 9.0.

Write your complete report to `handoff.md` in your working directory and notify the orchestrator when finished.
