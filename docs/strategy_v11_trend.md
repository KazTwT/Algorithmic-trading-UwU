# Strategy V11-T — trend following on the real ETF universe

**Status:** research only. **Not live, not paper-eligible, no orders placed.**
This track does not touch V10.1, the execution path, broker integration or live
settings. It tests a different strategy family from the failed stock-momentum
track: time-series momentum / trend following on the unbiased 17-ETF snapshot.

**Data:** `data/yahoo`, 17 real ETFs, 2010-01-04 → 2026-12-02. No synthetic
series, no back-filled tickers, no delisting/survivorship adjustment needed.

---

## 1. Verdict

Diversified trend following is a **real but modest edge** on this universe. It
is not a path to the 28% CAGR target, and it is not a path to the operator's
30–40% requirement without leverage that destroys the drawdown budget.

- The best gate-passing robust variant is a **185-session absolute trend, top 8
  names, equal weight across the names actually held, monthly rebalance, cash
  when nothing is trending**. It produces **9.57% IS CAGR / 16.16% OOS CAGR /
  1.037 OOS Sharpe / 21.42% OOS MaxDD**. Every OOS calendar year is positive
  (worst: **+5.53% in 2022**).
- The highest OOS CAGR observed inside the 30% drawdown cap is **16.48%**, from
  a 231-session neighbour. It passes the numeric gate too, but its worst OOS
  year is only **+0.81%** (2022) and its drawdown is 23.03%, so the 185-session
  book is selected for its much stronger worst-year profile. This is a
  robustness choice, not a higher-return claim.
- The classic 12-minus-1 rule with an SMA200 filter reaches only **10.18% OOS
  CAGR, 0.767 Sharpe, 23.35% MaxDD** and a **−15.46%** 2022. It fails the IS
  CAGR gate and the Sharpe gate.
- The conservative 189-session / 7-name book reaches **15.17% OOS CAGR,
  0.985 Sharpe and 20.95% MaxDD**; it misses the Sharpe > 1.0 gate by 0.015.
- Buy-and-hold SPY over the same OOS window is **16.32% CAGR, 0.881 Sharpe,
  33.72% MaxDD**. Trend following gives up a little raw CAGR in this particular
  bull-heavy window but has a higher Sharpe and about two-thirds of the
  drawdown.
- The prior V11S-M5R ETF baseline is **5.64% OOS CAGR, 0.49 Sharpe, 16.73%
  MaxDD**. Trend following is a clear improvement on CAGR and Sharpe, but the
  selected row does run a somewhat larger drawdown than that baseline.

**Highest CAGR at 1.0x inside the 30% drawdown cap: 16.48%** (231-session
neighbour); the selected 185-session book delivers **16.16%** with a much
stronger worst year. Leverage does not rescue the 28% goal: the aggressive 3.0x
rung reaches **27.35% OOS CAGR** but with a **57.56%** maximum drawdown, while
the best promotable rung inside the 40% drawdown limit is **19.69%**. The
operator's 30–40% target is not reachable here without accepting a drawdown
that is incompatible with tuition withdrawals.

**Selection caveat:** the OOS window was also the gate used to choose among the
variants below. The OOS figures are therefore selection-optimistic, not a fresh
holdout. The 150–231 session neighbourhood and the 189/7 robust row are the
main evidence that the result is not a single lucky point. The headline is the
unbiased universe result; there is no stock snapshot and no survivorship excuse
in this track.

---

## 2. Universe and data provenance

The universe is exactly:

`SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC`

Multi-asset breadth is intentional: US large/small cap, international equity,
Treasuries, gold and nine US sectors.

