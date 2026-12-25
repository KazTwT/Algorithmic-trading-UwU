# Idle-cash T-bill sweep on the four-cap V8 headline book

Item 2 of the strategy-excellence addendum.  Script: `tools/loop/cash_sweep.py`
(builder `tools/loop/headline_book.py`).  Data: `results/cash_sweep.json`.
Run: `.\.venv\Scripts\python.exe -B tools\loop\cash_sweep.py` (~45 s).

## Question

The headline replay assumes **0% on cash** and the live V8 book holds idle cash
uninvested.  V8 is in cash or partly in cash 48.6% of sessions (mean cash weight
23.4% of equity).  What does sweeping that idle cash to T-bills earn, at the
actual historical bill-rate path, net of costs?

## Method

- Bill path: `data/sec_tenders/treasury_rates.csv` `y3m` (annualised decimal),
  daily accrual `y3m / 252`, forward-filled onto the panel sessions.
  Mean 2.05%/yr over 2017-2025 (1.08% 2017-2021, 4.89% 2023-2025, max 5.63%).
- Engine hook: `edge_hunt.engine(..., rf=..., rf_positive_only=True)` — the bill
  rate accrues on **positive** cash only; the margin loan stays on the
  headline's flat 2.5% `fin_spread`.  Base = `rf=None` (0% on cash).
- Same four-cap headline, same cap paths, same 2.5bp/side cost.  Paired
  stationary block bootstrap (2,000 draws, block 20, seed 20260101) of the
  Sharpe difference vs the cached headline series.
- Fee sensitivity: 10bp/yr fund fee (BIL 0.14%, SGOV 0.09%).
- Financing sensitivity: `realistic` = bill rate on the whole cash balance
  (idle cash earns the bill, the loan pays bill + 1.5%) and `realistic_3` =
  bill + 3.0%.  These price the *loan*, not the sweep.

## Result

| variant | CAGR | ΔCAGR | Sharpe | ΔSharpe | maxDD | p5 | p(Δ>0) |
|---|---|---|---|---|---|---|---|
| base (0% cash, 2.5% loan) | 53.80 | — | 1.4859 | — | −25.85 | — | — |
| **sweep** (bill on idle cash, 2.5% loan) | **54.59** | **+0.79** | **1.5017** | **+0.0158** | −25.85 | **+0.0105** | 1.00 |
| sweep_fee (10bp fund fee) | 54.55 | +0.75 | 1.5011 | +0.0152 | −25.85 | +0.0100 | 1.00 |
| realistic (bill + 1.5% loan) | 52.50 | −1.30 | 1.4599 | −0.0260 | −25.80 | −0.0436 | 0.005 |
| realistic_3 (bill + 3.0% loan) | 50.91 | −2.89 | 1.4275 | −0.0584 | −25.87 | −0.0793 | 0.00 |
| sweep + 1.5% loan (cheap-loan sensitivity) | 55.67 | +1.87 | 1.5232 | +0.0373 | −25.80 | +0.0321 | 1.00 |

The sweep is a pure accounting change: it does not touch the signal, the caps,
the regime gate or the leverage.  It adds **+0.79pp CAGR / +0.0158 Sharpe**,
leaves maxDD unchanged, and the paired bootstrap puts the Sharpe gain above
zero at the 5th percentile (p5 +0.0105, p(Δ>0) = 1.00).  The 10bp fund fee
costs 0.04pp of the gain.

## Flat-period effect

| window | base ann | sweep ann | Δ |
|---|---|---|---|
| 2021-09-08..2023-03-02 (371 sessions, −25.85%) | 0.83% | 1.59% | +0.76pp |
| 2025-02-13..2025-07-18 (105 sessions, −20.72%) | 6.00% | 7.37% | +1.37pp |

Worst rolling 12m: −11.67% → −11.31%.  Rolling 12m negative share 3.9% → 3.4%.
Longest underwater 371 → 360 sessions.  Time underwater 88.3% → 88.1%.
The sweep does not fix the flat stretches (the gate is doing that on purpose);
it just stops the idle cash from earning nothing while they happen.

## Financing is the bigger number

The headline's flat 2.5% loan is optimistic in a high-rate world: at bill + 1.5%
the same book is 52.50% CAGR (−1.30pp) and at bill + 3.0% it is 50.91%
(−2.89pp).  That is the item-7/8 finding, not a reason to skip the sweep: the
sweep is worth +0.79pp and the financing assumption is worth −1.3 to −2.9pp.
Both belong in the honest number.

## Verdict

**Clean, mechanical, pre-registered, and it clears the bar** (dSharpe p5 > 0,
maxDD unchanged, no parameter fitted).  Recommended: implement paper-first as
an opt-in setting (`v8_cash_sweep`), default off until the live parity gate.

Live feasibility (Alpaca paper): BIL and SGOV are both tradable, commission-free,
T+1 settlement, ~1bp spread; the sweep leg is one extra order per rebalance
when gross < 1 and a sell-to-zero when gross returns to 1.  The book already
sizes `equity * CASH_CUSHION * gross`, so the idle budget is
`equity * CASH_CUSHION * (1 - gross)`.  No margin or shorting is involved.
