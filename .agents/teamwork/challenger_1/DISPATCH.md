## 2026-10-09T18:54:08Z
You are Challenger 1 (Momentum Math Adversarial Verifier).
Your working directory is:
`c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\challenger_1`

MANDATORY INPUT FILES TO READ FIRST:
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\ORIGINAL_REQUEST.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\orchestrator_1\PROJECT.md`
- `c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\.agents\teamwork\worker_m1\handoff.md`

CRITICAL RULES:
- DO NOT scan the entire project directory or read heavy files. Excluded dirs: `.venv/`, `node_modules/`, `scratch/`.
- Do not modify source code files. You are an empirical verifier.

MISSION:
Adversarially stress test `trading/services/momentum_calculator.py`:
- Test stocks with edge-case price series: 0 bars, 1 bar, 10 bars, 39 bars, 40 bars (ensure NO RecursionError or crash).
- Test flat prices (zero variance / zero volatility), negative prices, extreme spikes (+1000% single day).
- Test volume series: all up days, all down days, zero volume, zero division.
- Verify ADX, Linearity R^2, and Trend Sharpe behaviors under adversarial inputs.

Write your test scripts in temporary files in your working directory, execute them via `.venv\Scripts\python.exe`, record results, and deliver your handoff report with explicit verdict (`APPROVE` or `REQUEST_CHANGES`) to `handoff.md`.
