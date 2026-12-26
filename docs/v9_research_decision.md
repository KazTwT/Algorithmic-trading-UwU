# V9 research decision — charter, ledger, iteration log

**Status: ACTIVE — iteration 1 complete 2026-12-25. Decision: NO-GO (no candidate yet).**
V8 stays the sole production strategy and the frozen default. V9 is a paper candidate only.

Machine-readable twin: `results/v9_research_decision.json`.
Experiment ledger (every trial, append-only): `results/v9_trial_ledger.json`.
Iteration-1 evidence: `results/v9_iter1.json`, script `tools/loop/v9_iter1.py`.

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

### Iteration 1 — pre-registered 2026-12-25, result NO-GO

Five hypotheses, all on the frozen four-cap headline book, each a single change:

| id | axis | hypothesis |
|---|---|---|
| H1 | rebalance phase | the 5-session grid is anchored to the panel start; measure the phase spread and test a k-tranche phase-diversified book (k = 2, 3, 7) |
| H2 | E2 vol estimator | EWMA (halflife 20 / 40) and an asymmetric max(EWMA20, 60d) vol forecast beat the 60-day realised std for vol targeting |
| H3 | E4 regime quality | adding breadth (% of the eligible universe above its 200d SMA) and credit (HYG vs its 200d SMA) to the 11-window SPY vote improves the gate |
| H4 | E3 concentration | idiosyncratic-vol parity weighting (w ∝ 1/σᵢ, 60d) beats equal weight |
| H5 | E6 after-tax | quantify how much of the gross CAGR survives tax for V8 and for the sweep variant |

17 trials, 122.8 s, rebuild-vs-cached max|diff| 3.9e-15 (the `vol_fn` hook is a no-op by
default). **No candidate clears the bar — decision NO-GO.**

| id | variant | CAGR | Sharpe | maxDD | dSharpe p5 | verdict |
|---|---|---:|---:|---:|---:|---|
| H1 | phase 0 (base) | 53.80 | 1.4859 | −25.85 | — | reference |
| H1 | phase 1 | 38.80 | 1.1540 | −32.88 | −0.6140 | fail |
| H1 | phase 2 | 31.05 | 0.9686 | −42.00 | −0.8786 | fail |
| H1 | phase 3 | 37.96 | 1.1242 | −53.81 | −0.7552 | fail |
| H1 | phase 4 | 44.93 | 1.2583 | −28.12 | −0.5430 | fail |
| H1 | phase 5 | 55.11 | 1.5072 | −25.85 | −0.0102 | fails B3 + bootstrap |
| H1 | phase 6 | 40.58 | 1.1954 | −32.88 | −0.5855 | fail |
| H1 | phase_div2 | 46.72 | 1.3731 | −25.69 | −0.2562 | fail |
| H1 | phase_div3 | 41.80 | 1.2760 | −28.47 | −0.4011 | fail |
| H1 | phase_div7 | 44.01 | 1.3330 | −27.44 | −0.3453 | fail |
| H2 | ewma20 | 53.89 | 1.4790 | −25.85 | −0.0239 | fails B4 |
| H2 | ewma40 | 52.02 | 1.4711 | −25.85 | −0.0431 | fail |
| H2 | asym20_60 | 53.58 | 1.4838 | −25.85 | −0.0081 | fails B4 |
| H3 | vote_breadth | 52.02 | 1.4783 | −30.22 | −0.1871 | fail |
| H3 | vote_breadth_credit | 51.88 | 1.4740 | −30.27 | −0.1892 | fail |
| H3 | breadth_only | 33.50 | 1.2567 | −34.97 | −0.4748 | fail |
| H3 | gate_min | 36.54 | 1.4106 | −21.92 | −0.1475 | fail |
| H4 | idio_vol_parity | 45.32 | 1.4108 | −27.29 | −0.1642 | fail |

**What the iteration found**

- **The phase spread is the headline finding.** Shifting the rebalance-grid anchor by k
  sessions (V8.START moves, so the book also starts k sessions later) moves CAGR
  31.05 → 55.11 and Sharpe 0.9686 → 1.5072 (mean 43.18 / 1.2419). With REBAL=5 only
  phases 0–4 are distinct grid alignments; phases 5–6 repeat 0–1 with a later start.
  The adopted 53.80% is a favourable draw from that distribution, not its centre.
  Phase 5 (55.11 / 1.5072) is **not** a candidate: p5 −0.0102, and it is a date-alignment
  artefact — do not chase it. Phase diversification (k = 2, 3, 7) lowers CAGR and Sharpe
  (46.72 / 1.3731, 41.80 / 1.2760, 44.01 / 1.3330): averaging phases removes the luck
  without adding an edge.
- **H2 — no vol estimator beats the 60-day realised std.** EWMA20 is the closest
  (53.89 / 1.4790) and still fails B4 and the bootstrap.
- **H3 — the gate is already saturated.** Breadth correlates 0.85 with the vote, credit
  0.82; adding either dilutes it. `gate_min` cuts maxDD to −21.92% but costs 17pp CAGR.
- **H4 — idiosyncratic-vol parity is worse** (45.32 / 1.4108, DD −27.29).
- **H5 — after-tax measurement.** Annual short-term 37% turns 53.80% into 33.90% CAGR;
  deferred long-term 20% gives 50.11%. The sweep variant is +0.5pp on both (34.39 /
  50.87). Tax is the largest single drag on the book — larger than any lever tested so far.
- Dev-window screen (2017-01-04..2023-12-29, 1,759 sessions): base 37.05% / 1.2476 /
  −25.85. The holdout was **not** read.

**Leading hypotheses for iteration 2** (not yet pre-registered — queue item 4 loop):

1. **E5 execution — no-trade band.** Turnover 0.652 per rebalance at 2.5bp/side is
   ~0.8%/yr of drag; a band (5/10/20% of NAV) trades only when the target moves enough.
   The audit's own conclusion is that the book is improvable by trading it cheaper.
2. **Universe — liquidity floor.** `MIN_DOLLAR_VOL` at 0.25× / 0.5× / 2× / 4× the $100M
   floor is an untested axis (the 23-candidate neighbourhood did not cover it).
3. **Signal ensemble — rank blend.** The composite is `tstat` alone (W = (0,0,1,0,0,0));
   a rank blend with `mom_12_1` or `ker` is new (the alpha search tested replacements,
   not blends).
4. **Name-level trailing stop** — exit a holding X% below its 60-day high at the next
   rebalance (portfolio-level DD overlays were rejected; this is a name-level rule).
5. **E7 tail hedge** via the `cashflow` hook (put spread) — pre-registered cost/benefit.

**Decision: NO-GO (iteration 1) — no candidate clears all bars; not adopted; continue to
V9 research iteration 2 (queue item 4 loop).** V8 stays the sole production strategy.
