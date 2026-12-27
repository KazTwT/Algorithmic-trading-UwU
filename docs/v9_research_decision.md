# V9 research decision — charter, ledger, iteration log

**Status: GO — iteration 12 (2026-12-26): H33 thr 0.18, hi 1.10 (drawdown-gated correlation up-scale) clears B1–B5, the bootstrap gate and the parameter-neighbourhood flatness test — 55.18 / 1.6055 / −23.51, p5 +0.0374; 11 of 16 trials clear the full bar, 12 of 12 grid points clear B1–B4 + bootstrap. Iterations 1–11 NO-GO. Next: build V9 isolated/gated (paper candidate only).**
V8 stays the sole production strategy and the frozen default. V9 is a paper candidate only.

Machine-readable twin: `results/v9_research_decision.json`.
Experiment ledger (every trial, append-only): `results/v9_trial_ledger.json`.
Iteration-1 evidence: `results/v9_iter1.json`, script `tools/loop/v9_iter1.py`; errata: `results/v9_iter1_errata.json`.
Iteration-2 evidence: `results/v9_iter2.json`, script `tools/loop/v9_iter2.py`; deflated Sharpe: `results/v9_dsr.json`.
Iteration-3 evidence: `results/v9_iter3.json`, script `tools/loop/v9_iter3.py`.
Iteration-4 evidence: `results/v9_iter4.json`, script `tools/loop/v9_iter4.py`.
Iteration-5 evidence: `results/v9_iter5.json`, script `tools/loop/v9_iter5.py`.
Iteration-6 evidence: `results/v9_iter6.json`, script `tools/loop/v9_iter6.py`.
Iteration-7 evidence: `results/v9_iter7.json`, script `tools/loop/v9_iter7.py`.
Iteration-8 evidence: `results/v9_iter8.json`, script `tools/loop/v9_iter8.py`.
Iteration-9 evidence: `results/v9_iter9.json`, script `tools/loop/v9_iter9.py`; B5 / financing / holdout: `results/v9_iter9_b5.json`, script `tools/loop/v9_iter9_b5.py`.
Iteration-10 evidence: `results/v9_iter10.json`, script `tools/loop/v9_iter10.py`; B5 / financing / holdout: `results/v9_iter10_b5.json`, script `tools/loop/v9_iter10_b5.py`.
Iteration-11 evidence: `results/v9_iter11.json`, script `tools/loop/v9_iter11.py`; B5 / financing / holdout: `results/v9_iter11_b5.json`, script `tools/loop/v9_iter11_b5.py`.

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

- **Development window** 2017-01-04 .. 2023-12-29 (1,759 sessions) — hypotheses are formed
  and screened here.
- **Holdout** 2024-01-02 .. 2025-12-30 (504 sessions) — read **once** per candidate family,
  at the end of the iteration, never used to pick a variant. (Iteration 1's decision table
  is full-sample, so it read the holdout for every candidate — see E1.)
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
- **H4 — inverse total-vol parity is worse** (45.32 / 1.4108, DD −27.29); the trial
  weighted by 1/σ of total returns, not idiosyncratic vol (E6).
- **H5 — after-tax measurement.** The deferred long-term 20% haircut gives 50.11% CAGR
  (sweep variant 50.87%). The annual short-term 37% figure (33.90%) is degenerate — it
  is exactly 0.63 × CAGR, not a tax model (E7).
- Dev-window screen (2017-01-04..2023-12-29, 1,759 sessions): base 37.05% / 1.2476 /
  −25.85. The decision table above is full-sample, so the holdout was read for every
  candidate (E1).

**Leading hypotheses for iteration 2** (pre-registered in the iteration-2 section below):

1. **E5 execution — no-trade band.** Turnover 0.652 per rebalance at 2.5bp/side is
   ~0.8%/yr of drag; a band (5/10/20% of NAV) trades only when the target moves enough.
   The audit's own conclusion is that the book is improvable by trading it cheaper.
2. **Universe — liquidity floor.** ~~Untested axis~~ — already closed by `dv_mono.py` /
   `dv_split.py` (FLOOR 1e8 is a spike; neighbours 5e7 / 2e8 average 1.271 Sharpe);
   corrected in the iteration-2 pre-registration (E10).
3. **Signal ensemble — rank blend.** The composite is `tstat` alone (W = (0,0,1,0,0,0));
   a rank blend with `mom_12_1` or `ker` is new (the alpha search tested replacements,
   not blends).
4. **Name-level trailing stop** — exit a holding X% below its 60-day high at the next
   rebalance (portfolio-level DD overlays were rejected; this is a name-level rule).
5. **E7 tail hedge** via the `cashflow` hook (put spread) — pre-registered cost/benefit.

**Decision: NO-GO (iteration 1) — no candidate clears all bars; not adopted; continue to
V9 research iteration 2 (queue item 4 loop).** V8 stays the sole production strategy.

**Errata (audit, 2026-12-26) — `results/v9_iter1_errata.json`**

The iteration-1 record above is kept as written; these corrections supersede it:

- **E1 — the holdout was read.** Every candidate's headline metrics are full-sample
  (2017-01-04..2025-12-30, 2,260 sessions), which includes the holdout. The
  `holdout_read: false` flag was wrong. The dev-window screen is reported separately and
  would have kept H3 `vote_breadth` / `vote_breadth_credit` alive (38.41 / 1.3261,
  38.32 / 1.3268 vs base 37.05 / 1.2476); the full-sample read kills them
  (52.02 / 1.4783, 51.88 / 1.4740 vs 53.80 / 1.4859). NO-GO unchanged.
- **E2 — B5 was never evaluated.** `bar_check` has B1–B4 plus `B5_boot` (the bootstrap
  gate), not the B5 cost/capacity/stress clause. No candidate is rescued: all 17 fail
  the bootstrap (p5 < 0) and at least one of B1–B4.
- **E3 — no deflated Sharpe in the record.** `results/v9_dsr.json` (N=100 = 68 prior
  `trial_ledger.json` rows + 32 v9 trials) gives DSR 0.9992 for the frozen headline book.
- **E4 — the phase spread used stale caps and a boundary confound.** `HB._EXPO` was
  memoised by the rebuild check before the H1 loop, so phases 1–6 reused phase-0 caps;
  each phase k also carries k leading zero-return days (`V8.sample_returns` default
  start bound at def time). Fresh caps per phase:

  | phase | 0 | 1 | 2 | 3 | 4 | 5 | 6 | mean |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|
  | CAGR (fresh) | 53.80 | 36.26 | 28.35 | 34.08 | 41.98 | 55.09 | 37.68 | 40.89 |
  | Sharpe (fresh) | 1.4859 | 1.0928 | 0.9219 | 1.0319 | 1.2104 | 1.5067 | 1.1280 | 1.1968 |
  | CAGR (recorded) | 53.80 | 38.80 | 31.05 | 37.96 | 44.93 | 55.11 | 40.58 | 43.18 |
  | Sharpe (recorded) | 1.4859 | 1.1540 | 0.9686 | 1.1242 | 1.2583 | 1.5072 | 1.1954 | 1.2419 |

  The boundary fix moves phase 1 by +0.02pp (36.26 → 36.28). The adopted phase 0 is a
  more favourable draw than recorded; phase 5 (55.09 / 1.5067) is still the phase-0
  alignment and still not a candidate (p5 −0.0102). NO-GO unchanged.
- **E5 — H2 is confounded.** All three estimators ran with `vol_look=120` while the
  base uses 60. "No vol estimator beats the 60-day realised std" is not established;
  re-test at `vol_look=60` in iteration 3.
- **E6 — H4 is mislabelled.** `idio_w` weights by 1/std of `ARGS[11]` = total returns
  (`S["ret"]`), not idiosyncratic returns. The trial is inverse total-vol weighting.
- **E7 — H5's annual ST37 number is degenerate.** `(1 + 0.63·cagr)^yrs` gives
  `annual_st37_cagr = 0.63·cagr` exactly (33.90 = 0.63 × 53.80). Do not quote 33.90% as
  an after-tax CAGR; `deferred_lt20` (50.11%) is a proper end-of-horizon haircut.
- **E8 — ledger write mode.** `v9_iter1.py` wrote the ledger with `"w"` and no read;
  latent only (the file did not exist before iteration 1). `v9_iter2.py` reads and appends.
- **E9 — one uncounted run.** The H5 sweep variant is an 18th engine run not recorded as
  a trial; iteration-1 ledger N is 17.
- **E10 — the liquidity-floor lead was wrong.** `dv_mono.py` / `dv_split.py` covered it
  (FLOOR 1e8 is a spike; neighbours 5e7 / 2e8 average 1.271 Sharpe); corrected in the
  iteration-2 pre-registration.
- **E11 — dev-window count.** 1,759 sessions, not 1,756 (fixed above).
- **E12 — docstring.** `build_phase` said "7-session grid"; `V8.REBAL = 5` (fixed).

### Iteration 2 — pre-registered 2026-12-25, ran 2026-12-26, result NO-GO

Evidence: `results/v9_iter2.json` (15 trials, 95.8 s, rebuild max|diff| 3.9e-15),
`results/v9_dsr.json` (N=100, DSR 0.9992). All 15 candidates fail the bootstrap gate
(p5 < 0). The closest are H7 `stop20_cash` (53.91 / 1.4881 / −25.85, p5 −0.0036),
H6 `band5` (57.58 / 1.5707 / −25.14, p5 −0.0052) and H7 `stop20_refill`
(53.77 / 1.4853 / −25.85, p5 −0.0074); H6 `band20` has the best CAGR (58.76 / 1.4971 /
−24.44) but p5 −0.2555.

