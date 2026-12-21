# Sequence risk — fixing the plan's constraint, not the timing

`tmp/seq_risk.py` → `results/seq_risk.json`. Same zero-financing headline book,
same four scenario overlays as `audit_haircut.py`, same academic Sep/May grid
(2030-09 → 2034-05), same 3000-path stationary bootstrap (seed 11, block 20).
Only the plan's structural constraint changes — no payment date moves.

Baseline: $100k from 2027-03-01, 8 × $50k. Scenario D (stressed $25–50M) funds
6/8 on the realized replay and is wiped out at 2033-09; bootstrap 8/8 = 57.1%.

| constraint | A | B | C | D | D replay | req CAGR |
|---|---:|---:|---:|---:|---|---:|
| baseline 8 × $50k | 88.6% | 84.8% | 78.0% | 57.1% | 6/8, $0 | 29.62% |
| 8 × $45k | 91.1% | 88.0% | 83.0% | 63.1% | 7/8, $0 | 27.00% |
| 8 × $40k | 93.7% | 90.9% | 86.3% | 69.9% | 8/8, $113,364 | 24.16% |
| 8 × $35k | 96.2% | 94.0% | 90.2% | 76.8% | 8/8, $281,387 | 21.04% |
| **8 × $30k** | **98.2%** | **96.6%** | **93.9%** | **84.1%** | **8/8, $449,410** | **17.55%** |
| 8 × $25k | 99.2% | 98.6% | 97.0% | 89.1% | 8/8, $617,433 | 13.59% |
| $125k start, 8 × $50k | 93.7% | 90.9% | 86.3% | 69.9% | 8/8, $141,706 | 24.16% |
| $150k start, 8 × $50k | 97.0% | 94.7% | 91.4% | 79.4% | 8/8, $506,092 | 19.92% |
| **$200k start, 8 × $50k** | **99.2%** | **98.6%** | **97.0%** | **89.1%** | **8/8, $1,234,866** | **13.59%** |
| cap 50% of equity | 86.5% | 82.8% | 75.0% | 53.1% | 5/8 full, $324,398 paid, $38,422 left | — |
| cap 25% of equity | 81.6% | 75.0% | 66.7% | 44.3% | 3/8 full, $294,032 paid, $183,283 left | — |
| de-risk 0.75x after first payment | 85.4% | 81.2% | 73.8% | 52.2% | 6/8, $0 | — |
| de-risk 0.50x after first payment | 80.9% | 75.0% | 67.2% | 46.9% | 6/8, $0 | — |

Survival = fraction of bootstrap paths paying all 8 instalments in full.
`req CAGR` = constant CAGR that funds the plan in full (bisected).

## What the sweep says

- **The constraint that fails is the instalment-to-capital ratio.** $50k is 50%
  of the $100k start; the plan needs 29.62% constant CAGR and D's realized path
  clears that by only 5.2pp, so the sequence decides. Cut the instalment or
  raise the capital and the same book, same dates, same frictions clears D.
- **Breakeven for D:** the largest fixed instalment that funds 8/8 on the
  realized replay is **$43,374**; the largest with bootstrap survival ≥ 80% is
  **$32,795**.
- **De-risking after the first payment makes it worse** (D 57.1% → 52.2% at
  0.75x, 46.9% at 0.50x; A 88.6% → 85.4% → 80.9%). Confirms the glide trap: the
  book's edge is the drift, and the withdrawal phase is where it is needed.
- **Equity-capped payments stop the wipeout but do not fix the shortfall.**
  Paying min($50k, f × equity) keeps the book alive 100% of the time, but on D's
  replay a 50% cap pays $324k of $400k (5/8 full) and P(full $400k) falls to
  53.1% (44.3% at a 25% cap). Median delivered stays $400k; the p10 delivered
  rises from $0 to ~$162k. It is insurance against zero, not a plan fix.
- **The clean fix is sizing.** At $100k, **$30k × 8 = $240k** funds 8/8 on D's
  replay with $449k left and lifts D to 84.1% — the same as B's baseline at
  $50k — with the required CAGR down from 29.62% to 17.55%. To keep the full
  $50k × 8 = $400k, the capital must be **$200k** (D 89.1%, required CAGR
  13.59%).

Validation: the vectorized bootstrap reproduces `honest_ladder.survival` on
scenario A (89.3% ref vs 88.6% at 3000 paths, 89.0% at 20k paths) and the
baseline D replay reproduces `audit_plan.json` table_b (6/8, final $0).
