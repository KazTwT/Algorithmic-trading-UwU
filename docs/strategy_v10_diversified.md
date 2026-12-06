# Strategy V10.1 — Diversified Execution, Return Frontier and 2x Drawdown Control (T-V10D)

**Status:** research only. No live code, execution setting, universe, order or
credential was changed. The signal, SMA200 + 1.25% re-entry buffer, 20-day
volatility ladder and session-N close -> N+1 open fill are exactly V10.1's.
Only the target weights and the portfolio-level overlays are varied.

## 1. Run definition

| Item | Value |
|---|---|
| Data | Yahoo Finance chart API, daily adjusted OHLCV, downloaded 2026-12-06 |
| Caches | `data/yahoo_v10` (QQQ, TQQQ, QLD, BIL, SHY, SPY); `data/yahoo_v11` (17-ETF trend universe) |
| Last complete session | 2026-12-04 |
| Full window | 2010-01-04 -> 2026-12-04 (first signal after the 200-session warm-up) |
| Out-of-sample gate | 2019-01-01 -> 2026-12-04 |
| Capital | $250,000 per run; OOS dollar figures are re-based to a fresh $250,000 book |
| Costs | 1x base `CostModel`: $0 commission, SEC/TAF, 5-35 bps half-spread, sqrt impact, 5% prior-volume cap, $0.000001 tick |
| Margin | 7.5% annual on the debit balance, charged only when account gross > 1.0x |
| Execution | session-N close signal -> session-N+1 open fill, long only, no synthetic data or fills |
| Monte Carlo | 1,000 circular block-bootstrap paths of OOS daily returns, 20-session blocks, seed 12345 |

The control reproduces the pinned V10.1 reference within the expected
data/rounding tolerance: **OOS CAGR 29.40% vs 29.48%, Sharpe 0.82 vs 0.82,
MaxDD 39.73% vs 39.56%, Calmar 0.74 vs 0.74**; full-run CAGR 28.13% vs 28.22%.
The small gap is the two-day data-end difference, fractional sizing in this
research harness and fill rounding. The signal is imported from
`trading.services.strategy_v10` unchanged.

Two different "x" meanings are used, and the tables label them:

* **Account gross** = fund notional / account equity. This is the leverage used
  in the max-return frontier and the 2x overlay baseline; only that part of the
  book above 1.0x pays margin interest.
* **QQQ-equivalent exposure** = `sum(weight_i * fund_leverage_i)`. The
  diversified variants use this definition, because the brief itself calls
  50% TQQQ + 50% QLD "2.5x". A diversified "2x" book therefore holds at most
  ~1.0x notional and pays no margin.

SHY is present in the cache, so the defensive sleeve uses the full **BIL / SHY /
cash** split. The BIL + cash fallback was not needed.

## 2. Part A — diversified execution variants

### 2.1 Execution mapping

The V10.1 regime is still computed from QQQ close vs SMA200, the 1.25%
re-entry buffer, the 20-day volatility ladder and the same confirmation
counters. Only the weights attached to each regime change. `ELEVATED` and
`CHOPPY` both use the lower-rung blend because each variant specifies one lower
blend; the regime label itself is unchanged.

| Variant | CALM (old 3x) | ELEVATED / CHOPPY (old 2x / 1x) | RISK_OFF (old 100% BIL) | Nominal QQQ exposure |
|---|---|---|---|---|
| Control | 100% TQQQ | 100% QLD / 100% QQQ | 100% BIL | 3.0x / 2.0x / 1.0x |
| Cap 50% | 50% TQQQ + 50% QLD | 50% QLD + 50% QQQ | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.5x / 1.5x |
| Cap 40% | 40% TQQQ + 40% QLD + 20% QQQ | 60% QQQ + 40% QLD | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.2x / 1.4x |
| Cap 33% | 1/3 TQQQ + 1/3 QLD + 1/3 QQQ | 1/3 QLD + 1/3 QQQ + 1/3 cash | 1/3 BIL + 1/3 SHY + 1/3 cash | 2.0x / 1.33x |
| Cap 25% | 25% TQQQ + 25% QLD + 25% QQQ + 25% cash | same as CALM | 1/3 BIL + 1/3 SHY + 1/3 cash | 1.5x / 1.5x |

