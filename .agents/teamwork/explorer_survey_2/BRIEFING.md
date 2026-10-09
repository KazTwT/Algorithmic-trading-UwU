# BRIEFING — 2026-10-09T18:14:00Z

## Mission
Deeply investigate `trading/services/momentum_calculator.py` in `project-1`, analyzing all mathematical indicators, weaknesses/numerical instability, edge cases, and proposing concrete additions for Mega V4.

## 🔒 My Identity
- Archetype: Explorer
- Roles: Momentum Calculator Explorer, Mathematical & Algorithmic Analysis
- Working directory: c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\explorer_survey_2
- Original parent: 08614c87-1f24-4c41-8df6-95803dfd9673
- Milestone: Investigation and Architecture Analysis for Mega V4

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify source code
- Do NOT scan entire project directory or read heavy files (exclude .venv/, node_modules/, scratch/)
- Write all findings and handoff report inside working directory (.agents/teamwork/explorer_survey_2)

## Current Parent
- Conversation ID: 08614c87-1f24-4c41-8df6-95803dfd9673
- Updated: 2026-10-09T18:14:00Z

## Investigation State
- **Explored paths**: `trading/services/momentum_calculator.py`, `historical_simulator.py`, `strategy_engine.py`, `trading/models.py`, `trading/views.py`, `scratch/run_sim.py`
- **Key findings**:
  1. Mutual infinite recursion bug between `calculate_multi_strategy_momentum_for_stock` and `calculate_momentum_for_stock` when prices < 40.
  2. Up/down volume pandas slicing bug: `.tail(20)` called on filtered series across all history rather than bounded trailing 20-day window.
  3. Intraday `high` omitted from `.values("date", "close", "volume")` query, crippling breakout detection.
  4. Phantom volatility normalization: `ann_vol` calculated but never used in scoring formula.
  5. Scale mismatch in bulk ranking between local 0-100 scores and API 0-1 decimal returns.
  6. Discontinuous cliff-edge step function for SPY relative strength.
  7. Hardcoded `is_dip_buy = False` and `is_trend_leader = False`.
  8. Unsynchronized filter logic between `momentum_calculator.py` and `historical_simulator.py`.
- **Unexplored areas**: None within the scope of Momentum Calculator.

## Key Decisions Made
- Fully documented all 10 mathematical and structural issues in `handoff.md`.
- Formulated 7 concrete mathematical enhancements for Mega V4 (Volatility-adjusted Sharpe momentum, $R^2$ trend linearity, ADX regime filter, continuous multi-horizon RS, RVOL 5d/20d, VCP breakout pattern).

## Artifact Index
- DISPATCH.md — Stored instructions
- BRIEFING.md — Persistent context & state
- progress.md — Liveness heartbeat & step tracking
- handoff.md — Complete 5-component handoff report
