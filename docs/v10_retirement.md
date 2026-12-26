# V10.1 retirement (2026-12-25)

Strategy V10.1 — the cash-only leveraged-ETF rotation over QQQ, TQQQ, QLD and
BIL — was retired on 2026-12-25. V8 is the only engine; the strategy lineage is
**V8 → V9** (V9 is the new candidate, paper/shadow only until promoted).

## What was removed

- **Services:** `strategy_v10.py`, `engine_v10.py`, `v10_simulator.py`,
  `v10_history.py`, `multi_slot.py`, `overnight_execution.py`,
  `overnight_policy.py`.
- **Management commands:** `seed_v10_history`, `run_v10_paper_cycle`,
  `overnight_preflight`, `v10_readiness`.
- **UI:** the V10.1 strategy card and selector in Settings, the V10.1 rotation
  desk on the legacy dashboard, the V10.1 signals desk copy, the V10.1
  how-it-works page, and the V10.1 simulator surface.
- **Settings:** `STRATEGY_CHOICES` no longer offers `v10`; the default is `v8`.
  Any stored `v10` designation is mapped to `v8` by a reversible migration.
- **Tests:** V10.1-only test modules were deleted; shared tests were rewritten
  against V8.

## What was kept

- Historical research artifacts are kept and labelled retired:
  `docs/strategy_v10_scorecard.md`, `docs/23-5-overnight.md`,
  `docs/23-5-execution-economics.md`, `docs/overnight-asymmetry.md`.
- The V8 book, its settings, its panel and its forward test were not touched.

## Why

V10.1 was superseded by V8 as the production book (live since 2026-12-21) and
by V9 as the candidate. Keeping a second selectable engine meant two code
paths, two data pipelines and two sets of risk rules to audit; retiring it
removes the dead surface and the risk of a V10.1 book being selected or traded
by accident.

## Reversibility

The retirement landed in commit `2320ad16` (`refactor(v10): retire V10.1 — V8
is the only engine`) and the follow-up cleanup commit (`refactor(v10): delete
the retired V10.1 modules, templates and tests`). The removed modules and
templates are recoverable from git history; the settings migration is
reversible.