"Cash" is uninvested USD. A target set summing below 1.0 leaves the remainder in
cash. The research wrapper applies the same mapping to the strategy's not-ready
(warm-up) cash signal, so a variant never falls back to a 100% BIL position
merely because the frame is not ready.

### 2.2 OOS gate (2019-01-01 -> 2026-12-04)

| Variant | CAGR | Sharpe | MaxDD | Calmar | Worst year | Turnover/yr | Cost | Max single fund | DD <= 40% | Calmar > 0.74 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **Control V10.1** | **29.40%** | **0.82** | **39.73%** | **0.74** | 2022 -22.22% | 18.10x | $103,136 | 99.9% TQQQ | PASS | reference |
| Cap 50% | 21.76% | 0.72 | 45.24% | 0.48 | 2022 -18.32% | 9.12x | $29,402 | 51.8% QLD | FAIL | FAIL |
| Cap 40% | 20.30% | 0.73 | 42.15% | 0.48 | 2022 -17.23% | 7.83x | $22,805 | 61.7% QQQ | FAIL | FAIL |
| Cap 33% | 18.76% | 0.75 | **33.80%** | 0.55 | 2022 -12.64% | 4.57x | $12,262 | 35.2% QLD | PASS | FAIL |
| Cap 25% | 15.37% | 0.66 | 41.75% | 0.37 | 2022 -18.33% | 2.29x | $5,086 | 34.1% BIL | FAIL | FAIL |

Only **Cap 33%** clears the 40% drawdown gate, and it does so by sacrificing
return, Sharpe and Calmar. Its OOS Sharpe is 0.75 versus V10.1's 0.82, and its
OOS Calmar is 0.55 versus 0.74. The other three diversified rows breach the
drawdown gate outright.

### 2.3 Full-period results (2010-01-04 -> 2026-12-04)

| Variant | CAGR | Sharpe | MaxDD | Calmar | Worst year | Turnover/yr | Cost | Max single fund |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Control V10.1 | 28.13% | 0.82 | 49.37% | 0.57 | 2022 -22.22% | 17.25x | $924,526 | 100.0% TQQQ |
| Cap 50% | 22.37% | 0.77 | 45.24% | 0.49 | 2022 -18.32% | 8.52x | $205,189 | 51.9% QLD |
| Cap 40% | 20.56% | 0.77 | 42.15% | 0.49 | 2022 -17.23% | 7.29x | $138,615 | 61.7% QQQ |
| Cap 33% | 18.77% | 0.79 | 38.48% | 0.49 | 2022 -12.64% | 4.27x | $66,504 | 35.6% QLD |
| Cap 25% | 15.57% | 0.73 | 41.75% | 0.37 | 2022 -18.33% | 2.19x | $23,971 | 34.1% BIL |

The full period tells the same story: diversification cuts drawdown and cost,
but gives up more return than drawdown. No diversified row improves Calmar.

### 2.4 Year table — best row (Cap 33%) against V10.1 and the aggressive blend

The best promotable diversified row is **Cap 33%**. The aggressive blend shown
for comparison is **Cap 50%** (50% TQQQ + 50% QLD risk-on). Full-run calendar
returns:

| Year | V10.1 | Cap 33% | Cap 33 - V10.1 | Cap 50% |
|---|---:|---:|---:|---:|
| 2010* | +16.87% | +12.34% | -4.53 | +15.20% |
| 2011 | -18.56% | -8.33% | +10.23 | -13.65% |
| 2012 | +26.15% | +19.71% | -6.44 | +23.33% |
| 2013 | +115.32% | +69.34% | -45.98 | +91.07% |
| 2014 | +44.66% | +27.54% | -17.12 | +35.97% |
| 2015 | -4.15% | -6.05% | -1.90 | -6.25% |
| 2016 | -1.20% | -0.47% | +0.73 | -0.46% |
| 2017 | +117.87% | +70.98% | -46.89 | +92.93% |
| 2018 | +11.15% | +10.26% | -0.89 | +11.23% |
| 2019 | +38.82% | +25.13% | -13.69 | +32.29% |
| 2020 | +54.55% | +18.25% | -36.30 | +19.02% |
| 2021 | +67.10% | +40.65% | -26.45 | +54.35% |
| 2022 | -22.22% | -12.64% | +9.58 | -18.32% |
| 2023 | +100.81% | +64.65% | -36.16 | +82.07% |
| 2024 | +56.89% | +40.21% | -16.68 | +49.68% |
| 2025 | +1.88% | +3.39% | +1.51 | +2.84% |
| 2026** | -14.20% | -10.24% | +3.96 | -14.71% |

