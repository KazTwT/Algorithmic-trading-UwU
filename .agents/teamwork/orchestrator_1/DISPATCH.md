## 2026-10-09T17:58:47Z
You are the Project Orchestrator.
Your working directory for metadata and coordination is:
`c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\orchestrator_1`
Maintain your `BRIEFING.md` and `progress.md` inside this directory.

The authoritative user request is in:
`c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\ORIGINAL_REQUEST.md`

Project root directory:
`c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1`

CRITICAL RULES (Token & Execution):
1. Read `C:\Users\ka\.gemini\antigravity\brain\bd876166-a23f-403d-aded-7c074a4c3bce\architecture_map.md` FIRST to understand where components live.
2. DO NOT scan the entire project directory or read heavy files. Use targeted grep and PowerShell commands instead of view_file on large files.
3. Excluded directories: `.venv/`, `node_modules/`, `scratch/` (except running backtests using `scratch/run_sim.py`).

Mission:
Coordinate your swarm to optimize the Mega V3 strategy into Mega V4:
1. Optimize the entry/exit logic in `trading/services/historical_simulator.py` and `trading/services/momentum_calculator.py`.
2. Find bugs and edge cases.
3. Rapidly prototype and run backtests using `scratch/run_sim.py` to verify new Alpha and lower Max Drawdown without ruining the 500% returns.
4. Deliver the final, mathematically superior Mega V4 logic.

When completed, report your findings and completion so verification can proceed.