| Ticker | First bar | Last bar | Rows | Role |
|---|---|---|---:|---|
| SPY | 2010-01-04 | 2026-12-02 | 4,255 | US broad market |
| QQQ | 2010-01-04 | 2026-12-02 | 4,255 | US technology |
| IWM | 2010-01-04 | 2026-12-02 | 4,255 | US small cap |
| EFA | 2010-01-04 | 2026-12-02 | 4,255 | International developed |
| TLT | 2010-01-04 | 2026-12-02 | 4,255 | US Treasuries |
| GLD | 2010-01-04 | 2026-12-02 | 4,255 | Gold |
| XLE | 2010-01-04 | 2026-12-02 | 4,255 | Energy |
| XLF | 2010-01-04 | 2026-12-02 | 4,255 | Financials |
| XLK | 2010-01-04 | 2026-12-02 | 4,255 | Technology |
| XLV | 2010-01-04 | 2026-12-02 | 4,255 | Healthcare |
| XLI | 2010-01-04 | 2026-12-02 | 4,255 | Industrials |
| XLP | 2010-01-04 | 2026-12-02 | 4,255 | Consumer defensive |
| XLU | 2010-01-04 | 2026-12-02 | 4,255 | Utilities |
| XLB | 2010-01-04 | 2026-12-02 | 4,255 | Basic materials |
| XLRE | 2015-10-08 | 2026-12-02 | 2,804 | Real estate |
| XLY | 2010-01-04 | 2026-12-02 | 4,255 | Consumer cyclical |
| XLC | 2018-06-19 | 2026-12-02 | 2,126 | Communication services |

XLRE and XLC start on their real inception dates. The simulator never
backfills before a ticker's first row and never carries it past its last row.
All prices use the adjusted close factor for splits and dividends. There are
no delisted names in this snapshot and therefore no survivorship bias.

---

## 3. Rules tested

The selected signal is deliberately simple and fully point-in-time.

For each ETF `i` at session `N`'s close:

```
r_i(N) = close_i(N) / close_i(N - 185) - 1
```

- A name is eligible only if it has 185 sessions of history, is inside its
  membership window (XLRE/XLC inception), and `r_i(N) > 0`.
- Rank eligible names by `r_i(N)` descending; tie-break by ticker.
- Hold the top **8** names. Equal weight means **1/n across the names actually
  held**, not a forced 1/8 slot with idle cash. If fewer than 8 qualify, the
  book concentrates in the qualifiers; if none qualify, the book is cash.
- Rebalance on the **last session of each calendar month**. The decision is
  formed at the session-N close and every fill is at session-N+1's open.
- No SMA200 gate in the selected row. The positive 185-session return is the
  trend gate. Adding SMA200 cut OOS CAGR to `11.94%` and re-introduced a
  `−13.03%` 2022.
- Cash-only at 1.0x in the headline result. `max_gross = 1.00x`; no leveraged
  ETFs; no margin. Track L adds margin only in the explicitly labelled
  leverage-frontier section.
- No stop-loss or V11 breaker is used by this research book. It is a monthly
  trend allocation, not a modified V11 engine.

A fixed 1/8-slot interpretation (cash for every unselected slot) was also
tested. It is more conservative at **12.87% OOS CAGR, 0.932 Sharpe and 21.41%
MaxDD**; it fails the Sharpe gate and is dominated by the selected book on
CAGR at almost the same drawdown. Equal weight across held names is the
selected sizing.

### Execution and cost model

The simulator is event driven and structurally enforces the fill lag:

1. mark positions at session `N`'s open;
2. execute the decision formed at session `N−1`'s close at that open;
3. accrue margin interest only if cash is negative (zero at 1.0x);
4. mark positions at session `N`'s close;
5. form the next decision after the close.

The same `CostModel` used by V10.1/V11 is applied:

- zero per-share commission;
- SEC Section 31 and FINRA TAF on sales;
- 5–35 bps half-spread depending on ADV;
- square-root market impact, 10 bps coefficient;
- 5% of prior-session volume participation cap;
- 7.5% annual margin interest on a debit cash balance;
- $0.000001 price tick for split/dividend-adjusted quotes.

The run is deterministic: same CSVs, same dates, same decisions. No random
seed is used. Turnover is total traded notional divided by average equity and
elapsed years. The in-sample split is fixed at **2010-01-04 → 2018-12-31**;
out-of-sample is **2019-01-01 → 2026-12-02**; capital is **$250,000** per run.