\* 2010 is partial: the first decisions occur after the 200-session SMA warm-up.
\*\* 2026 is year-to-date through 2026-12-04.

The pattern is consistent: Cap 33% gives up the large clean-bull years (2013,
2017, 2020, 2023) and recovers only a few points in the bad years (2011, 2022,
2026). That is dilution of the upside, not a better risk-adjusted edge.

### 2.5 Concentration

Every diversified row stayed under its stated per-fund target at the rebalance,
though price drift between rebalances pushes the observed maximum above target:

* Cap 50% target 50%, observed 51.8% QLD;
* Cap 40% target 60% for QQQ, observed 61.7% QQQ;
* Cap 33% target 33.3%, observed 35.2% QLD;
* Cap 25% target 25% per fund, observed 34.1% BIL.

No diversified row ever put the whole account in one ticker.

### 2.6 Part A verdict

**No. Diversified execution does not improve risk-adjusted return; it dilutes
the edge.**

* The main question — is Calmar better than V10.1's 0.74? — is **no** for every
  variant. The best promotable diversified row, Cap 33%, reaches OOS Calmar
  0.55; the others are 0.37-0.48.
* OOS Sharpe also falls: best diversified is 0.75 (Cap 33%) versus V10.1's 0.82.
* Only Cap 33% clears the 40% MaxDD gate (33.80%). Cap 50%, Cap 40% and Cap 25%
  fail it (45.24%, 42.15%, 41.75%).
* Diversification does what it promises mechanically: it removes the 100%
  single-fund position, cuts turnover by 2-8x, and cuts cost by 70-95%. But it
  reduces CAGR more than drawdown, so the risk-adjusted result gets worse.
* Cap 25% is not the safest row despite the name: it holds 1.5x QQQ-equivalent
  in every risk-on regime, including high-vol `CHOPPY`, while Cap 33% holds only
  1.33x in `CHOPPY`. That is why Cap 25% has a larger drawdown than Cap 33%.

**Recommendation:** keep V10.1's control execution. If a hard single-fund
concentration limit is imposed, **Cap 33%** is the least-bad fallback: it is the
only diversified row under 40% drawdown, it cuts cost and turnover sharply, and
its median year is closer to V10.1's — but it costs roughly 10.6 pp of OOS CAGR,
0.07 of Sharpe and 0.19 of Calmar.

## 3. Part B — maximum-return frontier

### 3.1 What is levered

* **V10.1 sleeve:** the same single-fund V10.1 book with its risk-on notional
  scaled to account gross 1.0x, 1.25x, 1.5x or 2.0x. The RISK_OFF sleeve stays
  at 1.0x BIL and is not levered (leveraging a T-bill at 7.5% would lose money).
* **Risk-parity blend:** the V11-BLEND risk-parity book (V10.1 + 185-session
  trend ensemble, inverse 63-session vol, A capped 20-80%, monthly rebalance,
  5 bps sleeve turnover), scaled to account gross 1.0x, 1.5x or 2.0x.
* **Trend book:** the V11-T selected book (185-session absolute trend, top 8,
  equal weight across names held, monthly rebalance, cash when nothing trends)
  at the V11 Track L 20% and 30% volatility rungs, i.e. static gross 2.0x and
  3.0x. The 1.0x book is shown as a reference. This is the same static-rung test
  as the V11 trend scorecard, not a trailing-vol scaler.

Above 1.25x is a **labelled diagnostic and not promotable**. Margin interest is
charged on the borrowed part at the pinned 7.5%. Recovery need is the gain
required to get back to the prior peak from that row's own MaxDD; a 50% loss
needs **+100%** just to break even.

### 3.2 Frontier table (OOS, 2019-01-01 -> 2026-12-04)

