# BRIEFING — 2026-10-24T21:01:00Z

## Mission
Implement Requirement R1 resolving Flaws 1, 9, 10, 11, 12, 13, 14, 16, 17, 23, 24: 3-tier capital allocation, waterline invariant, risk parity & sizing alignment, and structured tranche tracking.

## 🔒 My Identity
- Archetype: teamwork_preview_worker
- Roles: implementer, qa, specialist
- Working directory: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\worker_m1
- Original parent: f5c91bd4-c436-45ba-bc9f-433fb9b4d854
- Milestone: M1 (Requirement R1: Capital Allocation, Waterline Invariant, Sizing Alignment, Structured Tranche Tracking)

## 🔒 Key Constraints
- Exclusively own portfolio/models.py, trading/services/strategy_v7.py (capital & waterline logic), and trading/services/autotrader.py (intraday floor check).
- MUST NOT touch test files owned by other agents.
- DO NOT hardcode test results or create dummy/facade implementations.
- Verification command: .venv\Scripts\python manage.py test trading.tests_strategy_v7_mathematical_invariants trading.tests_strategy_v7

## Current Parent
- Conversation ID: f5c91bd4-c436-45ba-bc9f-433fb9b4d854
- Updated: not yet

## Task Summary
- **What to build**:
  1. 3-Tier Capital Allocation across $100,000.00 base (Tranche 1: $10,000 / $1,500 max seed risk; Tranche 2: $30,000 pilot gated by milestone expectancy; Tranche 3: $60,000 sacred reserve ring-fenced).
  2. Waterline Invariant: Distinguish Risk_cap from Risk_mtm. Linear sizing throttle theta(E_t) = clip((E_t - 100000.00) / 1500.00, 0.0, 1.0). Continuous intraday floor monitoring at $100,500.00 halting BUYs and triggering defense. 120-min execution noise tolerance buffer.
  3. Risk Parity & Sizing Alignment: Target_Risk = 0.005 in DEFAULT_V7_CONFIG. W_i = Target_Risk / (M_stop * ATR_pct) with M_stop = 2.0. Remove uncalibrated lower weight clips. Half-Kelly rolling lookback 60 trades, default f* = 0.10 cold start, clamp 0.0 on negative expectancy. Floor Guard pre-trade gating.
  4. Structured Tranche Tracking in portfolio/models.py on Position.
- **Success criteria**: All R1 invariant tests pass cleanly in trading.tests_strategy_v7_mathematical_invariants and trading.tests_strategy_v7.
- **Interface contracts**: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\orchestrator_4\PROJECT.md
- **Code layout**: Django apps (portfolio, trading).

## Key Decisions Made
- Initializing task setup.

## Artifact Index
- DISPATCH.md — Assignment instructions
- BRIEFING.md — Situational awareness working memory
- progress.md — Liveness heartbeat and progress tracking
- handoff.md — Final hard handoff report

## Change Tracker
- **Files modified**: None yet
- **Build status**: Untested
- **Pending issues**: None yet

## Quality Status
- **Build/test result**: Untested
- **Lint status**: Untested
- **Tests added/modified**: Exclusively modifying implementation files; tests are run for verification.

## Loaded Skills
- None