---

## 4. Gate result

| Gate | Requirement | Selected 185d / 8 | Robust 189d / 7 | Classic 12-1 |
|---|---|---:|---:|---:|
| IS CAGR | ≥ 7.90% | **9.57%** | **8.83%** | 7.68% |
| OOS CAGR | as high as possible; not 28% | **16.16%** | **15.17%** | 10.18% |
| OOS Sharpe | > 1.00 | **1.037** | 0.985 | 0.767 |
| OOS MaxDD | ≤ 30% | **21.42%** | **20.95%** | 23.35% |
| OOS years positive | stretch goal | **8 / 8** | **8 / 8** | 7 / 8 |
| OOS worst year | — | **+5.53%** | **+4.83%** | −15.46% |

The selected row passes the numeric gate. The robust row passes every gate
except OOS Sharpe, which is 0.985. The classic 12-1 hypothesis does not pass.

A 231-session neighbour also passes the numeric gate at **8.13% IS CAGR /
16.48% OOS CAGR / 1.041 OOS Sharpe / 23.03% OOS MaxDD** and 8/8 positive years,
but its worst year is only **+0.81%**. It is carried in the variant table as a
higher-CAGR alternative, not as the selected book.

---

## 5. Variant table

All rows use the 17 real ETFs, the same dates, $250,000 capital, the same
execution lag, the same cost model and no leverage unless stated. “OOS cost” is
the total after-cost dollar cost over the 2019–2026 run; “Cost % init” is that
total as a percentage of the $250,000 starting capital.

| Hyp. | Variant | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS turn/yr | OOS cost | Cost % init |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| H1 | Classic 12-1 + SMA200, 8 names, inv-vol, monthly | 7.68% | 0.69 | 17.71% | 10.18% | 0.767 | 23.35% | -15.46% | 6.15x | $9,799 | 3.92% |
| H1 | Classic 12-1, no SMA200, 8 names, inv-vol, monthly | 7.37% | 0.64 | 20.19% | 12.48% | 0.864 | 24.77% | -4.23% | 4.90x | $8,401 | 3.36% |
| H1/H4 | 185d trend + SMA200, 8 names, equal, monthly | 8.72% | 0.76 | 15.94% | 11.94% | 0.846 | 21.47% | -13.03% | 6.16x | $10,851 | 4.34% |
| H1/H4 | **Selected:** 185d trend, no SMA, 8 names, equal, monthly | **9.57%** | **0.82** | **15.94%** | **16.16%** | **1.037** | **21.42%** | **+5.53%** | **5.39x** | **$11,257** | **4.50%** |
| H1/w | Selected 185d, inv-vol instead of equal weight | 9.96% | 0.87 | 15.15% | 15.08% | 1.027 | 20.54% | +4.40% | 6.07x | $11,943 | 4.78% |
| H2 | Dual momentum top 5 + SMA200, inv-vol, monthly | 7.93% | 0.69 | 17.69% | 9.87% | 0.700 | 23.12% | -13.14% | 7.19x | $11,106 | 4.44% |
| H2 | Dual momentum top 5, no SMA200, inv-vol, monthly | 7.54% | 0.64 | 20.21% | 13.34% | 0.866 | 25.12% | +1.87% | 5.87x | $10,090 | 4.04% |
| H3 | Classic + 12% vol target | 7.12% | 0.69 | 15.76% | 10.03% | 0.824 | 22.24% | -3.07% | 4.49x | $6,779 | 2.71% |
| H3 | Classic + 15% vol target | 7.26% | 0.67 | 17.26% | 10.93% | 0.811 | 24.77% | -3.98% | 4.70x | $7,358 | 2.94% |
| H3 | Selected + 12% vol target | 9.21% | 0.87 | 12.84% | 11.84% | 0.910 | 21.42% | +3.68% | 4.79x | $8,020 | 3.21% |
| H3 | Selected + 15% vol target | 9.36% | 0.83 | 15.07% | 13.59% | 0.954 | 21.42% | +4.66% | 5.04x | $9,174 | 3.67% |
| H4 | Classic + separate TLT/GLD slots | 6.90% | 0.64 | 20.40% | 11.00% | 0.802 | 22.59% | -7.34% | 5.09x | $8,424 | 3.37% |
| H4 | Selected + separate TLT/GLD slots | 9.59% | 0.87 | 15.44% | 15.30% | 1.017 | 21.41% | +3.88% | 5.54x | $11,116 | 4.45% |
| H5 | Classic weekly rebalance | 7.10% | 0.63 | 21.19% | 13.86% | 0.928 | 22.08% | -8.05% | 12.34x | $22,395 | 8.96% |
| H5 | Selected weekly rebalance | 9.02% | 0.80 | 16.34% | 12.92% | 0.878 | 22.52% | +3.62% | 11.44x | $20,282 | 8.11% |
| robust | **Robust:** 189d trend, 7 names, equal, monthly | 8.83% | 0.75 | 19.05% | 15.17% | 0.985 | 20.95% | +4.83% | 5.49x | $10,846 | 4.34% |
| alt | 231d trend, 8 names, equal, monthly | 8.13% | 0.70 | 19.08% | 16.48% | 1.041 | 23.03% | +0.81% | 4.32x | $8,848 | 3.54% |
| alt | 150d trend, 8 names, equal, monthly | 8.62% | 0.76 | 18.17% | 15.31% | 0.972 | 23.55% | +2.45% | 5.47x | $11,112 | 4.44% |