| Book / rung | Account gross | CAGR | Sharpe | MaxDD | Worst year | Calmar | Margin interest | MC 5th-pct CAGR | MC 95th-pct MaxDD | P(touch 50% DD) | Recovery need | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| V10.1 1.0x | 1.00 | 29.40% | 0.82 | 39.73% | 2022 -22.22% | 0.74 | $0 | +0.10% | 78.29% | 72.0% | +65.9% | **promotable** |
| V10.1 1.25x | 1.25 | 31.82% | 0.79 | 47.77% | 2022 -27.74% | 0.67 | $176,340 | -4.42% | 87.21% | 93.7% | +91.5% | not promotable (DD > 40%) |
| V10.1 1.5x | 1.50 | 32.42% | 0.76 | 55.01% | 2022 -32.85% | 0.59 | $405,493 | -10.06% | 93.13% | 99.5% | +122.3% | **DIAGNOSTIC** |
| V10.1 2.0x | 2.00 | 28.59% | 0.74 | 69.96% | 2026 -44.08% | 0.41 | $870,433 | -23.34% | 98.43% | 100.0% | +232.9% | **DIAGNOSTIC** |
| Risk-parity 1.0x | 1.00 | 22.17% | **1.11** | **25.84%** | 2022 -5.02% | **0.86** | $0 | +10.68% | 37.01% | 0.3% | +34.8% | **promotable** |
| Risk-parity 1.5x | 1.50 | 28.13% | 0.99 | 37.17% | 2022 -11.14% | 0.76 | $266,448 | +10.37% | 52.92% | 8.6% | +59.2% | **DIAGNOSTIC** |
| Risk-parity 2.0x | 2.00 | **33.03%** | 0.92 | 47.25% | 2022 -17.05% | 0.70 | $683,589 | +8.84% | 66.80% | 41.5% | +89.6% | **DIAGNOSTIC** |
| Trend 1.0x (reference) | 1.00 | 16.22% | 1.02 | 22.30% | 2022 +4.65% | 0.73 | $1,243 | +7.98% | 32.36% | 0.0% | +28.7% | promotable reference |
| Trend 2.0x | 2.00 | 22.44% | 0.79 | 41.55% | 2022 -2.90% | 0.54 | $415,792 | +5.61% | 61.94% | 28.5% | +71.1% | **DIAGNOSTIC** |
| Trend 3.0x | 3.00 | 24.99% | 0.71 | 57.37% | 2022 -13.71% | 0.44 | $970,213 | +0.04% | 81.13% | 82.9% | +134.6% | **DIAGNOSTIC** |

### 3.3 What the frontier says

* **The highest raw return is not at the highest leverage.** V10.1 1.5x reaches
  32.42%, but 2.0x falls to 28.59% because the 7.5% margin bill
  ($870,433 over the OOS window on a $250,000 book), volatility drag and the
  larger drawdown compound against it. V10.1 1.25x (31.82%) is the highest rung
  that stays under a 50% drawdown, but its MaxDD is still 47.77% and the MC
  probability of ever touching 50% is **93.7%**.
* **The best risk-adjusted row is the risk-parity blend at 1.0x**: Sharpe 1.11,
  MaxDD 25.84%, Calmar 0.86, MC chance of a 50% drawdown 0.3%. It is the only
  frontier row that improves Calmar over V10.1's 0.74, but it gives up 7.2 pp of
  OOS CAGR (22.17% vs 29.40%).
* **Leverage does not create a better risk-adjusted route.** Every levered row
  has a worse Calmar than its 1.0x version except the risk-parity blend, whose
  1.5x row matches V10.1's Calmar (0.76) while still being diagnostic. The
  trend book's 2x/3x rungs have Calmar 0.54/0.44 and a 28.5%/82.9% chance of a
  50% drawdown.
* **No row reaches 30% CAGR with MaxDD <= 35%.** The highest CAGR with MaxDD at
  or below 35% is the risk-parity 1.0x at 22.17%. V10.1 1.0x (29.40%) misses the
  drawdown limit by 4.7 points; risk-parity 1.5x (28.13%) misses it by 2.2
  points but is also a leverage diagnostic. The operator's 30/35 target is not
  available on this data without accepting a ruin-class drawdown.

### 3.4 Ruin arithmetic

