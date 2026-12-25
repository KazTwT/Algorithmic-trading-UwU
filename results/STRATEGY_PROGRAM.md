# Strategy excellence program — items 3, 4, 5, 6, 9

Scripts: `tools/loop/strategy_program.py` (items 3/4/5/9, ~2 min),
`tools/loop/trial_ledger.py` (item 6, ~18 s).  Builder: `tools/loop/headline_book.py`
(reproduces `results/headline4_returns.csv` to 4e-15).
Artifacts: `results/core_satellite.json`, `sleeve_blend.json`,
`frontier_menu.json`, `stress_replay.json`, `trial_ledger.json`.

All tests are paired overlays on the same 2,260-session headline path
(2017-01-04..2025-12-30, CAGR 53.80%, Sharpe 1.4859, maxDD −25.85%).
Bootstrap: paired stationary block, 2,000 draws, block 20, seed 20260101.
**Bar: dSharpe p5 > 0 with no material CAGR loss.**  Nothing below clears it.

## Item 3 — defensive redeployment / core-satellite

Idle cash = `(1 − lev).clip(0)` from the headline's own leverage path; the
overlay re-sets the sleeve to the target weight each session (the book itself
rebalances every 7 — drift between rebalances is second order).

| variant | CAGR | ΔCAGR | Sharpe | ΔSharpe | maxDD | p5 |
|---|---|---|---|---|---|---|
| base | 53.80 | — | 1.4859 | — | −25.85 | — |
| redeploy SPY, all idle cash | 57.15 | +3.35 | 1.4508 | −0.0351 | −31.31 | −0.2150 |
| redeploy SPY, trend intact (SPY>SMA200) | 53.88 | +0.08 | 1.4644 | −0.0215 | −25.85 | −0.0967 |
| redeploy QQQ, trend intact | 53.37 | −0.43 | 1.4431 | −0.0428 | −26.75 | −0.1344 |
| redeploy SPY, trend intact, half | 53.88 | +0.08 | 1.4780 | −0.0079 | −25.85 | −0.0457 |
| redeploy SPY, defensive + trend intact | 46.26 | −7.54 | 1.3146 | −0.1713 | −25.85 | −0.2597 |
| redeploy T-bills (the sweep) | 54.59 | +0.79 | 1.5017 | +0.0158 | −25.85 | **+0.0105** |
| blend 10% SPY | 50.08 | −3.72 | 1.5061 | +0.0202 | −23.90 | −0.0089 |
| blend 10% QQQ | 50.90 | −2.90 | 1.5185 | +0.0326 | −24.13 | −0.0008 |
| blend 10% T-bills | 48.38 | −5.42 | 1.4943 | +0.0084 | −23.52 | +0.0070 |
| blend 20% SPY | 46.29 | −7.51 | 1.5234 | +0.0375 | −21.92 | −0.0272 |
| blend 20% QQQ | 47.88 | −5.92 | 1.5464 | +0.0605 | −22.38 | −0.0133 |
| blend 20% T-bills | 43.00 | −10.80 | 1.5048 | +0.0189 | −21.14 | +0.0159 |
| blend 30% SPY | 42.46 | −11.34 | 1.5345 | +0.0486 | −19.90 | −0.0599 |
| blend 30% QQQ | 44.77 | −9.03 | 1.5649 | +0.0790 | −20.60 | −0.0427 |
| blend 30% T-bills | 37.67 | −16.13 | 1.5183 | +0.0324 | −18.71 | +0.0272 |

**Verdict: reject.**  Redeploying defensive cash into SPY/QQQ raises CAGR only
when it is unconditional, and then it costs 5.5pp of maxDD and fails the
bootstrap.  The trend-filtered versions are flat-to-worse.  The SPY/QQQ blends
lift the Sharpe point estimate but every one has p5 < 0 and costs 3–11pp CAGR.
The only variants with p5 > 0 are the T-bill blends — that is de-levering, and
the frontier (item 5) prices it exactly: 10% T-bills ≈ lev 3.0.

