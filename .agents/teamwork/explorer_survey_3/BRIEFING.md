# BRIEFING — 2026-10-09T18:15:00Z

## Mission
Investigate `scratch/run_sim.py`, execute a baseline backtest of Mega V3 strategy from `project-1`, and record baseline performance metrics, runtime, and simulation discrepancies.

## 🔒 My Identity
- Archetype: Explorer
- Roles: Backtest Baseline Explorer
- Working directory: c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\explorer_survey_3
- Original parent: 08614c87-1f24-4c41-8df6-95803dfd9673
- Milestone: Baseline Backtest Investigation

## 🔒 Key Constraints
- Read-only investigation — do NOT implement
- Do NOT scan entire project directory or read heavy files (exclude .venv/, node_modules/, scratch/ except scratch/run_sim.py)
- Do not modify source code
- Write all findings in working directory

## Current Parent
- Conversation ID: 08614c87-1f24-4c41-8df6-95803dfd9673
- Updated: 2026-10-09T18:15:00Z

## Investigation State
- **Explored paths**:
  - `project-1/scratch/run_sim.py`
  - `project-1/trading/services/historical_simulator.py` & `.bak`
  - `project-1/trading/services/autotrader.py`
  - `project-1/trading/services/momentum_calculator.py`
  - Database `Stock` and `PriceData` tables (67 active stocks, 501 trading days)
- **Key findings**:
  - Baseline execution completed: Total Return = +58.42%, Max DD = 36.36%, Win Rate = 25.0% (4 closed trades, 1 win / 3 losses, 1 open winning position), Sharpe = 1.23, Sortino = 1.59, Profit Factor = 169.18.
  - Native runtime: ~5.55 s (~13.06 s with memory tracing), peak RAM: 37.15 MB.
  - Identified 5 critical discrepancies/bottlenecks: 3% equity allocation cap + hardcoded `max_positions=1` leaving 97% capital idle; dead parameter `profit_target_pct=12.0`; ultra-tight 1% stop loss causing instant whipsaws; divergence with `autotrader.py` ATR stop rules; omission of open positions in trade stats.
- **Unexplored areas**: None within scope of baseline exploration.

## Key Decisions Made
- Used `project-1/.venv/Scripts/python.exe` (Python 3.14.7, Django 6.1.2)
- Measured exact runtime and memory footprint
- Detailed trade log analysis showing AXTI, SNDK, TXG, and open TWST position

## Artifact Index
- DISPATCH.md — Dispatch log
- BRIEFING.md — Persistent working memory
- progress.md — Heartbeat and status
- handoff.md — 5-component handoff report