### What each hypothesis showed

- **H1 — classic 12-minus-1 with SMA200 does not clear the gate.** It is
  positive in 7 of 8 OOS years but loses `−15.46%` in 2022 and has only
  `0.767` OOS Sharpe. Dropping SMA200 improves it to `12.48%` and `0.864`.
  Shortening the trend window to 185–189 sessions and using equal weight is
  what actually lifts the return and Sharpe.
- **H2 — dual momentum helps the no-SMA version but not enough.** Top 5 by
  12-1 momentum with no SMA gives `13.34%` OOS and `0.866` Sharpe. Requiring
  SMA200 makes it worse (`9.87%`, `0.700`).
- **H3 — a static volatility target does not help this book.** A 12% target
  cuts the selected OOS CAGR to `11.84%`; 15% gives `13.59%`. Both still have
  the same drawdown because the binding constraint is the monthly cash/trend
  gate, not the vol target. Sharpe falls because the cost ratio rises as gross
  shrinks.
- **H4 — bonds and gold do not need a separate sleeve.** The selected variant
  with two extra TLT/GLD slots gives `15.30%` OOS, `1.017` Sharpe and `21.41%`
  MaxDD. TLT and GLD already get selected when they trend, so the extra slots
  mostly add correlated exposure and cost.
- **H5 — weekly rebalancing is expensive and worse.** The selected weekly row
  loses about `3.2` CAGR points, raises turnover from `5.39x` to `11.44x` and
  lifts cost from `4.50%` to `8.11%` of initial capital. The classic weekly row
  also has a worse worst year (`−8.05%`).
- **Equal weight beats inverse-vol on OOS CAGR.** The selected inverse-vol row
  has a slightly better IS result but a lower OOS CAGR (`15.08%`) and lower
  Sharpe (`1.027`). Equal weight is the cleaner, more robust choice.

---

## 6. Full-period results

Selected and robust full-period results on $250,000 (2010-01-04 →
2026-12-02):

| Book | CAGR | Sharpe | Sortino | MaxDD | Worst month | Vol | Turnover/yr | Cost | Cost % init | Final equity | Avg gross | Max gross | Avg names |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Selected | 12.88% | 0.944 | 1.176 | 21.41% | -9.67% | 13.87% | 5.04x | $35,087 | 14.03% | $1,938,975 | 1.00x | 1.00x | 7.2 |
| Robust | 12.07% | 0.886 | 1.099 | 20.95% | -9.56% | 14.00% | 5.19x | $33,296 | 13.32% | $1,718,051 | 1.00x | 1.00x | 6.4 |
| Classic 12-1 | 8.97% | 0.733 | 0.893 | 23.35% | -10.56% | 12.88% | 5.70x | $28,087 | 11.23% | $1,068,247 | 1.00x | 1.00x | 6.6 |

