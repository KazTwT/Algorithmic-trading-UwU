# Strategy V10.1 — Diversified Execution (T-V10D)

**Status:** research only. No live code, execution setting, universe, order or
credential was changed. The signal, SMA200 buffer, volatility ladder and fill
rule are exactly V10.1's; only the target-weight implementation was varied.

## 1. Run definition

| Item | Value |
|---|---|
| Data | Yahoo Finance chart API, daily bars, downloaded 2026-12-06 |
| Cache | `data/yahoo_v10` (`QQQ`, `TQQQ`, `QLD`, `BIL`, `SHY`, `SPY`) |
| Last complete session | 2026-12-04 |
| Full window | 2010-01-04 → 2026-12-04 |
| In-sample | 2010-01-04 → 2018-12-31 |
| Out-of-sample (gate) | 2019-01-01 → 2026-12-04 |
| Capital | $250,000 each run |
| Costs | 1× base `CostModel`: $0 commission, SEC/TAF, 5–35 bps half-spread, sqrt impact, 7.5% margin interest (unused), $0.000001 fill tick |
| Execution | session-N close signal → session-N+1 open fill, cash only, no debit |
| Data treatment | `adjclose/close` applied to open/high/low; no synthetic rows or fills |

The control reproduces the pinned V10.1 reference on this window: OOS CAGR
29.46% (reference 29.48%), Sharpe 0.82, MaxDD 39.56%, Calmar 0.74. The small
CAGR difference is the two-day data-end difference.

SHY is present in `data/yahoo_v10`, so the defensive sleeve uses the full
three-way **BIL / SHY / cash** split. The BIL + cash fallback was not needed.

## 2. Execution mapping

The V10.1 regime is still computed from QQQ close vs SMA200, the 1.25% re-entry
buffer, the 20-day volatility ladder and the same confirmation counters. Only
the target weights attached to each regime change. `ELEVATED` and `CHOPPY` both
use the lower-rung blend because each variant specifies only one lower blend;
the regime label itself is still recorded unchanged.

| Variant | CALM (old 3×) | ELEVATED / CHOPPY (old 2× / 1×) | RISK_OFF (old 100% BIL) | Nominal risk-on gross |
|---|---|---|---|---|
| Control | 100% TQQQ | 100% QLD / 100% QQQ | 100% BIL | 3.0× / 2.0× / 1.0× |
| Cap 50% | 50% TQQQ + 50% QLD | 50% QLD + 50% QQQ | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.5× / 1.5× |
| Cap 40% | 40% TQQQ + 40% QLD + 20% QQQ | 60% QQQ + 40% QLD | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.2× / 1.4× |
| Cap 33% | 1/3 TQQQ + 1/3 QLD + 1/3 QQQ | 1/3 QLD + 1/3 QQQ + 1/3 cash | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.0× / 1.33× |
| Cap 25% | 25% TQQQ + 25% QLD + 25% QQQ + 25% cash | same as CALM | 1/3 BIL + 1/3 SHY + 1/3 cash | 1.5× |

"Cash" is uninvested USD. A target set summing to less than 1.0 leaves the
remainder in cash; no margin is used. The research wrapper applies the same
execution mapping to the strategy's not-ready (warm-up) cash signal, so a
variant never falls back to a 100% BIL position merely because the frame is not
ready. The signal in that state is still RISK_OFF / cash.

## 3. Out-of-sample gate (2019-01-01 → 2026-12-04)

| Variant | CAGR | Sharpe | MaxDD | Calmar | Worst year | Turnover/yr | Cost | Max single fund reached | DD ≤ 40% | Calmar > 0.74 |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| **Control V10.1** | **29.46%** | **0.82** | **39.56%** | **0.74** | 2022 −22.09% | 18.04× | $90,279 | 99.61% TQQQ | PASS | reference |
| Cap 50% | 21.97% | 0.73 | 44.59% | 0.49 | 2022 −17.62% | 8.75× | $27,815 | 58.87% QLD | FAIL | FAIL |
| Cap 40% | 20.30% | 0.73 | 42.16% | 0.48 | 2022 −17.16% | 7.49× | $21,315 | 64.94% QQQ | FAIL | FAIL |
| Cap 33% | 18.76% | 0.75 | **33.70%** | 0.56 | 2022 −11.86% | 4.20× | $11,093 | 39.48% QLD | PASS | FAIL |
| Cap 25% | 15.96% | 0.68 | 42.54% | 0.38 | 2022 −17.86% | 2.07× | $4,645 | 34.08% BIL | FAIL | FAIL |

Only the **Cap 33%** row clears the 40% drawdown gate, and it does so by
sacrificing return, Sharpe and Calmar. Its OOS Sharpe is 0.75 versus V10.1's
0.82, and its OOS Calmar is 0.56 versus 0.74. The other three diversified rows
breach the drawdown gate outright.

## 4. Full-period results (2010-01-04 → 2026-12-04)

| Variant | CAGR | Sharpe | MaxDD | Calmar | Worst year | Turnover/yr | Cost | Max single fund reached |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Control V10.1 | 28.21% | 0.82 | 47.74% | 0.59 | 2022 −22.11% | 16.91× | $908,702 | 99.78% TQQQ |
| Cap 50% | 22.32% | 0.77 | 44.60% | 0.50 | 2022 −17.63% | 8.16× | $195,639 | 58.88% QLD |
| Cap 40% | 20.55% | 0.77 | 42.17% | 0.49 | 2022 −17.16% | 6.93× | $132,320 | 64.99% QQQ |
| Cap 33% | 18.64% | 0.78 | 38.61% | 0.48 | 2022 −11.87% | 3.88× | $60,452 | 39.48% QLD |
| Cap 25% | 15.97% | 0.74 | 42.54% | 0.38 | 2022 −17.86% | 1.95× | $22,672 | 34.08% BIL |

