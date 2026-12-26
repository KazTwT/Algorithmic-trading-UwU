# V9 research decision — charter, ledger, iteration log

**Status: ACTIVE — iteration 1 pre-registered 2026-12-25. Decision: NO-GO (no candidate yet).**
V8 stays the sole production strategy and the frozen default. V9 is a paper candidate only.

Machine-readable twin: `results/v9_research_decision.json`.
Experiment ledger (every trial, append-only): `results/v9_trial_ledger.json`.

## 1. The binding bar (user directive — never lowered, never self-approved)

V9 must be **demonstrably better than V8 on every clause at once**:

| # | clause | operational test (full sample, net of costs) |
|---|---|---|
| B1 | net CAGR after realistic costs/financing/taxes > V8 | CAGR > 53.80% **and** > 52.50% under bill+1.5% financing |
| B2 | maxDD ≤ V8 | maxDD ≥ −25.85% (no deeper) |
| B3 | materially shorter / less severe flat & underwater stretches | ≥ 2 of {time underwater, longest underwater, worst rolling 12m} improve ≥ 20% relative, and none of the three is worse |
| B4 | Sharpe ≥ V8 | Sharpe ≥ 1.4859 |
| B5 | no worse cost / capacity / stress | turnover per rebalance ≤ V8; CAGR at 2× cost_bps ≥ V8's; COVID / 2022 / momentum-crash windows no worse than V8 |

A single-metric win is not enough. A candidate that clears all five also has to clear the
standing reject-if rule from the strategy-excellence program: paired stationary block
bootstrap of the Sharpe difference, **dSharpe p5 > 0** (2,000 draws, block 20, seed 20260101).
If no candidate clears every clause, the decision is **NO-GO** and the loop continues.

## 2. V8 baseline (frozen — `results/headline4_returns.csv`, 2,260 sessions)

2017-01-04 .. 2025-12-30. TOP_N=4, 3.50x gross ceiling, target vol 0.99, four beta caps
(SPY 0.95 / QQQ-res 1.25 / HYG-res 0.75 / IWM-res 0.50), financing 2.5% on the borrowed
part, 2.5bp/side, regime = 11-window SPY SMA vote clipped 0..1, signal = 60-day t-stat.

| metric | V8 |
|---|---|
| CAGR | 53.80% |
| Sharpe | 1.4859 |
| maxDD | −25.85% |
| vol | 32.52% |
| time underwater | 88.3% |
| longest underwater | 371 sessions (2021-09-08 → 2023-03-02) |
| worst rolling 12m / 6m / 3m | −11.67% / −20.59% / −17.84% |
| mean lev / mean cash weight | 1.475x / 23.4% |
| CAGR at bill+1.5% financing | 52.50% (Sharpe 1.4599) |
| stress: COVID 2020 / 2022 / momentum crash | −3.80% / +0.88% / +6.74% (DD −24.47%) |

## 3. Protocol (pre-registered)

- **Development window** 2017-01-04 .. 2023-12-29 (1,756 sessions) — hypotheses are formed
  and screened here.
- **Holdout** 2024-01-02 .. 2025-12-30 (504 sessions) — read **once** per candidate family,
  at the end of the iteration, never used to pick a variant.
- **Every trial is counted** in `results/v9_trial_ledger.json`; the deflated Sharpe is
  recomputed with the running N (Bailey & López de Prado 2014).
- **Parameter-neighbourhood flatness**: a candidate that only works at one parameter value
  is rejected.
- **Realistic costs**: 2.5bp/side base, 2× cost stress, financing bill+1.5% and bill+3.0%,
  after-tax measurement (short-term 37% / long-term 20%, no wash-sale modelling).
- **Never rerun a rejected idea unchanged.** The rejected archive is
  `results/STRATEGY_PROGRAM.md` + `results/trial_ledger.json` + the wiki's
  "What was tested and rejected" list.

## 4. Iteration log

### Iteration 1 — pre-registered 2026-12-25

Five hypotheses, all on the frozen four-cap headline book, each a single change:

| id | axis | hypothesis |
|---|---|---|
| H1 | rebalance phase | the 7-session grid is anchored to the panel start; measure the phase spread and test a k-tranche phase-diversified book (k = 2, 3, 7) |
| H2 | E2 vol estimator | EWMA (halflife 20 / 40) and an asymmetric max(EWMA20, 60d) vol forecast beat the 60-day realised std for vol targeting |
| H3 | E4 regime quality | adding breadth (% of the eligible universe above its 200d SMA) and credit (HYG vs its 200d SMA) to the 11-window SPY vote improves the gate |
| H4 | E3 concentration | idiosyncratic-vol parity weighting (w ∝ 1/σᵢ, 60d) beats equal weight |
| H5 | E6 after-tax | quantify how much of the gross CAGR survives tax for V8 and for the sweep variant |

Result: see `results/v9_iter1.json` and the JSON twin.