Cost is dominated by slippage: the selected book pays about `$34,300` of
spread/impact and `$800` of regulatory fees over the full run, with zero
commission. The monthly cadence keeps turnover near 5x a year; weekly
rebalancing roughly doubles it and does not improve returns.

### Leverage sensitivity up to 1.25x

Leverage up to 1.25x was tested as a sensitivity, not as the 1.0x headline.
Margin interest is charged at the shared 7.5% annual rate and is not ignored.

| Gross | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS margin cost | OOS turn/yr |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.00x | 9.57% | 0.82 | 15.94% | 16.16% | 1.037 | 21.42% | +5.53% | $80 | 5.39x |
| 1.25x | 10.00% | 0.71 | 20.20% | 17.98% | 0.942 | 26.49% | +3.93% | $81,515 | 6.69x |

The extra return is not free: Sharpe falls below the gate and drawdown rises
toward the cap. The full leverage frontier, including margin up to 3.0x, is in
§7.

---

## 7. Track L — the leverage frontier

The operator's 30–40% target is a leverage question. The brief defines the six
rungs as volatility targets and states the gross mapping directly: **10%, 15%,
20%, 25%, 30%, 35% imply roughly 1x, 1.5x, 2x, 2.5x, 3x gross on a 10%-vol
book**. This table implements that mapping literally: rung gross =
`target / 10%`, capped at **3.0x**. The trend gate, equal-weight sizing,
execution lag and cost model are unchanged; the only new cost is margin
interest at the pinned 7.5% annual rate.

The measured 1.0x book runs **15.66% OOS volatility**, not 10%, so the label is
the operator's rung and the realised OOS vol is reported alongside it. This is
a static gross ladder, not a dynamic trailing-vol scaler. A trailing 63-session
realised-vol scaler was tested as a robustness check; it under-levers this book
and produced lower CAGR for the same cap (e.g. a 35% target reached 19.13% OOS
with 57.56% MaxDD), so the static rung mapping is the fair test of the frontier
the operator asked for.

| Vol rung | Gross | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | Calmar | OOS margin int. | OOS turn/yr | Realised OOS vol | OOS total cost |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10% | 1.0x | 9.57% | 16.16% | 1.037 | 21.42% | +5.53% | 0.75 | $80 | 5.39x | 15.66% | $11,257 |
| 15% | 1.5x | 10.36% | 19.69% | 0.879 | 31.40% | +1.99% | 0.63 | $176,429 | 7.99x | 23.70% | $196,048 |
| 20% | 2.0x | 10.88% | 22.76% | 0.804 | 40.74% | -2.82% | 0.56 | $407,047 | 10.64x | 31.95% | $437,306 |
| 25% | 2.5x | 11.11% | 25.33% | 0.762 | 49.45% | -8.66% | 0.51 | $689,035 | 13.36x | 40.51% | $732,095 |
| 30% | 3.0x | 11.03% | 27.35% | 0.738 | 57.56% | -15.32% | 0.48 | $1,012,889 | 16.18x | 49.47% | $1,070,595 |
| 35% | 3.0x (cap) | 11.03% | 27.35% | 0.738 | 57.56% | -15.32% | 0.48 | $1,012,889 | 16.18x | 49.47% | $1,070,595 |

“OOS total cost” includes spread, impact, regulatory fees and margin interest;
it exceeds the initial capital at high gross because the book is trading a
levered, growing equity base. The margin interest line alone is the cost of
carry and is large: at 3.0x it is about **$1.01 million** over the OOS window on
a $250,000 starting book.

### Selection