A 50% loss needs **+100%** to get even. The table's recovery column is
`DD / (1 - DD)` for each row's own MaxDD: 40% -> +66.7%, 50% -> +100%, 57.4% ->
+134.6%, 70.0% -> +232.9%. The MC `P(touch 50% DD)` column is the share of
1,000 block-bootstrap paths that ever fall 50% from a prior peak. V10.1 1.0x is
already at **72.0%**; V10.1 1.25x is **93.7%**; the 2x sleeve, the 3x trend book
and the 2x baseline are effectively certain to touch 50% at some point. A
tuition-funded account cannot treat those as investable rungs, even when the
backtest CAGR looks attractive.

## 4. Part C — 2x gross with drawdown control

### 4.1 Baseline and overlays

Baseline is V10.1 at **2.0x account gross** (risk-on notional doubled, margin at
7.5%). The overlays are applied to that baseline:

1. **Vol targeting:** `scale = min(2.0, target_vol / trailing 63-session QQQ
   vol)`, target vols 15%, 20%, 25%, 30%. The scale is an absolute gross
   multiplier, not a second multiplier on top of 2x.
2. **Drawdown brake:** track the equity high; cut to 1.5x at -10% DD, 1.0x at
   -20%, 0.5x at -30%; restore one step after a 5% equity recovery from the
   post-cut trough (hysteresis against whipsaw).
3. **Crash filter:** hold actual cash when QQQ is below its SMA50 OR SPY
   20-session vol is above its trailing 80th percentile; re-enter when both
   clear.
4. **Diversified 2x:** equal thirds TQQQ / QLD / QQQ = exactly 2.0x
   QQQ-equivalent exposure with a 33.3% per-fund weight (inside the 50% cap),
   notional 1.0x and no margin.
5. **Combined:** the best vol target (selected by highest OOS CAGR among
   combined rows with MaxDD <= 35%) plus the drawdown brake, crash filter and
   diversified execution. The selected target is **30%**; the 15/20/25/30
   combined rows are 4.25% / 4.81% / 4.89% / 5.01% CAGR, all with MaxDD 25-29%.

### 4.2 Overlay table (OOS, 2019-01-01 -> 2026-12-04)

| Row | CAGR | Sharpe | MaxDD | Worst year | Calmar | Margin interest | Turnover/yr | Cost | Max single fund | MC 5th-pct CAGR | MC 95th-pct MaxDD | P(touch 50% DD) | Recovery need |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **2x baseline** | 28.59% | 0.74 | 69.96% | 2026 -44.08% | 0.41 | $870,433 | 43.76x | $403,799 | 232.6% TQQQ | -23.34% | 98.43% | 100.0% | +232.9% |
| Vol target 15% | 21.37% | 0.70 | 36.87% | 2026 -17.42% | 0.58 | $13,643 | 16.20x | $57,894 | 175.6% TQQQ | -3.22% | 77.26% | 65.8% | +58.4% |
| Vol target 20% | 23.99% | 0.68 | 47.66% | 2026 -25.49% | 0.50 | $101,700 | 21.86x | $101,362 | 213.2% TQQQ | -8.48% | 88.61% | 93.8% | +91.1% |
| Vol target 25% | 24.44% | 0.67 | 58.12% | 2026 -33.81% | 0.42 | $256,455 | 28.03x | $151,459 | 227.8% TQQQ | -14.86% | 94.13% | 99.5% | +138.8% |
| Vol target 30% | 22.65% | 0.65 | 68.91% | 2026 -42.64% | 0.33 | $420,445 | 34.27x | $201,694 | 227.8% TQQQ | -21.29% | 96.96% | 99.9% | +221.7% |
| Drawdown brake | 9.87% | 0.44 | 43.47% | 2022 -17.68% | 0.23 | $29,178 | 22.75x | $42,255 | 226.4% TQQQ | -11.32% | 83.22% | 79.5% | +76.9% |
| Crash filter | 4.39% | 0.42 | 71.32% | 2026 -44.56% | 0.06 | $135,746 | 53.17x | $87,858 | 229.6% TQQQ | -30.34% | 98.18% | 99.9% | +248.6% |
| Diversified 2x | 19.14% | 0.67 | 52.40% | 2022 -23.77% | 0.37 | $40 | 2.68x | $7,419 | 35.9% QLD | -4.04% | 77.99% | 62.4% | +110.1% |
| **Combined (vol 30%)** | 5.01% | 0.36 | **25.17%** | 2026 -12.65% | 0.20 | $3 | 12.79x | $16,390 | 34.4% QQQ | -5.74% | 59.21% | 15.5% | +33.6% |