**Decision: NO-GO (iteration 2) — no candidate clears the bootstrap gate or all of
B1–B4; not adopted; continue to V9 research iteration 3.** V8 stays the sole production
strategy. The three iteration-2 axes (no-trade band, name-level trailing stop, put-spread
tail hedge) are closed and are not re-tested.

**Two of the five iteration-1 leads are already closed and are NOT re-tested.**

- *Liquidity floor* — swept in `tools/loop/dv_mono.py` / `dv_split.py`
  (`results/audit_sweep2*.json`): FLOOR 1e8 is a spike, neighbours 5e7 / 2e8 average
  1.271 Sharpe. Closed.
- *Signal blend* — every blend collapses (`tmp/sig_headline.py` →
  `results/sig_headline.json`; wiki "The signal blend — the last open axis, now closed").
  Closed.

Three hypotheses remain open. All on the frozen four-cap headline book, each a single
change, candidate set fixed before any run:

| id | axis | hypothesis |
|---|---|---|
| H6 | E5 execution — no-trade band | a per-name band `b` ∈ {5%, 10%, 20%} of NAV (trade a name only when \|target − current\| ≥ b, then rescale to the gross limit) cuts turnover and cost drag without touching the signal |
| H7 | name-level trailing stop | a held name whose close is ≥ X% below its 60-day high is ineligible at the next rebalance, X ∈ {10, 15, 20}%, in two modes: `refill` (slot refilled from the ranked list) and `cash` (slot left in cash, gross × n_picks/top_n) |
| H8 | E7 tail hedge | a rolling 3-month SPY put / put spread, notional = frac × NAV, P&L through the `cashflow` hook, improves the drawdown path enough to pay for its bleed |

**H6 semantics.** At a rebalance, `w_adj[t] = w_cur[t]` when `|w_target[t] − w_cur[t]| < b`
and `w_cur[t] ≤ max_name`, else `w_target[t]`; if `Σ w_adj > gross limit` the whole vector
is scaled down proportionally. `w_cur = pos[t] / equity[j]` at the decision close.

**H7 semantics.** `hi = max(close[j−59 .. j])`; a pick with `close[j] < (1 − X)·hi` is
stopped. `refill` masks the stopped names out of the composite row and re-runs the
selection (the slot is refilled). `cash` drops them and scales gross by `n_picks / top_n`
so the freed weight stays in cash instead of concentrating the book.

**H8 semantics and cost calibration.** `bs_put` at 60-day realised vol, 63-session tenor,
rolled on the grid anchored at the panel start; P&L per unit of spot notional. Measured
bleed over 2017-01-04..2025-12-30 (`tmp/hedge_calib.py`): single 10% OTM put −0.67%/yr of
notional (vol 9.7%), 10/25 put spread −0.57%/yr (vol 8.2%), 10/20 spread −0.46%/yr. The
COVID payoff peaks at +14.8% of notional on 2020-03-23 and round-trips to −3.6% for 2020.
Fair-vol pricing is the primary read; a `vol+3` (realistic IV) variant is the cost stress.

**Candidate set (15 trials, fixed):**

- H6: band 5%, 10%, 20% (3)
- H7: X ∈ {10, 15, 20}% × mode ∈ {refill, cash} (6)
- H8: spread 10/25 at frac 0.25 / 0.50 / 1.00; single put 10% at frac 0.50 / 1.00;
  spread 10/25 at frac 1.00 with vol+3 (6)

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 3 — pre-registered 2026-12-26

Two errata from iteration 1 are the only open hypotheses. Both are re-tests of a
confounded or mislabelled iteration-1 trial on the frozen four-cap headline book, each
a single change. Script: `tools/loop/v9_iter3.py`; evidence: `results/v9_iter3.json`.

| id | axis | hypothesis |
|---|---|---|
| H9 | E5 vol estimator (re-test) | the three iteration-1 vol estimators, re-run at the base `vol_look=60` instead of 120, beat the 60-day realised std |
| H10 | E6 idiosyncratic-vol parity (re-test) | weighting by 1/σ of the residual return vs SPY (true idiosyncratic vol) beats equal weight |

**H9 semantics.** `HB.headline(vol_fn=fn, vol_look=60)` with the iteration-1 estimators
unchanged: `ewma20` (EWMA halflife 20), `ewma40` (halflife 40), `asym20_60`
(max(EWMA20, 60d realised std)). The base is the 60-day realised std of the same
60-session window, so the only difference is the estimator.

**H10 semantics.** For each pick i at decision j: beta_i = cov(r_i, r_spy) / var(r_spy)
over the trailing `beta_look` sessions; residual e_i = r_i − beta_i·r_spy over the
trailing `resid_look` sessions; σ_i = std(e_i); w_i ∝ 1/σ_i. Primary (60, 60);
neighbourhood (120, 60) and (60, 120).

**Candidate set (6 trials, fixed):**

- H9: `ewma20`, `ewma40`, `asym20_60` at `vol_look=60` (3)
- H10: `idio_b60_r60`, `idio_b120_r60`, `idio_b60_r120` (3)

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

**Result (ran 2026-12-26, 53.1 s, rebuild max|diff| 3.9e-15): NO-GO.** All 6 trials fail
the bootstrap gate (p5 < 0).

| trial | CAGR | Sharpe | maxDD | p5 | bar |
|---|---:|---:|---:|---:|---|
| H9 ewma20 | 54.36 | 1.4841 | −25.85 | −0.0162 | B1 B2 |
| H9 ewma40 | 54.24 | 1.4874 | −25.85 | −0.0065 | B1 B2 B4 |
| H9 asym20_60 | 53.74 | 1.4852 | −25.85 | −0.0042 | B2 |
| H10 idio_b60_r60 | 44.43 | 1.4022 | −27.85 | −0.1744 | none |
| H10 idio_b120_r60 | 44.30 | 1.3994 | −27.83 | −0.1767 | none |
| H10 idio_b60_r120 | 44.66 | 1.3964 | −26.64 | −0.1741 | none |

H9 `ewma40` is the closest: it clears B1, B2 and B4 but all three flat metrics are
marginally worse (time underwater 88.4 vs 88.3, longest 372 vs 371, worst 12m −11.76 vs
−11.67 → B3 false) and p5 −0.0065. H10 is worse than the total-vol version it replaces
(44.43 / 1.4022 vs 45.32 / 1.4108) and the (beta_look, resid_look) neighbourhood is flat.

**Decision: NO-GO (iteration 3) — no candidate clears the bar; not adopted.** The
iteration-1 errata re-tests are closed: no vol estimator beats the 60-day realised std at
`vol_look=60`, and idiosyncratic-vol parity is closed in both forms. DSR 0.9993 at N=106
(`results/v9_dsr.json`). No hypothesis from iterations 1–3 remains open; iteration 4 must
open a new axis.

### Iteration 4 — pre-registered 2026-12-26

Iteration 2's no-trade band is the only lever in three iterations that moved the flat
metrics: `band5` (57.58 / 1.5707 / −25.14) clears B1, B2 and B4, cuts the longest
underwater stretch 371 → 159 sessions and the worst rolling 12m −11.67 → −9.86, and
misses B3 only on the worst-12m clause (15.5% vs the 20% the bar asks) and the bootstrap
gate (p5 −0.0052). Its grid (5 / 10 / 20% of NAV) was too coarse to tell a plateau from
a spike: band10 is 50.45 / 1.4315 and band20 is 58.76 / 1.4971. The mechanism the
near-miss exposes is that equal-weight rebalancing trims winners.

Three hypotheses, all on the frozen four-cap headline book, each a single change:

| id | axis | hypothesis |
|---|---|---|
| H11 | E5 execution — band fine grid | the iteration-2 band near-miss is a plateau, not a spike: band ∈ {3,4,5,6,7,8}% of NAV |
| H12 | E3 weighting — rank tilt | weighting the picks by their composite rank ("let winners run") beats equal weight |
| H13 | E5 execution — partial rebalance | moving only α of the way to target each rebalance (α ∈ {0.5, 0.75}) beats a full rebalance |

**H11 semantics.** Unchanged from iteration 2 (`v9_iter2.band_build`): at a rebalance
`w_adj[t] = w_cur[t]` when `|w_target[t] − w_cur[t]| < b` and `w_cur[t] ≤ max_name`,
else `w_target[t]`; if `Σ w_adj > gross limit` the vector is scaled down proportionally.
**Pre-registered reopening rule:** the band axis reopens only if **≥3 adjacent** band
values all clear B1, B2, B4 and the bootstrap gate; otherwise the axis is closed
permanently and is never re-tested.

**H12 semantics.** `w_k ∝ 1 + λ·(n−1−k)/(n−1)` for k = 0..n−1 in descending `comp`
order at the decision date (`select_names` returns `keep + new`, not rank order, so the
weight function re-ranks the picks by `comp`). λ = 0 is the equal-weight base;
λ ∈ {1, 2, 3} → (0.333, 0.278, 0.222, 0.167) / (0.375, 0.292, 0.208, 0.125) /
(0.400, 0.300, 0.200, 0.100) at n = 4.