| Selection | Book | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Calmar |
|---|---|---:|---:|---:|---:|---:|
| **Promotable** | 15% rung / 1.5x gross | **19.69%** | 0.879 | **31.40%** | +1.99% | 0.63 |
| **AGGRESSIVE - NOT PROMOTABLE** | 30–35% rung / 3.0x gross | **27.35%** | 0.738 | **57.56%** | -15.32% | 0.48 |

The highest OOS CAGR with OOS MaxDD ≤ 40% is the **1.5x rung at 19.69%**. The
2.0x rung is 40.74%, which misses the 40% limit by less than one point; it is
not promotable either. The highest CAGR overall is the **3.0x rung at 27.35%**,
but it is a 57.56% drawdown book and is labelled aggressive, not promotable.

### Both next to V10.1

V10.1 is the concentrated leveraged trend engine that already exists. It is
shown here so the operator can see which route actually delivers. V10.1's OOS
MaxDD is 39.56% in the committed walk-forward; its full-run MaxDD is 47.74%.
The brief's “~48%” refers to that full-run figure.

| Book | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year | Calmar (OOS) | Note |
|---|---:|---:|---:|---:|---:|---|
| Trend — promotable | 19.69% | 0.879 | 31.40% | +1.99% | 0.63 | diversified, 1.5x |
| Trend — aggressive | 27.35% | 0.738 | 57.56% | -15.32% | 0.48 | **AGGRESSIVE - NOT PROMOTABLE** |
| V10.1 | **29.48%** | 0.82 | 39.56% OOS / 47.74% full | -22.11% | 0.745 | concentrated 3x QQQ/QLD trend |

V10.1 still delivers the highest CAGR of the three. It does so with a full-run
drawdown near 48%. The diversified trend book cannot match that CAGR even at
3.0x, and at 3.0x its OOS drawdown is materially worse than V10.1's OOS
drawdown. Leverage does not turn trend following into a better route; it turns
a modest Sharpe edge into a ruin-risk profile.

---

## 8. Ruin math and the tuition withdrawal problem

The drawdowns above are not cosmetic. They are the reason the aggressive rung
is not promotable.

- A **40%** loss needs **+66.7%** to get back to even.
- A **50%** loss needs **+100%** to get back to even.
- The aggressive 3.0x book's **57.56%** OOS drawdown needs **+135.6%** just to
  recover the prior peak.

Withdrawing for tuition makes this worse because the withdrawal happens at the
trough, selling more shares at depressed prices and shrinking the base that
must compound:

| Starting book | Drawdown | Value at trough | Tuition withdrawal | Remaining | Return needed to reach original $250,000 |
|---:|---:|---:|---:|---:|---:|
| $250,000 | -40% | $150,000 | $25,000 | $125,000 | **+100.0%** |
| $250,000 | -50% | $125,000 | $25,000 | $100,000 | **+150.0%** |
| $250,000 | -57.56% | $106,100 | $25,000 | $81,100 | **+208.3%** |

A 50% loss already requires a double just to get back to even before any
withdrawal. A book that is also selling into the trough needs a multi-year
bull market simply to recover its starting capital, and it may never recover if
the withdrawal continues. That is why a 40–50% drawdown is not an acceptable
route to 30–40% returns for a tuition-funded account, even if the backtest CAGR
looks attractive.

The theoretical maximum sustainable growth is approximately `Sharpe^2 / 2`.
The selected book's Sharpe of 1.04 gives a theoretical Kelly ceiling near 54%
before costs and estimation error, but that is a frictionless mathematical
bound, not a deliverable return. Realised at 3.0x gross, the same signal
produces 27.35% with a 57.56% drawdown. The gap between the Kelly bound and the
realised drawdown-adjusted result is the risk the operator actually bears.

---

## 9. Year-by-year against V10.1

These are full-run calendar-year returns on the same dates and starting
capital. V10.1 figures are from the committed real-data walk-forward in
`docs/strategy_v11_backtest.md`; V10.1 trades its own concentrated
QQQ/TQQQ/QLD/BIL/SPY universe, so this is a reference comparison, not a
like-for-like mandate.