### 4.3 Target: CAGR >= 30% with MaxDD <= 35%

**Not reachable.** State it plainly: no row in this table comes close.

* The 2x baseline delivers 28.59% CAGR but a **69.96%** MaxDD and a 100% MC
  probability of touching 50%. It is a ruin profile, not a 30/35 profile.
* The best return among the overlay rows is **vol target 25% at 24.44%**, but
  its MaxDD is **58.12%**. Lowering the target to 15% gets MaxDD to 36.87% —
  still above 35% — and CAGR falls to 21.37%.
* The only row under 35% MaxDD is the combined row at **25.17%**, and its CAGR
  is **5.01%**.
* Diversified execution alone (19.14% / 52.40%) does not solve it: the 2x
  QQQ-equivalent book still has a 62.4% MC chance of a 50% drawdown.
* The crash filter is the most destructive single overlay: it turns 28.59% /
  69.96% into **4.39% / 71.32%**, because at 2x it repeatedly sells after QQQ
  loses SMA50 and re-enters after the rebound. The drawdown brake reduces
  drawdown to 43.47% but also removes most of the return (9.87% CAGR), because a
  2x book that has fallen 30% needs a long recovery before the brake restores
  exposure.

To avoid blaming one overlay, an ex-crash diagnostic was also run on the
diversified 2x book: diversified + vol 30% = **15.03% CAGR / 37.27% MaxDD**;
diversified + drawdown brake = **10.16% / 34.00%**; diversified + vol 25% +
brake = **11.86% / 33.30%**. Even with the crash filter removed, the 30/35
target is not reachable on this data. The return is simply not there once the
book is both diversified and drawdown-controlled; the only way to see 30%+ is
concentrated leverage with a >50% ruin probability.

## 5. Overall verdict

1. **Diversified execution dilutes the edge.** Cap 33% is the only variant that
   keeps MaxDD under 40%, and it gives up ~10.6 pp of OOS CAGR, 0.07 of Sharpe
   and 0.19 of Calmar to do it. No diversified row beats V10.1's 0.74 Calmar.
2. **The raw-return frontier is real but ruinous.** V10.1 1.25x reaches 31.82%
   CAGR with a 47.77% drawdown and a 93.7% MC chance of touching 50%; 1.5x and
   2.0x are labelled diagnostics with 99.5%/100% ruin probability. Margin
   interest is a real cash cost ($176k at 1.25x, $870k at 2x), and 2x actually
   earns less CAGR than 1.5x after that bill and volatility drag.
3. **The only frontier row that improves risk-adjusted return is the
   risk-parity blend at 1.0x** (Sharpe 1.11, MaxDD 25.84%, Calmar 0.86) — but it
   gives up 7.2 pp of CAGR versus V10.1 1x.
4. **The operator's 30% CAGR / 35% MaxDD target is not reachable** with these
   overlays on this data. The best combined row is 5.01% / 25.17%; the best
   return with MaxDD <= 35% is 22.17% (risk-parity 1x). To get 30%+ the book
   must accept a drawdown in the 47-70% range, where a 50% loss needs +100% to
   recover and the MC probability of that loss is 41-100%.
5. **Recommendation:** keep V10.1 1.0x as the live book. If a concentration cap
   is mandatory, use **Cap 33%** as the least-bad execution fallback. Do not
   promote any leverage rung above 1.25x, and do not run the 2x/overlay stack
   as a return solution — it trades a return the operator wants for a ruin risk
   the account cannot survive.

## 6. Reproduce

Research harness (untracked, not part of the strategy):

```bash
PYTHONPATH=. python tmp/v10d_fetch.py    # real Yahoo bars -> data/yahoo_v10, data/yahoo_v11
PYTHONPATH=. python tmp/v10d_runner.py   # all variants, frontier and overlays -> tmp/v10d_results.json
```

The runner imports `trading.services.strategy_v10` unchanged. It writes no live
state, places no orders and needs no credentials. The full gate used for this
turn:

```bash
python manage.py check                         # 0 issues
python manage.py makemigrations --check --dry-run  # No changes detected
python manage.py test trading portfolio -v 1      # 1182 tests, OK
```