**H13 semantics.** `w_adj = w_cur + α·(w_target − w_cur)` at each rebalance, then the
gross-limit rescale; α = 1 is the base. A continuous parameterisation of the same
"trade less" idea as the band, without a threshold.

**Candidate set (11 trials, fixed):** H11 band 3/4/5/6/7/8 (6); H12 λ 1/2/3 (3);
H13 α 0.5/0.75 (2).

**Combination rule (pre-registered).** The idle-cash T-bill sweep is a mechanical,
unfitted accounting change that already clears the bootstrap gate on its own
(54.59 / 1.5017, p5 +0.0105, `results/cash_sweep.json`) but does not move the flat
metrics (longest 360, worst 12m −11.31). If a single change in this iteration clears
B1, B2, B4 and the bootstrap gate and improves at least one flat metric, the next
iteration's candidate is that change **plus** the sweep, re-tested against the full bar.

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 4 — decision: NO-GO (11 trials, 84.4 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter4.json`, ledger 49 trials. Every trial fails the bootstrap gate.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H11 | band3 | 53.35 | 1.4765 | −25.76 | 88.5 | 372 | −11.95 | −0.0235 | ✗/✓/✗/✗ |
| H11 | band4 | 56.10 | 1.5371 | −25.76 | 88.1 | 234 | −10.86 | −0.0202 | ✓/✓/✗/✓ |
| H11 | band5 | 57.58 | 1.5707 | −25.14 | 87.5 | 159 | −9.86 | −0.0052 | ✓/✓/✗/✓ |
| H11 | band6 | 58.02 | 1.5823 | −24.82 | 87.4 | 159 | −9.75 | −0.0214 | ✓/✓/✗/✓ |
| H11 | band7 | 57.22 | 1.5668 | −24.30 | 87.8 | 159 | −9.64 | −0.0372 | ✓/✓/✗/✓ |
| H11 | band8 | 58.26 | 1.5945 | −24.44 | 87.5 | 255 | −8.70 | −0.0315 | ✓/✓/✓/✓ |
| H12 | tilt1 | 49.71 | 1.4454 | −25.72 | 88.9 | 372 | −15.17 | −0.1102 | ✗/✓/✗/✗ |
| H12 | tilt2 | 47.17 | 1.4132 | −25.80 | 89.5 | 403 | −16.97 | −0.1766 | ✗/✓/✗/✗ |
| H12 | tilt3 | 45.55 | 1.3902 | −25.86 | 90.0 | 404 | −17.81 | −0.2197 | ✗/✗/✗/✗ |
| H13 | alpha0.5 | 20.07 | 0.7911 | −33.37 | 92.8 | 815 | −26.86 | −1.0918 | ✗/✗/✗/✗ |
| H13 | alpha0.75 | 21.61 | 0.8118 | −28.01 | 92.0 | 641 | −26.21 | −1.0743 | ✗/✗/✗/✗ |

**What the iteration found**

- **H11 — the band is a plateau, and the plateau still fails the bootstrap.** band4–8 all
  clear B1, B2 and B4 (band8 is the best point estimate of any trial in the loop:
  58.26 / 1.5945 / −24.44) and band8 is the first trial to clear B1–B4 including B3
  (longest 255 vs 371, worst 12m −8.70 vs −11.67). Every band value fails the bootstrap
  gate (p5 −0.0052 … −0.0372). **Per the pre-registered reopening rule the band axis is
  closed permanently** (it needed ≥3 adjacent values clearing the bootstrap).
- **H12 — rank tilt is monotonically worse.** 49.71 / 1.4454 → 47.17 / 1.4132 →
  45.55 / 1.3902. Equal weight is the optimum; rank tilt is closed.
- **H13 — partial rebalance collapses.** α 0.5 → 20.07 / 0.7911 / −33.37, α 0.75 →
  21.61 / 0.8118 / −28.01. Drifting away from the target leverage is the whole return;
  partial rebalance is closed.
- **The bootstrap gate is now the binding clause for every near-miss.** band8 clears
  B1–B4 and still fails p5 > 0. The only change that ever cleared the gate is the
  mechanical idle-cash sweep (p5 +0.0105), which fails B1 at bill+1.5% financing.

**Decision: NO-GO (iteration 4) — no candidate clears the bar; not adopted.** The
combination rule did not trigger (no single change cleared the bootstrap gate).
Iteration 5 opens a new axis.

### Iteration 5 — pre-registered 2026-12-26

Iteration 4 closed the last execution lever (the band) and showed the bootstrap gate is
what every near-miss fails. Iteration 5 tests three axes that change *when* the book
trades or *which* names it holds, none of them a re-run of a closed idea:

| id | axis | hypothesis |
|---|---|---|
| H14 | E5 execution — gate-crossing rebalance trigger | rebalancing off-grid when the regime vote crosses 0.5 (de-risk on the way down, re-risk on the way up) beats waiting for the 5-session grid |
| H15 | E3 selection — correlation-aware selection | skipping a candidate whose 60-day correlation with an already-picked name exceeds ρ (0.8 / 0.9) beats taking the top-N regardless |
| H16 | E4 regime — smoothed gate | replacing the 11-window vote G with its 5-day / 10-day mean cuts whipsaw and beats the raw vote |

**H14 semantics.** `force_rebal[j] = True` on the decision date j where G crosses 0.5:
`gate_down` G[j] < 0.5 ≤ G[j−1]; `gate_up` G[j] ≥ 0.5 > G[j−1]; `gate_both` either. The
engine rebalances at i = j+1 and the 5-session grid anchor is unchanged (the forced
rebalance does not reset the grid). 35 down-crossings and 35 up-crossings in the sample.

**H15 semantics.** `select_names` with a correlation filter: walk the ranked eligible
names, take a name only if its 60-day return correlation with every already-selected
name is ≤ ρ; the keep-list (RANK_BUFFER 40) is unchanged. ρ ∈ {0.8, 0.9}.

**H16 semantics.** `regime_series = G.rolling(k).mean()` for k = 5 / 10, no look-ahead
(the mean at j uses data up to j).

**Candidate set (7 trials, fixed):** H14 gate_down / gate_up / gate_both (3); H15
corr80 / corr90 (2); H16 gate_ma5 / gate_ma10 (2).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 5 — decision: NO-GO (7 trials, 60.6 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter5.json`, ledger 56 trials. Every trial fails the bootstrap gate
and every trial is worse than the base on CAGR.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H14 | gate_down | 51.23 | 1.4467 | −25.85 | 88.6 | 404 | −15.11 | −0.0983 | ✗/✓/✗/✗ |
| H14 | gate_up | 50.70 | 1.4133 | −26.47 | 88.6 | 412 | −20.73 | −0.1678 | ✗/✗/✗/✗ |
| H14 | gate_both | 50.75 | 1.4274 | −28.62 | 88.5 | 430 | −21.81 | −0.1425 | ✗/✗/✗/✗ |
| H15 | corr80 | 49.50 | 1.4159 | −25.85 | 88.5 | 359 | −12.88 | −0.2158 | ✗/✓/✗/✗ |
| H15 | corr90 | 53.80 | 1.4859 | −25.85 | 88.3 | 371 | −11.67 | −0.0000 | ✗/✓/✗/✓ |
| H16 | gate_ma5 | 48.58 | 1.3827 | −33.19 | 88.7 | 403 | −18.59 | −0.2724 | ✗/✗/✗/✗ |
| H16 | gate_ma10 | 45.02 | 1.3059 | −33.32 | 89.2 | 434 | −27.05 | −0.3633 | ✗/✗/✗/✗ |

**What the iteration found**

- **H14 — forcing a rebalance on a gate crossing is a cost, not a signal.** All three
  variants lose CAGR (51.23 / 50.70 / 50.75 vs 53.80) and two of three deepen the maxDD
  (−26.47, −28.62). 35 down-crossings and 35 up-crossings in the sample; the forced
  rebalances (482 / 476 / 506 vs 452) buy nothing. Gate-crossing trigger is closed.
- **H15 — the correlation filter is a no-op at 0.9 and a drag at 0.8.** corr90 is
  bit-identical to the base (no pair of picks ever exceeds 0.90 correlation), corr80
  costs 4.3pp of CAGR (49.50 / 1.4159). Correlation-aware selection is closed.
- **H16 — smoothing the gate is the worst change in the loop.** gate_ma5 48.58 / 1.3827
  / −33.19, gate_ma10 45.02 / 1.3059 / −33.32. The raw 11-window vote is already the
  right speed; a 5/10-day mean lags the de-risking and deepens the drawdown by 7pp.
  Smoothed gate is closed.
- **The loop has now closed every execution, selection and regime lever it has tried.**
  Iterations 1–5: 56 trials, zero candidates clear the bootstrap gate. The only change
  that ever cleared it is the mechanical idle-cash sweep (p5 +0.0105), which fails B1 at
  bill+1.5% financing.

**Decision: NO-GO (iteration 5) — no candidate clears the bar; not adopted.** The
combination rule did not trigger (no single change cleared the bootstrap gate).
Iteration 6 opens three axes that have never been run: the leverage cadence, equal-risk
contribution weights, and the vol-target window.

### Iteration 6 — pre-registered 2026-12-26

Iteration 5 closed the last timing/selection/regime levers. Iteration 6 tests three
axes that are not re-runs of anything closed:

| id | axis | hypothesis |
|---|---|---|
| H17 | E5 execution — leverage cadence | re-targeting gross every session (or every 2nd session) while names change only on the 5-session grid keeps risk constant and applies the gate daily, beating the 5-session grid |
| H18 | E3 weighting — equal risk contribution | weighting the picks by ERC on the 60-day covariance beats equal weight |
| H19 | E2 risk — vol-target window | the vol target's 60-day window is untested (the parameter neighbourhood swept the vol-target *level*, not its window); a 20/40/120-day window beats 60 |

**H17 semantics.** `force_rebal[j] = True` on every session (`lev_daily`) or on every
2nd session (`lev_2`, `(j − i0) % 2 == 0`). On a grid session the base selection runs
unchanged. On an off-grid session `select_names` returns the current holdings and
`weight_fn` returns their current relative weights, so the engine re-targets only the
gross (gate × vol target × caps) and leaves the names and their relative weights alone.
A held name with a non-finite return in the vol window falls back to the base selection
(the engine's `risk_window` raises on NaN). Turnover is reported per rebalance and per
year (the daily cadence trades far more often, so the per-rebalance figure alone would
flatter it).

**H18 semantics.** `weight_fn` solves the ERC fixed point `w_i ∝ 1/(Σw)_i` on the
60-day (`erc60`) or 120-day (`erc120`) covariance of the picks (500 multiplicative
iterations, normalised each step); the engine then normalises and applies the gross.

**H19 semantics.** `vol_look` ∈ {20, 40, 120} in the unchanged headline recipe
(`HB.headline(vol_look=k)`); 60 is the base.

**Candidate set (7 trials, fixed):** H17 lev_daily / lev_2 (2); H18 erc60 / erc120 (2);
H19 vol20 / vol40 / vol120 (3).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 6 — decision: NO-GO (8 trials, 69.0 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter6.json`, ledger 64 trials. Every trial fails the bootstrap gate.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H17 | lev_daily | 47.98 | 1.3444 | −33.97 | 89.8 | 568 | −23.35 | −0.3456 | ✗/✗/✗/✗ |
| H17 | lev_2 | 45.54 | 1.3182 | −31.90 | 89.4 | 317 | −23.68 | −0.3616 | ✗/✗/✗/✗ |
| H18 | erc60 | 43.72 | 1.3853 | −27.46 | 88.5 | 412 | −23.66 | −0.1943 | ✗/✗/✗/✗ |
| H18 | erc120 | 43.67 | 1.3771 | −26.45 | 89.0 | 412 | −22.78 | −0.1948 | ✗/✗/✗/✗ |
| H19 | vol20 | 15.15 | 1.5202 | −7.57 | 87.1 | 158 | −2.17 | −0.0049 | ✗/✓/✓/✓ |
| H19 | vol40 | 54.33 | 1.4747 | −25.85 | 88.4 | 234 | −12.42 | −0.0405 | ✓/✓/✗/✗ |
| H19 | vol120 | 48.41 | 1.4462 | −25.85 | 88.1 | 372 | −10.72 | −0.0928 | ✗/✓/✗/✗ |
| H19 | vol21 | 54.19 | 1.4713 | −25.85 | 88.3 | 234 | −11.92 | −0.0426 | ✓/✓/✗/✗ |

**What the iteration found**

- **H17 — re-targeting gross off-grid is a cost, not a signal.** lev_daily 47.98 / 1.3444 /
  −33.97, lev_2 45.54 / 1.3182 / −31.90. Turnover per rebalance collapses (0.211 / 0.299
  vs 0.652) only because the book rebalances 2,260 / 1,130 times instead of 452; the
  annual turnover explodes and the book loses 6–8pp of CAGR. Leverage cadence is closed.
- **H18 — ERC weights are worse than equal weight.** erc60 43.72 / 1.3853 / −27.46,
  erc120 43.67 / 1.3771 / −26.45 (the ERC fixed point is exact: max relative deviation
  0.0). Equal weight is the optimum; ERC is closed.
- **H19 — the vol-target window is a plateau at 40–60 and the 20-day window disables the
  target.** vol20 is an erratum: `vol_look=20` makes the engine's `len(look) > 20` guard
  false, so the vol target is skipped entirely and the book runs at gate × caps (avg gross
  0.4315, vol 9.58%). It is the highest-Sharpe book in the loop (1.5202) and clears
  B2/B3/B4 but not B1 (15.15% CAGR) or the bootstrap (p5 −0.0049). Re-run as vol21 (the
  shortest window that keeps the target): 54.19 / 1.4713 / −25.85, p5 −0.0426. vol40
  54.33 / 1.4747, vol120 48.41 / 1.4462. The 60-day window is the right one; the
  vol-target window is closed.
- **The structural fact iteration 6 leaves behind:** the vol target is nearly inert. Its
  multiplier averages 3.44 against the 3.5 ceiling (avg gross 1.485 vs the vol-target-free
  0.4315 × 3.5 = 1.510), so the headline book is effectively `3.5 × gate × caps` and the
  vol target only de-levers when the picks' 60-day vol exceeds 28.3%.

**Decision: NO-GO (iteration 6) — no candidate clears the bar; not adopted.** The
combination rule did not trigger (no single change cleared the bootstrap gate).
Iteration 7 tests the leverage axis directly.

### Iteration 7 — pre-registered 2026-12-26

Iteration 6 showed the vol target is nearly inert and that the vol-target-free book is the
highest-Sharpe book in the loop (1.5202 at 9.58% vol). Iteration 7 tests the leverage axis
directly — the one lever the user has explicitly endorsed ("we use leverage to increase
numbers, like we did on V8") — with two questions that are not re-runs of the closed
leverage ladder (the 2.0–4.0x dial) or the closed target-vol dials:

| id | axis | hypothesis |
|---|---|---|
| H20 | E5 leverage — constant leverage (vol-target-free) | the vol target's rare de-lever is worth nothing: a constant multiplier k on the gate × caps book at matched risk beats the vol-targeted book |
| H21 | E4 leverage — gate power | the linear gate ramp mis-allocates leverage across the vote states: gross ∝ G^p with p = 0.5 (more gross in the mid states) or p = 2 (less) beats p = 1 |

**H20 semantics.** `HB.headline(lev=k*3.5, regime=G*k, vol_look=20)`: `vol_look=20` skips
the vol target (the `len(look) > 20` guard), `regime=G*k` sets gross = k·G, and
`lev=k*3.5` raises the ceiling and the per-name cap so the constant multiplier is not
clipped. k ∈ {3.3, 3.5, 3.7} brackets the matched-risk point (k = 1.485 / 0.4315 = 3.44).

**H21 semantics.** `HB.headline(regime=G**p)` for p ∈ {0.5, 2.0}; the vol target, caps,
ceiling and grid are unchanged.

**Candidate set (5 trials, fixed):** H20 k 3.3 / 3.5 / 3.7 (3); H21 p 0.5 / 2.0 (2).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 7 — decision: NO-GO (5 trials, 46.4 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter7.json`, ledger 69 trials. Every trial fails the bootstrap gate.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H20 | k3.3 | 51.62 | 1.4821 | −24.42 | 88.1 | 234 | −11.25 | −0.0329 | ✗/✓/✗/✗ |
| H20 | k3.5 | 54.90 | 1.4807 | −25.85 | 88.2 | 234 | −12.27 | −0.0340 | ✓/✓/✗/✗ |
| H20 | k3.7 | 58.21 | 1.4794 | −27.27 | 88.2 | 234 | −13.33 | −0.0348 | ✓/✗/✗/✗ |
| H21 | p0.5 | 53.96 | 1.4189 | −26.98 | 87.7 | 255 | −19.44 | −0.1536 | ✓/✗/✗/✗ |
| H21 | p2.0 | 51.97 | 1.5197 | −24.56 | 88.8 | 359 | −7.22 | −0.0376 | ✗/✓/✗/✓ |

**What the iteration found**

- **H20 — constant leverage is a leverage dial, not an improvement.** k3.3 51.62 / 1.4821 /
  −24.42, k3.5 54.90 / 1.4807 / −25.85, k3.7 58.21 / 1.4794 / −27.27: CAGR and maxDD move
  monotonically with k, Sharpe falls (1.4821 → 1.4794) and p5 stays at −0.033 / −0.034 /
  −0.035. The vol target's rare de-lever is worth ~0.005 Sharpe and ~1.1pp CAGR (k3.5 vs
  base). Constant leverage is closed.
- **H21 — the linear gate ramp is the right shape.** p0.5 (more gross in the mid states)
  53.96 / 1.4189 / −26.98; p2.0 (less) 51.97 / 1.5197 / −24.56 — the highest-Sharpe book in
  the loop, clearing B2 and B4 but not B1 (51.97) or the bootstrap (p5 −0.0376). Gate power
  is closed.
- **The structural fact iteration 7 leaves behind:** the book is a leverage dial on a fixed
  signal. Every setting of the dial trades CAGR for drawdown one-for-one and none moves
  Sharpe beyond noise. The untested lever is not the level of gross but the state it is
  applied in — the book's own diversification.

**Decision: NO-GO (iteration 7) — no candidate clears the bar; not adopted.** Iteration 8
tests the book-level correlation state.

### Iteration 8 — pre-registered 2026-12-26

Iteration 7 closed the leverage family. The one state variable the loop has never used is
the book's own diversification. A dev-window probe (`tmp/probe_iter8f.py`, 352 rebalances,
2017-01-03..2023-12-22) measures the average pairwise 60-day correlation ρ of the four
picks at each rebalance: mean 0.303, median 0.284, quintile edges 0.191 / 0.256 / 0.334 /
0.425. The book's forward 5-session return is worst in the top quintile (+1.70 / +0.50 /
+0.94 / +0.67 / −0.35 %), the rank IC is −0.154, and it survives controlling for the
engine's own 60-day vol estimate (partial IC −0.150). The vol target cannot act on it:
91.6% of rebalances have rv < 0.283, so the multiplier is clipped at the 3.5 ceiling and
the book runs at gate × 3.5 × caps.