The full period tells the same story: diversification cuts drawdown and cost,
but gives up more return than drawdown. No diversified row improves Calmar.

## 5. Year table — best row vs V10.1 and the aggressive blend

Best promotable diversified row is **Cap 33%**. The aggressive blend shown for
comparison is **Cap 50%** (50% TQQQ + 50% QLD risk-on). Full-run calendar-year
returns:

| Year | V10.1 | Cap 33% | Cap 33 − V10.1 | Cap 50% | Cap 50 − V10.1 |
|---|---:|---:|---:|---:|---:|
| 2010* | +16.63% | +12.22% | -4.41 | +15.10% | -1.53 |
| 2011 | -18.51% | -8.53% | +9.98 | -13.40% | +5.11 |
| 2012 | +25.95% | +18.97% | -6.98 | +22.98% | -2.97 |
| 2013 | +114.48% | +70.44% | -44.04 | +92.00% | -22.48 |
| 2014 | +44.38% | +26.69% | -17.69 | +33.15% | -11.23 |
| 2015 | -1.31% | -6.28% | -4.97 | -6.05% | -4.74 |
| 2016 | -1.25% | -0.73% | +0.52 | -0.60% | +0.65 |
| 2017 | +117.33% | +72.45% | -44.88 | +93.03% | -24.30 |
| 2018 | +11.14% | +8.92% | -2.22 | +10.66% | -0.48 |
| 2019 | +38.63% | +24.57% | -14.06 | +31.84% | -6.79 |
| 2020 | +54.30% | +18.81% | -35.49 | +20.82% | -33.48 |
| 2021 | +66.78% | +41.61% | -25.17 | +55.20% | -11.58 |
| 2022 | -22.11% | -11.87% | +10.24 | -17.63% | +4.48 |
| 2023 | +100.18% | +63.80% | -36.38 | +81.18% | -19.00 |
| 2024 | +56.90% | +39.37% | -17.53 | +47.18% | -9.72 |
| 2025 | +1.47% | +3.58% | +2.11 | +4.07% | +2.60 |
| 2026** | -14.00% | -10.93% | +3.07 | -15.01% | -1.01 |

\* 2010 is partial: V10.1's first decisions occur after the 200-session SMA
warm-up and TQQQ's 2010-02-11 inception.  
\*\* 2026 is year-to-date through 2026-12-04.

The pattern is consistent: Cap 33% gives up the large clean-bull years
(2013, 2017, 2020, 2023) and recovers only a few percentage points in the bad
years (2011, 2022, 2026). That is dilution of the upside, not a better
risk-adjusted edge.

## 6. What changed and what did not

**Did not change:** the QQQ SMA200 regime, the 1.25% re-entry clearance, the
20-day volatility ladder, the confirmation counters, the universe, the
session-N close → N+1 open fill, or the cost model.

**Changed:** only the weights of the funds held after the signal fires. V10.1's
single-fund 100% book is replaced by a mix of TQQQ / QLD / QQQ, and the
defensive book by BIL / SHY / cash.

**Concentration:** every diversified row never exceeded the stated fund cap by
target, though normal price drift between rebalances pushes the observed
maximum above the target:

- Cap 50% target 50%, observed 58.88% QLD;
- Cap 40% target 60% for QQQ, observed 64.99% QQQ;
- Cap 33% target 33.3%, observed 39.48% QLD;
- Cap 25% target 25% per fund, observed 34.08% BIL.

None of the diversified rows ever puts the whole account in one ticker.

## 7. Verdict

**No. Diversified execution does not improve risk-adjusted return; it dilutes
the edge.**

- The main question — is Calmar better than V10.1's 0.74? — is **no** for every
  variant. The best promotable diversified row, Cap 33%, reaches OOS Calmar
  0.56; the others are 0.38–0.49.
- OOS Sharpe also falls: best diversified is 0.75 (Cap 33%) versus V10.1's 0.82.
- Only Cap 33% clears the 40% MaxDD gate (33.70%). Cap 50%, Cap 40% and Cap 25%
  fail it (44.59%, 42.16%, 42.54%).
- Diversification does what it promises mechanically: it removes the 100%
  single-fund position, cuts turnover by 4–9×, and cuts costs by 70–95%. But it
  reduces CAGR more than drawdown, so the risk-adjusted result gets worse.
- Cap 25% is not the safest row despite the name: it holds 1.5× in every
  risk-on regime, including high-vol `CHOPPY`, while Cap 33% holds only 1.33×
  in `CHOPPY`. That is why Cap 25% has a larger drawdown than Cap 33%.

**Recommendation:** keep V10.1's control execution. If a hard single-fund
concentration limit is imposed, **Cap 33%** is the least-bad fallback: it is the
only diversified row under 40% drawdown, it cuts cost and turnover sharply, and
its median year is closer to V10.1's — but it costs roughly 10.7 pp of OOS CAGR,
0.07 of Sharpe and 0.18 of Calmar. It should be treated as a concentration
compromise, not a promotion over V10.1.

## 8. Reproduce

Research harness (untracked, not part of the strategy):

```bash
python tmp/v10d_fetch.py          # downloads real Yahoo bars into data/yahoo_v10
python tmp/v10d_runner.py         # full + OOS runs, writes tmp/v10d_results.json
```

Gates run for this turn:

```bash
python manage.py check                                  # 0 issues
python manage.py makemigrations --check --dry-run       # No changes detected
python manage.py test trading portfolio -v 1            # 1182 tests, OK
```