## Item 4 — second sleeve (TSMOM ETF blend)

Sleeve: `results/tsmom_blend/blend_returns.csv` `ETF` (9-fund cross-asset trend,
vol-targeted 10%) and `ex_equity` (8 funds, no equity).  Corr to headline 0.406
and 0.368.  Standalone: ETF 6.46% CAGR / 7.05% vol / 0.924 Sharpe.

| blend | CAGR | ΔCAGR | Sharpe | ΔSharpe | maxDD | worst 12m | p5 |
|---|---|---|---|---|---|---|---|
| base | 53.80 | — | 1.4859 | — | −25.85 | −11.67 | — |
| ETF 5% | 51.33 | −2.47 | 1.4895 | +0.0036 | −24.79 | −11.02 | −0.0021 |
| ETF 10% | 48.86 | −4.94 | 1.4932 | +0.0073 | −23.72 | −10.39 | −0.0045 |
| ETF 20% | 43.94 | −9.86 | 1.5012 | +0.0153 | −21.54 | −9.14 | −0.0111 |
| ETF 30% | 39.05 | −14.75 | 1.5097 | +0.0238 | −19.32 | −7.95 | −0.0211 |
| ex_equity 10% | 48.70 | −5.10 | 1.4933 | +0.0074 | −23.56 | −10.12 | −0.0020 |
| ex_equity 20% | 43.63 | −10.17 | 1.5018 | +0.0159 | −21.22 | −8.62 | −0.0053 |
| ex_equity 30% | 38.61 | −15.19 | 1.5116 | +0.0257 | −18.83 | −7.15 | −0.0102 |

**Verdict: reject.**  The sleeve does what it says — worst rolling 12m improves
from −11.67% to −7.95% at 30% — but it costs 15pp of CAGR and every blend has
p5 < 0.  It is a risk dial, not a free lunch; the same Sharpe is available by
de-levering (item 5).

## Item 5 — risk/return frontier menu

Same four-cap recipe, same cap paths; only the risk dial moves.

**Target vol** (leverage ceiling 3.5x):

| target vol | CAGR | Sharpe | maxDD | worst 12m | longest UW | survival | mean lev |
|---|---|---|---|---|---|---|---|
| 0.50 | 39.77 | 1.4350 | −25.85 | −15.84 | 430 | 71.8% | 0.99 |
| 0.70 | 49.07 | 1.4650 | −25.85 | −11.19 | 372 | 84.2% | 1.14 |
| 0.85 | 52.79 | 1.4794 | −25.85 | −10.75 | 360 | 87.2% | 1.19 |
| **0.99 (adopted)** | **53.80** | **1.4859** | −25.85 | −11.67 | 371 | 88.3% | 1.21 |
| 1.15 | 54.37 | 1.4867 | −25.85 | −12.18 | 234 | 88.7% | 1.22 |
| 1.30 | 54.60 | 1.4849 | −25.85 | −12.17 | 234 | 88.8% | 1.22 |

**Leverage ceiling** (target vol 0.99):

| ceiling | CAGR | Sharpe | maxDD | worst 12m | longest UW | survival | mean lev |
|---|---|---|---|---|---|---|---|
| 2.0 (Reg T max) | 30.73 | 1.4987 | −14.98 | −5.42 | 159 | 45.7% | 0.70 |
| 2.5 | 38.55 | 1.4951 | −18.64 | −7.47 | 159 | 68.7% | 0.88 |
| 3.0 | 46.28 | 1.4911 | −22.26 | −9.70 | 233 | 82.3% | 1.04 |
| **3.5 (adopted)** | **53.80** | **1.4859** | −25.85 | −11.67 | 371 | 88.3% | 1.21 |
| 4.0 | 61.01 | 1.4776 | −29.38 | −13.26 | 372 | 91.7% | 1.36 |