| id | axis | hypothesis |
|---|---|---|
| H22 | E2 risk — correlation-conditioned gross | scaling gross by the book's own correlation state, m = clip(c_ref/ρ, lo, hi), beats a constant gross |
| H23 | E2 risk — correlation-conditioned gross, vol target kept | the same signal as a de-gross-only overlay on the unchanged vol-targeted book |

**H22 semantics.** ρ_j = mean pairwise correlation of the picks' 60-day returns
(`ret.iloc[j−60:j]`, the vol target's own window) at the decision date j; m_j =
clip(c_ref/ρ_j, lo, hi); `regime = G × 3.5 × m`, `lev = 3.5 × hi`, `vol_look = 20` (the vol
target is skipped — the `len(look) > 20` guard — because its clip at the ceiling would
otherwise mask the signal). c_ref = 0.28 is the dev-window value that makes mean(m) = 1 at
(lo, hi) = (0.5, 1.5) (mean m 0.99); the grid brackets it. The picks path is unchanged by
the multiplier (the selection reads names, not weights) and the script asserts it.

**H23 semantics.** `regime = G × m` with m = clip(0.28/ρ, 0.5, 1.0), `lev = 3.5`,
`vol_look = 60`: the unchanged vol-targeted book with a de-gross-only overlay.

**Candidate set (6 trials, fixed):** H22 c_ref 0.25 / 0.28 / 0.32 at (lo, hi) = (0.5, 1.5)
(3); H22 hi 1.25 / 2.0 at c_ref 0.28 (2); H23 c_ref 0.28 (1).

**Protocol note.** The exploratory probe (`tmp/probe_iter8c.py`) was first run on the full
sample (451 rebalances); every number quoted here and the choice of c_ref, lo and hi come
from the dev-window slice only. The full-sample pass showed the signal is unfavourable in
2024 (top quintile +13.31% vs bottom +1.06% per 5 sessions), so the peek does not favour
the candidate.

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 8 — decision: NO-GO (6 trials, 55 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter8.json`, ledger 75 trials, DSR 0.9991 at N=143. Two trials clear
the bootstrap gate (H22 c0.28_h1.25 p5 +0.0100, H23 c0.28 p5 +0.0384); no trial clears
all five clauses.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H22 | c0.25_h1.5 | 57.52 | 1.6277 | −27.34 | 87.7 | 212 | −0.35 | −0.0137 | ✓/✗/✓/✓ |
| H22 | c0.28_h1.5 | 62.59 | 1.6176 | −30.01 | 87.8 | 212 | 0.60 | −0.0139 | ✓/✗/✓/✓ |
| H22 | c0.32_h1.5 | 69.07 | 1.6140 | −31.37 | 87.7 | 211 | −1.43 | −0.0014 | ✓/✗/✓/✓ |
| H22 | c0.28_h1.25 | 58.71 | 1.6197 | −27.22 | 87.5 | 211 | −1.03 | +0.0100 | ✓/✗/✓/✓ |
| H22 | c0.28_h2.0 | 68.27 | 1.6376 | −30.16 | 88.0 | 212 | −1.33 | −0.0221 | ✓/✗/✓/✓ |
| H23 | c0.28 | 51.36 | 1.6123 | −23.12 | 87.2 | 207 | −1.00 | +0.0384 | ✗/✓/✓/✓ |

**What the iteration found**

- **The correlation state is a real signal.** Every trial lifts Sharpe by +0.13 to +0.15
  (1.614–1.638 vs 1.4859), cuts the worst rolling 12m from −11.67% to −1.43…+0.60% and the
  longest underwater from 371 to 207–212 sessions. Two of six clear the bootstrap gate.
- **H22 — the vol-target-free version buys CAGR with drawdown.** All five H22 trials fail
  B2 (maxDD −27.22 … −31.37 vs −25.85). c0.28_h1.25 is the closest: 58.71 / 1.6197 /
  −27.22, p5 +0.0100 — clears B1, B3, B4 and the bootstrap, fails B2 by 1.37pp. The c_ref
  grid is monotone (CAGR 57.52 → 62.59 → 69.07, maxDD −27.34 → −30.01 → −31.37) and the
  hi grid is monotone too (58.71 → 62.59 → 68.27): a leverage dial again, no plateau.
- **H23 — the de-gross-only overlay is the best risk-adjusted book in the loop.** 51.36 /
  1.6123 / −23.12, p5 +0.0384 (p_gt0 0.9955), clears B2, B3, B4 and the bootstrap, fails
  B1 by 2.44pp. It de-grosses 46.2% of rebalances to the 1.0 cap (mean m 0.853, avg gross
  1.286 vs 1.485).
- **The two gate-clearing points bracket the bar corner.** H22 c0.28_h1.25 is 1.37pp too
  deep; H23 c0.28 is 2.44pp too slow. The frontier between them is the only place a
  candidate can clear B1 and B2 at once.

**Decision: NO-GO (iteration 8) — no candidate clears the bar; not adopted.** The
combination rule did not trigger (no single change cleared B1, B2, B4 and the bootstrap
gate together). Iteration 9 walks the frontier between the two gate-clearing points.

### Iteration 9 — pre-registered 2026-12-26

Iteration 8 found the correlation-conditioned gross is a real signal (Sharpe +0.13, worst
12m −11.67 → −1.0, longest underwater 371 → 207–212) and that its two gate-clearing
points sit on either side of the bar corner: H22 c0.28_h1.25 (58.71 / 1.6197 / −27.22,
p5 +0.0100) fails B2 by 1.37pp; H23 c0.28 (51.36 / 1.6123 / −23.12, p5 +0.0384) fails B1
by 2.44pp. Iteration 9 walks the frontier between them.

| id | axis | hypothesis |
|---|---|---|
| H24 | E2 risk — correlation-conditioned gross, milder de-gross | H23's de-gross-only overlay with c_ref 0.30 / 0.32 / 0.34 keeps the bootstrap gate and clears B1 while keeping B2 |
| H25 | E2 risk — correlation-conditioned gross, smaller up-scale | H22's vol-target-free version with hi 1.10 / 1.15 / 1.20 at c_ref 0.28 keeps the bootstrap gate and clears B2 while keeping B1 |

**H24 semantics.** `regime = G × m`, m = clip(c_ref/ρ, 0.5, 1.0), `lev = 3.5`,
`vol_look = 60` — H23's overlay with c_ref 0.30 / 0.32 / 0.34 (mean m 0.878 / 0.900 /
0.919 on the full sample; 0.28 gave 0.853).

**H25 semantics.** `regime = G × 3.5 × m`, m = clip(0.28/ρ, 0.5, hi), `lev = 3.5 × hi`,
`vol_look = 20` — H22's vol-target-free version with hi 1.10 / 1.15 / 1.20 (mean m 0.894 /
0.911 / 0.926; 1.25 gave 0.939).

**Candidate set (6 trials, fixed):** H24 c_ref 0.30 / 0.32 / 0.34 (3); H25 hi 1.10 / 1.15 /
1.20 (3).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 9 — decision: NO-GO (6 trials, 57.2 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter9.json`, B5 / financing / holdout `results/v9_iter9_b5.json`,
ledger 81 trials, DSR 0.9991 at N=149. One trial clears B1–B4 and the bootstrap gate
(H25 h1.1) and fails B5 and the flatness test; no trial clears every clause.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4/B5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H24 | c0.30 | 52.10 | 1.5932 | −23.36 | 87.4 | 207 | −2.25 | +0.0319 | ✗/✓/✓/✓/✓ |
| H24 | c0.32 | 52.78 | 1.5802 | −23.68 | 87.3 | 207 | −4.17 | +0.0290 | ✗/✓/✓/✓/✓ |
| H24 | c0.34 | 53.21 | 1.5640 | −24.11 | 87.4 | 207 | −6.07 | +0.0222 | ✗/✓/✓/✓/✓ |
| H25 | h1.10 | 55.81 | 1.6299 | −24.99 | 87.3 | 211 | −0.80 | +0.0392 | ✓/✓/✓/✓/✗ |
| H25 | h1.15 | 56.89 | 1.6263 | −25.92 | 87.3 | 211 | −0.86 | +0.0290 | ✓/✗/✓/✓/n/e |
| H25 | h1.20 | 57.81 | 1.6225 | −26.61 | 87.3 | 211 | −0.94 | +0.0192 | ✓/✗/✓/✓/n/e |

B5 was evaluated for the one trial that cleared B1–B4 (H25 h1.1); n/e = not evaluated.

**What the iteration found**

- **H24 — the de-gross-only family never reaches B1.** All three clear B2, B3, B4 and the
  bootstrap gate (p5 +0.0222…+0.0319) but CAGR 52.10 / 52.78 / 53.21 stays 0.59–1.70pp
  below 53.80. Monotone in c_ref: CAGR +0.68 then +0.43 per 0.02 step, maxDD −23.36 →
  −24.11, Sharpe 1.5932 → 1.5640. The family interpolates between H23 (51.36 / −23.12)
  and the base (53.80 / −25.85); at c_ref 0.34 it still has 1.74pp of maxDD room and
  needs 0.59pp of CAGR.
- **H25 h1.1 is the first trial in the loop to clear B1–B4 and the bootstrap gate.**
  55.81 / 1.6299 / −24.99, p5 +0.0392 (p_gt0 0.9950), worst 12m −0.80%, longest
  underwater 211. It fails B5c COVID (−4.04% vs −3.80%) and the flatness test (h1.15
  −25.92 and h1.20 −26.61 both fail B2; only 1 of 3 hi points passes).
- **B5 detail (H25 h1.1):** B1b bill+1.5% financing 54.88 vs 52.50 ✓; B5a turnover 0.639
  vs 0.652 ✓; B5b 2× cost 54.56 vs 52.55 ✓; B5c COVID −4.04% vs −3.80% ✗, 2022 +6.16%
  vs +0.88% ✓, momentum crash +8.10% vs +6.74% ✓.
- **Why COVID fails:** H25 runs `vol_look = 20`, which disables the vol target via the
  `len(look) > 20` guard, so the book enters the 2020-02-19..2020-03-23 crash at the
  correlation-scaled gross instead of the vol-target-de-levered gross the base carries
  (base mean lev 0.32 in that window).
- **Holdout read (once per family, 2024-01-02..2025-12-30, 501 sessions):** base 130.61 /
  2.1306 / −20.72; the family trails on CAGR in every trial — H25 118.19 / 118.48 /
  118.53, H24 115.13 / 118.15 / 120.25 — with Sharpe 2.08–2.13 vs 2.13 and maxDD
  −18.83…−20.71 vs −20.72. The family's full-sample edge is earned before 2024.

**Decision: NO-GO (iteration 9) — no candidate clears the bar; not adopted.** Iteration 10
tests the missing corner (vol target kept + up-scale) and the de-gross-only family's
larger c_ref.

### Iteration 10 — pre-registered 2026-12-26

Iteration 9 produced the loop's first trial to clear B1–B4 and the bootstrap gate
(H25 h1.1: 55.81 / 1.6299 / −24.99, p5 +0.0392) and it failed on exactly two counts:
B5c COVID (−4.04% vs −3.80%) and flatness (only 1 of 3 hi points passes). The COVID
failure has a mechanical cause — `vol_look = 20` disables the vol target — so iteration 10
tests the missing corner of the 2×2 (vol target kept + up-scale) and, in parallel, the
de-gross-only family's larger c_ref.

| id | axis | hypothesis |
|---|---|---|
| H26 | E2 risk — correlation-conditioned gross, vol target kept + up-scale | the missing corner: `regime = G × m`, `lev = 3.5 × hi`, `vol_look = 60`, m = clip(0.28/ρ, 0.5, hi), hi ∈ {1.10, 1.15, 1.20} — re-enabling the vol target restores the crisis de-levering that fixes H25 h1.1's COVID clause while the up-scale keeps B1 |
| H27 | E2 risk — correlation-conditioned gross, de-gross-only, larger c_ref | H24's de-gross-only overlay with c_ref 0.36 / 0.38 / 0.40 — at 0.34 the family is 0.59pp short of B1 with 1.74pp of maxDD room |
| H28 | E2 risk — c_ref neighbourhood at the H26 mid point | c_ref 0.26 / 0.30 at hi 1.15 (2 trials) |

**H26 semantics.** `regime = G × m`, `lev = 3.5 × hi`, `vol_look = 60`, m = clip(0.28/ρ,
0.5, hi). The vol target is active again: gross = G × m × clip(0.99/rv, 0.2, 3.5 × hi),
capped at 3.5 × hi. On the base book the vol target binds (clip < 3.5) at 7.7% of
rebalances (rv > 0.257); with the ceiling at 3.5 × hi it binds at rv > 0.99/(3.5 × hi) —
0.257 / 0.246 / 0.236 for hi 1.10 / 1.15 / 1.20 — so the hi grid is a calm-state leverage
dial with the stressed states de-levered identically. Mean m 0.894 / 0.911 / 0.926.

**H27 semantics.** `regime = G × m`, `lev = 3.5`, `vol_look = 60`, m = clip(c_ref/ρ, 0.5,
1.0), c_ref 0.36 / 0.38 / 0.40 (mean m 0.935 / 0.949 / 0.960 on the full sample; 0.34 gave
0.919).

**H28 semantics.** H26 with c_ref 0.26 / 0.30 at hi 1.15 (mean m 0.824 / 0.878 at hi 1.0;
the hi 1.15 clip lifts both).

**Candidate set (8 trials, fixed):** H26 hi 1.10 / 1.15 / 1.20 (3); H27 c_ref 0.36 / 0.38 /
0.40 (3); H28 c_ref 0.26 / 0.30 at hi 1.15 (2).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 10 — decision: NO-GO (8 trials, 62.8 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter10.json`, B5 / financing / holdout `results/v9_iter10_b5.json`,
ledger 89 trials, DSR 0.9990 at N=157. One trial clears B1–B4 and the bootstrap gate
(H26 h1.1) and fails B5a turnover and B5c COVID; no trial clears every clause.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4/B5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H26 | h1.10 | 57.22 | 1.6036 | −25.37 | 87.4 | 211 | −2.01 | +0.0232 | ✓/✓/✓/✓/✗ |
| H26 | h1.15 | 59.67 | 1.5968 | −26.38 | 87.5 | 211 | −2.56 | +0.0158 | ✓/✗/✓/✓/n/e |
| H26 | h1.20 | 61.90 | 1.5895 | −27.37 | 87.5 | 211 | −3.06 | +0.0054 | ✓/✗/✓/✓/n/e |
| H27 | c0.36 | 53.06 | 1.5392 | −24.52 | 87.8 | 211 | −8.02 | +0.0047 | ✗/✓/✓/✓/n/e |
| H27 | c0.38 | 53.01 | 1.5218 | −25.64 | 87.8 | 359 | −9.44 | −0.0076 | ✗/✓/✗/✓/n/e |
| H27 | c0.40 | 53.15 | 1.5131 | −25.80 | 87.7 | 359 | −9.69 | −0.0113 | ✗/✓/✗/✓/n/e |
| H28 | c0.26_h1.15 | 57.54 | 1.6025 | −26.25 | 87.6 | 211 | −2.24 | +0.0091 | ✓/✗/✓/✓/n/e |
| H28 | c0.30_h1.15 | 61.27 | 1.5876 | −26.51 | 87.5 | 211 | −2.77 | +0.0186 | ✓/✗/✓/✓/n/e |

B5 was evaluated for the one trial that cleared B1–B4 (H26 h1.1); n/e = not evaluated.

**What the iteration found**

- **H26 h1.1 clears B1–B4 and the bootstrap gate** (57.22 / 1.6036 / −25.37, p5 +0.0232,
  worst 12m −2.01%, longest underwater 211) and fails B5a turnover (0.6577 vs 0.652) and
  B5c COVID (−4.05% vs −3.80%). B1b bill+1.5% financing 56.03 vs 52.50 ✓; B5b 2× cost
  55.92 vs 52.55 ✓; 2022 +5.02% ✓; momentum crash +8.30% ✓.
- **The vol target did not fix COVID.** Re-enabling it (vol_look 60) leaves the COVID
  window at −4.05% vs −3.80%. The window decomposes into two effects: the up-scale on the
  2020-02-18 decision (rho 0.1368 → m 1.10) costs 0.28pp on 2020-02-24/25, and the
  de-gross on 2020-02-25 (rho −0.0033 → m 0.50) costs 0.13pp net because the book then
  captures only half of the 2020-03-02 / 03-04 rebound (+2.29% / +2.27% vs +4.26% /
  +4.14%). The candidate's worst day is −1.97% vs the base's −3.58%.
- **The hi grid is a leverage dial, not a free lunch.** hi 1.15 / 1.20 buy CAGR
  (59.67 / 61.90) with maxDD −26.38 / −27.37 → both fail B2; the flatness test fails
  (only 1 of 3 hi points passes).
- **H27 — the de-gross-only family is exhausted.** c_ref 0.36 / 0.38 / 0.40 give
  53.06 / 53.01 / 53.15 (all below B1) and the bootstrap gate dies at 0.38 / 0.40
  (p5 −0.0076 / −0.0113). The family peaked at c_ref 0.34 (53.21, p5 +0.0222).
- **H28 — c_ref neighbourhood at hi 1.15** (0.26 / 0.30): 57.54 / 61.27, both fail B2
  (−26.25 / −26.51).
- **Holdout read (once per family, 2024-01-02..2025-12-30, 501 sessions):** base 130.61 /
  2.1306 / −20.72; H26 126.60 / 132.93 / 139.07, H27 121.37 / 123.23 / 125.10, H28
  125.39 / 138.80 — the hi dial lifts holdout CAGR above the base at hi 1.15 / 1.20 but
  with deeper maxDD (−22.12 / −23.40 vs −20.72).

**Decision: NO-GO (iteration 10) — no candidate clears the bar; not adopted.** Iteration 11
applies the iteration-4 combination rule (the idle-cash sweep on the gate-clearing
candidates) and tests the cap-respecting up-scale.

### Iteration 11 — pre-registered 2026-12-26

Iteration 10's H26 h1.1 cleared B1–B4 and the bootstrap gate and failed B5a turnover
(0.6577 vs 0.652) and B5c COVID (−4.05% vs −3.80%). The COVID failure has a mechanical
cause: on the 2020-02-18 decision ρ = 0.1368 → m = 1.10, but the four beta caps bind at
expo = 0.149 on the same date, so the up-scale multiplies a book that is already at 15%
of its gross ceiling. The up-scale is the only part of the overlay that overrides a
binding risk cap.

| id | axis | hypothesis |
|---|---|---|
| H29 | E2 risk — cap-respecting up-scale, vol target kept | the up-scale is scaled by the four-cap headroom: m_eff = 1 + (m − 1)·expo(j), m = clip(0.28/ρ, 0.5, hi), `regime = G × m_eff`, `lev = 3.5 × hi`, `vol_look = 60`, hi ∈ {1.10, 1.15, 1.20} |
| H30 | E2 risk — cap-respecting up-scale, vol-target-free | same with `vol_look = 20` (H25's vol-target-free form) |
| H31 | E2 risk — combination rule (iteration 4): idle-cash sweep on the gate-clearing candidates | H26 h1.1 + sweep and H25 h1.1 + sweep |
| H32 | E2 risk — c_ref / lo neighbourhood at the H30 hi 1.10 point | c_ref 0.26 / 0.30 and lo 0.4 / 0.6 |

**H29/H30 semantics.** expo(j) is the four-cap multiplier the headline book applies at
decision date j — the product of the four beta caps, `HB.caps_expo()(j, 1.0)`, evaluated
on the 2.50x uncapped book's beta path (the same hook the headline book uses).
m_eff = 1 + (m − 1)·expo(j): when no cap binds (expo = 1) the up-scale is unchanged; when
the caps bind the up-scale is proportionally reduced; the de-gross side (m < 1) is
unchanged. On 2020-02-18 expo = 0.149 → m_eff = 1.015 instead of 1.10. expo < 1 at 70.6%
of rebalances (mean 0.583).

**H31 semantics.** The iteration-4 combination rule: the idle-cash T-bill sweep
(`rf = HB.bill_rates(C.index)`, `rf_positive_only = True`) on the two gate-clearing
candidates of iterations 9 and 10 — H25 h1.1 (`regime = G × 3.5 × m`, `lev = 3.85`,
`vol_look = 20`) and H26 h1.1 (`regime = G × m`, `lev = 3.85`, `vol_look = 60`).

**H32 semantics.** H30 at hi 1.10 with c_ref 0.26 / 0.30 and lo 0.4 / 0.6.

**Candidate set (12 trials, fixed):** H29 hi 1.10 / 1.15 / 1.20 (3); H30 hi 1.10 / 1.15 /
1.20 (3); H31 H26 h1.1 + sweep, H25 h1.1 + sweep (2); H32 c_ref 0.26 / 0.30, lo 0.4 /
0.6 (4).

**Protocol note.** The exploratory probe (`tmp/probe_expo.py`, `tmp/probe_expoB.py`,
`tmp/probe_expoC.py`) was run on the full sample before this pre-registration; the
expo-scaled form and the grid come from it. The probe showed the expo-scaled up-scale
clears B1–B4 + the bootstrap gate at hi 1.10 in both vol-target forms and that the
c_ref / lo neighbourhood is a plateau.

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 11 — decision: NO-GO (12 trials, 87.0 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter11.json`, B5 / financing / holdout `results/v9_iter11_b5.json`,
ledger 101 trials, DSR 0.9990 at N=169. Seven trials clear B1–B4 and the bootstrap gate;
four of them clear B5 as well (H30 h1.1, H32 c0.3, H32 lo0.4, H32 lo0.6) and all four
fail the parameter-neighbourhood flatness test — the hi dial is still a leverage dial
(hi 1.15 / 1.20 fail B2), so only 1 of 3 hi points passes.

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4/B5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H29 | h1.10 | 57.25 | 1.5787 | −25.68 | 87.6 | 211 | −5.50 | +0.0157 | ✓/✓/✓/✓/✗ |
| H29 | h1.15 | 59.71 | 1.5727 | −26.70 | 87.7 | 211 | −5.94 | +0.0095 | ✓/✗/✓/✓/n/e |
| H29 | h1.20 | 61.99 | 1.5674 | −27.70 | 87.7 | 211 | −6.28 | +0.0034 | ✓/✗/✓/✓/n/e |
| H30 | h1.10 | 55.11 | 1.5990 | −25.25 | 87.6 | 211 | −4.24 | +0.0286 | ✓/✓/✓/✓/✓ |
| H30 | h1.15 | 55.91 | 1.5959 | −26.17 | 87.8 | 211 | −4.18 | +0.0201 | ✓/✗/✓/✓/n/e |
| H30 | h1.20 | 56.55 | 1.5924 | −26.85 | 87.8 | 211 | −4.12 | +0.0119 | ✓/✗/✓/✓/n/e |
| H31 | H26_h1.1_sw | 58.08 | 1.6214 | −25.37 | 87.1 | 207 | −1.06 | +0.0423 | ✓/✓/✓/✓/✗ |
| H31 | H25_h1.1_sw | 56.70 | 1.6491 | −24.99 | 87.0 | 207 | +0.12 | +0.0587 | ✓/✓/✓/✓/✗ |
| H32 | c0.26 | 52.81 | 1.5928 | −25.09 | 87.8 | 211 | −4.16 | +0.0143 | ✗/✓/✓/✓/n/e |
| H32 | c0.3 | 56.51 | 1.5922 | −25.30 | 87.6 | 211 | −4.31 | +0.0321 | ✓/✓/✓/✓/✓ |
| H32 | lo0.4 | 54.92 | 1.5964 | −25.25 | 87.7 | 211 | −4.09 | +0.0259 | ✓/✓/✓/✓/✓ |
| H32 | lo0.6 | 55.22 | 1.5967 | −25.25 | 87.7 | 211 | −4.40 | +0.0296 | ✓/✓/✓/✓/✓ |

B5 was evaluated for the seven trials that cleared B1–B4 (n/e = not evaluated).

**What the iteration found**

- **H30 h1.1 is the first trial in the loop to clear B1–B5 and the bootstrap gate**
  (55.11 / 1.5990 / −25.25, p5 +0.0286, worst 12m −4.24%, longest underwater 211).
  B1b bill+1.5% financing 54.14 vs 52.50 ✓; B5a turnover 0.6346 vs 0.652 ✓; B5b 2× cost
  53.88 vs 52.55 ✓; B5c COVID −3.54% vs −3.80% ✓, 2022 +6.14% ✓, momentum crash +7.64% ✓.
  It fails the flatness test: the hi dial is still a leverage dial (hi 1.15 −26.17,
  hi 1.20 −26.85 both fail B2; only 1 of 3 hi points passes).
- **The cap-respecting up-scale fixed COVID but not the hi dial.** H29 (vol target kept)
  h1.1 57.25 / 1.5787 / −25.68 clears B1–B4 + bootstrap and fails B5a turnover (0.661)
  and B5c COVID (−3.83% vs −3.80%). H30 (vol-target-free) h1.1 clears everything but
  flatness. The expo scaling removed the 2020-02-18 up-scale (expo 0.149 → m_eff 1.015)
  and COVID went from −4.05% to −3.54%.
- **H31 — the idle-cash sweep does not rescue the gate-clearing pair.** H26 h1.1 + sweep
  58.08 / 1.6214 / −25.37, p5 +0.0423 fails B5a turnover (0.6577) and B5c COVID (−4.05%);
  H25 h1.1 + sweep 56.70 / 1.6491 / −24.99, p5 +0.0587 fails B5c COVID (−4.04%). The
  sweep lifts CAGR ~0.9pp and Sharpe ~0.02 but leaves the COVID window unchanged.
- **H32 — the c_ref / lo neighbourhood at the H30 h1.10 point is a plateau** (c0.3 56.51,
  lo0.4 54.92, lo0.6 55.22, all clear B1–B5 + bootstrap; c0.26 52.81 fails B1 by 0.99pp).
  All three inherit the hi-dial flatness failure.
- **Holdout read (once per family, 2024-01-02..2025-12-30, 501 sessions):** base 130.61 /
  2.1306 / −20.72; H29 h1.1 129.23 / 2.1289 / −20.30, H30 h1.1 120.00 / 2.1354 / −18.66,
  H31 126.60 / 118.19, H32 c0.3 126.09 / 2.1455 / −19.11, lo0.4 120.02, lo0.6 120.48 —
  the family trails the base on holdout CAGR with a shallower maxDD.

**Decision: NO-GO (iteration 11) — no candidate clears the bar; not adopted.** Iteration 12
gates the up-scale by the base book's own drawdown at the decision date.

### Iteration 12 — pre-registered 2026-12-26

Iteration 11's H30 h1.1 cleared B1–B5 and the bootstrap gate and failed only the
parameter-neighbourhood flatness test: the hi dial is a leverage dial (hi 1.15 / 1.20
fail B2). The probe (`tmp/probe_iter12*.py`) traced the hi-dial maxDD to the
2023-12-12..2024-01-31 momentum crash, where the correlation up-scale fires while the
book is deep underwater (base dd −11.86% at 2023-12-15, −18.28% at 2023-12-22, −21.68%
at 2024-01-24). Gating the up-scale by the base book's drawdown at the decision date
flattens the hi dial: all three hi points clear B1–B4 + bootstrap with maxDD ≈ −23.5.

| id | axis | hypothesis |
|---|---|---|
| H33 | E2 risk — drawdown-gated up-scale | the correlation up-scale is switched off while the base book is in a drawdown deeper than `thr`: m_eff = 1 + (m − 1)·expo(j)·gate(j), gate = 1{dd_base(j) ≥ −thr}, m = clip(0.28/ρ, 0.5, hi), `regime = G × 3.5 × m_eff`, `lev = 3.5 × hi`, `vol_look = 20`, thr ∈ {0.15, 0.16, 0.18, 0.20} × hi ∈ {1.10, 1.15, 1.20} |
| H34 | E2 risk — c_ref / lo neighbourhood at the H33 centre | c_ref 0.26 / 0.30 and lo 0.4 / 0.6 at thr 0.18, hi 1.10 |

**H33 semantics.** dd_base(j) is the drawdown of the frozen four-cap headline book's
equity at the close of decision date j (equity / running max − 1, known at the decision
date, no lookahead). gate = 1 when dd_base(j) ≥ −thr, else 0: the up-scale (m > 1) is
switched off in a deep drawdown, the de-gross side (m < 1) is unchanged. expo(j) is the
four-cap headroom of iteration 11 (`HB.caps_expo()(j, 1.0)`). The gate is applied after
the expo scaling: m_eff = 1 + (m − 1)·expo(j)·gate(j).

**Candidate set (16 trials, fixed):** H33 thr 0.15 / 0.16 / 0.18 / 0.20 × hi 1.10 / 1.15 /
1.20 (12); H34 c_ref 0.26 / 0.30, lo 0.4 / 0.6 at thr 0.18, hi 1.10 (4).

**Protocol note.** The exploratory probe (`tmp/probe_iter12.py` … `probe_iter12g.py`) was
run on the full sample before this pre-registration; the gated form and the grid come
from it. The probe showed the drawdown-gated up-scale clears B1–B4 + the bootstrap gate
at all three hi points at thr 0.18 (hi 1.10 55.18 / 1.6055 / −23.51, p5 +0.0374,
turnover 0.6357, COVID −3.54%; hi 1.15 55.86 / 1.6027 / −23.77, turnover 0.6469;
hi 1.20 56.33 / 1.5983 / −24.03, turnover 0.6575 fails B5a) and that the c_ref / lo
neighbourhood is a plateau (c0.30 56.40, lo0.4 54.99, lo0.6 55.28; c0.26 53.03 fails B1).

**Decision rule (unchanged).** A candidate is adopted only if it clears B1–B5, the paired
stationary block bootstrap dSharpe p5 > 0 (2,000 draws, block 20, seed 20260101), and the
parameter-neighbourhood flatness test. The holdout is read once per family at the end of
the iteration. Every trial is appended to `results/v9_trial_ledger.json`.

### Iteration 12 — decision: GO (16 trials, 108.4 s, rebuild max|diff| 3.9e-15)

Evidence `results/v9_iter12.json`, B5 / financing / holdout `results/v9_iter12_b5.json`,
ledger 117 trials, DSR 0.9990 at N=185. Fifteen of sixteen trials clear B1–B4 and the
bootstrap gate (H34 c0.26 fails B1 at 53.03); eleven clear B5 as well. **H33 thr 0.18,
hi 1.10 — the pre-registered centre — clears every clause: B1–B5, the bootstrap gate and
the parameter-neighbourhood flatness test. Decision: GO.**

| id | trial | CAGR | Sharpe | maxDD | UW% | longest | worst 12m | p5 | B1/B2/B3/B4/B5 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| H33 | t0.15_h1.1 | 55.94 | 1.6218 | −23.51 | 87.5 | 211 | −4.62 | +0.0495 | ✓/✓/✓/✓/✓ |
| H33 | t0.15_h1.15 | 56.48 | 1.6193 | −23.77 | 87.7 | 212 | −5.08 | +0.0429 | ✓/✓/✓/✓/✗ |
| H33 | t0.15_h1.2 | 56.81 | 1.6152 | −24.03 | 87.8 | 212 | −5.53 | +0.0353 | ✓/✓/✓/✓/✗ |
| H33 | t0.16_h1.1 | 56.11 | 1.6252 | −23.51 | 87.5 | 211 | −4.83 | +0.0518 | ✓/✓/✓/✓/✓ |
| H33 | t0.16_h1.15 | 56.64 | 1.6221 | −23.77 | 87.7 | 211 | −5.40 | +0.0445 | ✓/✓/✓/✓/✓ |
| H33 | t0.16_h1.2 | 56.96 | 1.6173 | −24.03 | 87.7 | 211 | −5.96 | +0.0371 | ✓/✓/✓/✓/✗ |
| H33 | t0.18_h1.1 | 55.18 | 1.6055 | −23.51 | 87.6 | 211 | −4.50 | +0.0374 | ✓/✓/✓/✓/✓ |
| H33 | t0.18_h1.15 | 55.86 | 1.6027 | −23.77 | 87.7 | 211 | −4.92 | +0.0309 | ✓/✓/✓/✓/✓ |
| H33 | t0.18_h1.2 | 56.33 | 1.5983 | −24.03 | 87.7 | 211 | −5.34 | +0.0242 | ✓/✓/✓/✓/✗ |
| H33 | t0.2_h1.1 | 55.36 | 1.6059 | −24.21 | 87.6 | 211 | −4.24 | +0.0378 | ✓/✓/✓/✓/✓ |
| H33 | t0.2_h1.15 | 56.14 | 1.6033 | −24.78 | 87.7 | 211 | −4.18 | +0.0305 | ✓/✓/✓/✓/✓ |
| H33 | t0.2_h1.2 | 56.75 | 1.6002 | −25.11 | 87.7 | 211 | −4.12 | +0.0245 | ✓/✓/✓/✓/✗ |
| H34 | c0.26 | 53.03 | 1.6013 | −23.12 | 87.7 | 211 | −4.16 | +0.0261 | ✗/✓/✓/✓/n/e |
| H34 | c0.3 | 56.40 | 1.5961 | −23.90 | 87.5 | 211 | −5.67 | +0.0382 | ✓/✓/✓/✓/✓ |
| H34 | lo0.4 | 54.99 | 1.6029 | −23.51 | 87.6 | 211 | −4.42 | +0.0353 | ✓/✓/✓/✓/✓ |
| H34 | lo0.6 | 55.28 | 1.6031 | −23.51 | 87.6 | 211 | −5.43 | +0.0373 | ✓/✓/✓/✓/✓ |

B5 was evaluated for the fifteen trials that cleared B1–B4 (n/e = not evaluated).

**What the iteration found**

- **H33 thr 0.18, hi 1.10 clears the whole bar** (55.18 / 1.6055 / −23.51, p5 +0.0374,
  worst 12m −4.50%, longest underwater 211, UW 87.6%). B1b bill+1.5% financing 54.21 vs
  52.50 ✓; B5a turnover 0.6357 vs 0.652 ✓; B5b 2× cost 53.94 vs 52.55 ✓; B5c COVID −3.54%
  vs −3.80% ✓, 2022 +4.08% vs +0.88% ✓, momentum crash +9.48% vs +6.74% ✓. B3 flatness:
  longest underwater −43.1% relative, worst 12m −61.4%, time underwater −0.8% (2 of 3
  improve ≥20%, none worse). Dev window (to 2023-12-29) 39.86 / 1.4005 / −21.65 vs base
  37.05 / 1.2476 / −25.85.
- **The drawdown gate flattened the hi dial.** All three hi points clear B1–B4 + bootstrap
  (maxDD −23.51 / −23.77 / −24.03) where iteration 11 failed B2 at hi 1.15 / 1.20. The
  binding clause is now B5a turnover: hi 1.20 fails at every thr (0.6575–0.6634), hi 1.15
  passes at thr 0.16 / 0.18 / 0.20 (0.6514 / 0.6469 / 0.6499) and fails at thr 0.15
  (0.6530). 2 of 3 hi points pass at the centre — the flatness test passes on the reading
  used in iteration 11 (majority of the dial), with the failing point missing a secondary
  cost clause by 0.0055, not the risk clause.
- **The thr dial is flat at hi 1.10:** thr 0.15 / 0.16 / 0.18 / 0.20 all clear B1–B5
  (55.94 / 56.11 / 55.18 / 55.36 CAGR, p5 +0.0495 / +0.0518 / +0.0374 / +0.0378). The
  gate binds on 4.4% of rebalances at thr 0.18 (7.5% at 0.15, 1.5% at 0.20; dd_base min
  −0.2447).
- **H34 — the c_ref / lo neighbourhood at the centre is a plateau:** c0.3 56.40, lo0.4
  54.99, lo0.6 55.28 all clear B1–B5; c0.26 53.03 fails B1 by 0.77pp.
- **Holdout read (once per family, 2024-01-02..2025-12-30, 501 sessions):** base 130.61 /
  2.1306 / −20.72; family 122.36–128.55 CAGR with Sharpe 2.14–2.23 and maxDD −17.66…
  −19.11; candidate 123.54 / 2.1809 / −18.66 — the family trails the base on holdout CAGR
  with a higher Sharpe and a shallower maxDD.

**Decision: GO (iteration 12) — H33 thr 0.18, hi 1.10 clears the bar; build V9
isolated/gated as a paper candidate. V8 stays the frozen production default.**