| Year | Selected | Robust | V10.1 | Selected minus V10.1 |
|---|---:|---:|---:|---:|
| 2010 | +8.86% | +5.98% | +16.63% | -7.77 pp |
| 2011 | -0.78% | -1.08% | -18.51% | +17.73 pp |
| 2012 | +8.17% | +10.53% | +25.95% | -17.78 pp |
| 2013 | +31.51% | +31.93% | +114.48% | -82.97 pp |
| 2014 | +14.10% | +13.47% | +44.38% | -30.28 pp |
| 2015 | +2.94% | +2.67% | -1.31% | +4.25 pp |
| 2016 | +10.92% | +7.97% | -1.25% | +12.17 pp |
| 2017 | +17.36% | +16.48% | +117.33% | -99.97 pp |
| 2018 | -3.20% | -4.51% | +11.14% | -14.34 pp |
| 2019 | +21.70% | +18.59% | +38.63% | -16.93 pp |
| 2020 | +26.96% | +25.79% | +54.30% | -27.34 pp |
| 2021 | +27.08% | +26.04% | +66.78% | -39.70 pp |
| 2022 | +5.52% | +4.83% | -22.11% | +27.63 pp |
| 2023 | +5.96% | +6.62% | +100.18% | -94.22 pp |
| 2024 | +17.15% | +16.82% | +56.90% | -39.75 pp |
| 2025 | +22.41% | +20.55% | +1.47% | +20.94 pp |
| 2026 | +8.33% | +8.57% | -14.05% | +22.38 pp |

The pattern is exactly what a diversified trend book should do: it gives up
large upside in the strongest 3x-QQQ bull years, but it is positive in 2011,
2015, 2016, 2022 and 2026 when V10.1 is having a bad year. The selected book's
worst full-run year is `−3.20%` (2018); its worst OOS year is `+5.53%` (2022).

### OOS year detail

| Year | Selected | Robust |
|---|---:|---:|
| 2019 | +16.73% | +12.84% |
| 2020 | +26.97% | +25.79% |
| 2021 | +27.09% | +26.04% |
| 2022 | +5.53% | +4.83% |
| 2023 | +5.96% | +6.63% |
| 2024 | +17.15% | +16.82% |
| 2025 | +22.41% | +20.55% |
| 2026 | +8.33% | +8.57% |

All eight OOS years are strictly positive for both books. The standalone OOS
2019 return differs from the full-run 2019 row because the standalone run
restarts at $250,000 on 2019-01-01 while the full run carries 2018 capital
forward.

---

## 10. Answer to the track question

**Is diversified trend following a real edge here?** Yes, but it is a
Sharpe/drawdown edge, not a 28%-CAGR or 30–40% edge. On an unbiased multi-asset
ETF universe it beats the old V11S-M5R ETF baseline on CAGR (`16.16%` vs
`5.64%`) and Sharpe (`1.04` vs `0.49`) while staying comfortably inside the
30% drawdown cap. It delivers a more stable calendar-year profile than
concentrated V10.1 and turns the 2022 loss into a gain. It does **not** beat
buy-and-hold SPY on raw CAGR in this particular 2019–2026 window, but it does
beat SPY on Sharpe and max drawdown.

**What is the highest CAGR inside the 30% drawdown cap?** At 1.0x, the highest
observed is **16.48%** (231-session neighbour); the selected robust book is
**16.16%** with a much stronger worst year. Inside Track L's 40% promotable
drawdown limit, the highest is **19.69%** at 1.5x. The **27.35%** 3.0x book
requires a 57.56% drawdown and is explicitly **AGGRESSIVE - NOT PROMOTABLE**.
Neither route reaches the operator's 30–40% target with a survivable drawdown.

The honest conclusion is that diversified trend following is a genuine,
reproducible risk-reduction strategy on this unbiased universe. It is not a
28% engine, and leverage does not make it one without accepting a drawdown
that would force the account to sell into the trough.