Sharpe is flat across both dials (1.435–1.487 and 1.478–1.499): the frontier is
a straight risk line, so the choice is a risk-tolerance choice, not an
optimisation.  The adopted 0.99 / 3.5x sits where survival (88.3%) clears the
plan bar (29.70% CAGR) with the smallest maxDD that still does.

**Reg T constraint.**  A Reg T retail margin account caps overnight gross at
**2.0x** (50% initial margin).  At 2.0x the book is 30.73% CAGR / −14.98% maxDD
/ 45.7% survival — it clears the 29.70% plan bar only barely and fails the
bootstrap survival bar.  **3.5x gross needs portfolio margin** (or a broker
that allows it); see item 8.

## Item 6 — trial ledger + deflated Sharpe

`results/trial_ledger.json`: 68 recorded headline-era trials across 7 sources
(audit_sweep2 15, audit_sweep2_fine 7, flat_test 6, cash_sweep 5,
core_satellite 15, sleeve_blend 10, frontier 11), plus the 19-item rejected
archive from the wiki so nothing is re-tried blindly.

Deflated Sharpe (Bailey & López de Prado 2014), headline returns, T = 2,260,
skew 0.797, kurtosis 12.62:

| N trials | SR0 (annual) | z | DSR |
|---|---|---|---|
| 68 (recorded) | 0.4715 | 3.116 | **0.9991** |
| 200 | 0.5452 | 2.890 | 0.9981 |
| 500 | 0.6017 | 2.716 | 0.9967 |
| 1,000 | 0.6417 | 2.593 | 0.9952 |
| 5,000 | 0.7269 | 2.331 | 0.9901 |

The headline Sharpe (1.486) survives deflation against 68 recorded trials and
against 5,000 hypothetical ones.  **Reject-if rules** (published with the
ledger): a candidate is rejected if dSharpe p5 ≤ 0, or if it costs > 2pp CAGR
without a p5 > 0 Sharpe gain, or if it needs a parameter outside the flat
neighbourhood, or if it fails the cost/financing stress.

## Item 9 — crisis / stress replays

| window | headline | SPY | maxDD in window | worst day | mean lev |
|---|---|---|---|---|---|
| COVID 2020-02-19..03-23 | −3.80% | −33.40% | −8.54% | −3.58% | 0.32 |
| COVID recovery 03-23..08-18 | +72.74% | +48.66% | −9.72% | −7.31% | 1.77 |
| Q4 2018 09-20..12-24 | −6.59% | −18.70% | −7.87% | −3.47% | 0.45 |
| bear 2022 01-03..10-12 | +0.88% | −24.06% | −13.42% | −6.67% | 0.60 |
| momentum crash 2023-12..2024-03 | +6.74% | +15.43% | −24.47% | −10.94% | 2.96 |
| flat 2025 02-13..07-18 | +2.51% | +4.64% | −20.72% | −5.40% | 1.70 |
| flat 2021-09..2023-03 | +1.23% | −9.85% | −25.85% | −7.44% | 1.02 |

The gate does its job in every crisis (mean lev 0.32 in COVID, 0.60 in 2022).
The one fully-invested stress is the momentum crash: mean lev 2.96, −24.47%
drawdown, worst day −10.94%.

**Margin-call gap stress** (25% maintenance, adverse move that puts equity at
the floor): 2.0x → 33.3%, 2.5x → 20.0%, 3.0x → 11.1%, **3.5x → 4.76%**,
4.0x → 0% (already below maintenance).  The book's worst day was **−12.78%**
(2017-01-17) and its peak leverage **3.87x** — at 3.5x gross a 4.8% adverse gap
triggers a margin call, and the book has had five days worse than −8%.  This is
the single strongest argument for portfolio margin with a maintenance buffer,
or for capping gross at 3.0x (11.1% gap) in a real-money account.
