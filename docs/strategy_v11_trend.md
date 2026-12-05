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
is not a path to the 28% CAGR target.

- The best gate-passing variant is a **185-session absolute trend, top 8 names,
  equal weight, monthly rebalance, cash when no name is trending**. It produces
  **9.12% IS CAGR / 15.72% OOS CAGR / 1.008 OOS Sharpe / 22.31% OOS MaxDD**.
  Every OOS calendar year is positive (worst: +4.59% in 2022).
- A near-neighbour, more conservative variant (189-session, top 7, equal
  weight) produces **7.98% IS / 15.20% OOS / 1.025 Sharpe / 19.51% MaxDD**.
  This is the better risk-adjusted version; the selected 185d row is the higher
  CAGR version.
- The classic 12-minus-1 rule with an SMA200 filter reaches only **9.91% OOS
  CAGR, 0.74 Sharpe, 24.62% MaxDD** and a **−16.37%** 2022. It fails the IS
  CAGR gate and the Sharpe gate.
- Buy-and-hold SPY over the same OOS window is **16.36% CAGR, 0.88 Sharpe,
  33.72% MaxDD**. Trend following gives up a little raw CAGR in this particular
  bull-heavy window but has a higher Sharpe and about two-thirds of the
  drawdown.
- The prior V11S-M5R ETF baseline is **5.64% OOS CAGR, 0.49 Sharpe, 16.73%
  MaxDD**. Trend following is a clear improvement on CAGR and Sharpe, but the
  selected row does run a somewhat larger drawdown than that baseline.

**Highest CAGR inside the 30% drawdown cap: 15.72%.** Leverage does not rescue
it: at 1.0x the book already runs ~15.7% OOS volatility; adding margin raises
gross but the 7.5% margin rate and higher drawdown cost more Sharpe than the
extra exposure adds. The best leveraged OOS CAGR seen was 19.15%, but that
variant fails the IS CAGR gate and only just reaches Sharpe 1.0. **28% is not
reachable here without changing the family, the universe or the leverage
rules.**

**Selection caveat:** the OOS window was also the gate used to choose among
the variants below. The OOS figures are therefore selection-optimistic, not a
fresh holdout. The 189d robust row and the smooth parameter neighbourhood
around 185–189 sessions are the main evidence that the result is not a single
lucky point. The headline is the unbiased universe result; there is no stock
snapshot and no survivorship excuse in this track.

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
- Hold the top **8** names. If fewer than 8 qualify, hold only the qualifiers;
  otherwise hold cash.
- Weight them **equally**. The inverse-volatility version was tested and was
  slightly worse (`14.49%` OOS versus `15.72%`), so equal weight is selected.
- Rebalance on the **last session of each calendar month**. The decision is
  formed at the session-N close and every fill is at session-N+1's open.
- No SMA200 gate in the selected row. The positive 185-session return is the
  trend gate. Adding SMA200 cut OOS CAGR to `11.99%` and re-introduced a
  `−13.35%` 2022.
- Cash-only. `max_gross = 1.00x`; no leveraged ETFs; no margin in the headline
  result. The 1.25x leverage sensitivity is reported separately in §6.
- No stop-loss or V11 breaker is used by this research book. It is a monthly
  trend allocation, not a modified V11 engine.

### Execution and cost model

The simulator is event driven and structurally enforces the fill lag:

1. mark positions at session `N`'s open;
2. execute the decision formed at session `N−1`'s close at that open;
3. accrue margin interest only if cash is negative (zero in the headline row);
4. mark positions at session `N`'s close;
5. form the next decision after the close.

The same `CostModel` used by V10.1/V11 is applied:

- zero per-share commission;
- SEC Section 31 and FINRA TAF on sales;
- 5–35 bps half-spread depending on ADV;
- square-root market impact, 10 bps coefficient;
- 5% of prior-session volume participation cap;
- 7.5% annual margin interest if a leverage sensitivity run borrows cash;
- $0.000001 price tick for split/dividend-adjusted quotes.

The run is deterministic: same CSVs, same dates, same decisions. No random
seed is used.

The in-sample split is fixed at **2010-01-04 → 2018-12-31**; out-of-sample is
**2019-01-01 → 2026-12-02**; capital is **$250,000** per run.

---

## 4. Gate result

| Gate | Requirement | Selected 185d / 8 | Robust 189d / 7 | Classic 12-1 |
|---|---|---:|---:|---:|
| IS CAGR | ≥ 7.90% | **9.12%** | **7.98%** | 7.28% |
| OOS CAGR | as high as possible; not 28% | **15.72%** | **15.20%** | 9.91% |
| OOS Sharpe | > 1.00 | **1.008** | **1.025** | 0.744 |
| OOS MaxDD | ≤ 30% | **22.31%** | **19.51%** | 24.62% |
| OOS years positive | stretch goal | **8 / 8** | **8 / 8** | 7 / 8 |
| OOS worst year | — | **+4.59%** | **+4.57%** | −16.37% |

The selected and robust rows pass the numeric gate. The classic 12-1 hypothesis
does not.

---

## 5. Variant table

All rows use the 17 real ETFs, the same dates, $250,000 capital, the same
execution lag, the same cost model and no leverage. “OOS cost” is the total
after-cost dollar cost over the 2019–2026 run; “Cost % init” is that total as a
percentage of the $250,000 starting capital.

| Hyp. | Variant | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS turn/yr | OOS cost | Cost % init |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| H1 | Classic 12-1 + SMA200, 8 names, inv-vol, monthly | 7.28% | 0.64 | 18.82% | 9.91% | 0.744 | 24.62% | -16.37% | 5.85x | $9,172 | 3.67% |
| H1 | Classic 12-1, no SMA200, 8 names, inv-vol, monthly | 7.35% | 0.63 | 19.12% | 11.38% | 0.780 | 25.33% | -6.15% | 4.57x | $7,434 | 2.97% |
| H1/H4 | 185d trend + SMA200, 8 names, equal, monthly | 8.37% | 0.72 | 17.02% | 11.99% | 0.844 | 21.21% | -13.35% | 6.16x | $10,656 | 4.26% |
| H1/H4 | **Selected:** 185d trend, no SMA, 8 names, equal, monthly | 9.12% | 0.78 | 16.94% | 15.72% | 1.008 | 22.31% | 4.59% | 5.35x | $10,772 | 4.31% |
| H1/w | Selected 185d, inv-vol instead of equal weight | 9.25% | 0.80 | 16.00% | 14.49% | 0.986 | 21.63% | 3.14% | 6.05x | $11,468 | 4.59% |
| H2 | Dual momentum top 5 + SMA200, inv-vol, monthly | 7.40% | 0.65 | 18.53% | 10.01% | 0.718 | 22.61% | -12.77% | 6.85x | $10,495 | 4.20% |
| H2 | Dual momentum top 5, no SMA200, inv-vol, monthly | 7.24% | 0.62 | 21.25% | 13.39% | 0.880 | 24.63% | 1.76% | 5.39x | $9,217 | 3.69% |
| H3 | Classic + 12% vol target | 6.97% | 0.63 | 18.81% | 9.22% | 0.768 | 20.70% | -12.23% | 5.08x | $7,565 | 3.03% |
| H3 | Classic + 15% vol target | 7.19% | 0.64 | 18.82% | 9.43% | 0.755 | 21.52% | -14.11% | 5.33x | $8,045 | 3.22% |
| H3 | Selected + 12% vol target | 8.62% | 0.75 | 16.94% | 10.98% | 0.816 | 22.31% | -5.22% | 4.93x | $7,848 | 3.14% |
| H3 | Selected + 15% vol target | 9.01% | 0.77 | 16.94% | 12.22% | 0.862 | 22.31% | -5.22% | 5.04x | $8,535 | 3.41% |
| H4 | Classic + separate TLT/GLD slots | 6.85% | 0.64 | 18.77% | 9.87% | 0.754 | 24.20% | -16.28% | 5.88x | $9,350 | 3.74% |
| H4 | Selected + separate TLT/GLD slots | 8.96% | 0.82 | 15.19% | 14.88% | 0.995 | 21.52% | 3.58% | 5.42x | $10,525 | 4.21% |
| H5 | Classic weekly rebalance | 6.50% | 0.61 | 19.99% | 9.80% | 0.707 | 31.55% | -20.65% | 14.99x | $23,772 | 9.51% |
| H5 | Selected weekly rebalance | 8.10% | 0.73 | 17.44% | 13.10% | 0.885 | 22.95% | 3.05% | 11.04x | $19,665 | 7.87% |
| robust | **Robust:** 189d trend, 7 names, equal, monthly | 7.98% | 0.74 | 17.74% | 15.20% | 1.025 | 19.51% | 4.57% | 5.20x | $10,188 | 4.08% |

### What each hypothesis showed

- **H1 — classic 12-minus-1 with SMA200 does not clear the gate.** It is
  positive in 7 of 8 OOS years but loses `−16.37%` in 2022 and has only
  `0.744` OOS Sharpe. Dropping SMA200 improves it to `11.38%` and `0.780`.
  Shortening the trend window to 185–189 sessions and using equal weight is
  what actually lifts the return and Sharpe.
- **H2 — dual momentum helps the no-SMA version but not enough.** Top 5 by
  12-1 momentum with no SMA gives `13.39%` OOS and `0.880` Sharpe. Requiring
  SMA200 makes it worse (`10.01%`, `0.718`).
- **H3 — volatility targeting does not help this book.** A 12% target cuts the
  selected OOS CAGR to `10.98%`; 15% gives `12.22%`. Both still have the same
  drawdown because the binding constraint is the monthly cash/trend gate, not
  the vol target. Sharpe falls because the cost ratio rises as gross shrinks.
- **H4 — bonds and gold do not need a separate sleeve.** The selected variant
  with two extra TLT/GLD slots gives `14.88%` OOS, `0.995` Sharpe and `21.52%`
  MaxDD. It has the best IS Sharpe (`0.82`) and the smallest IS drawdown
  (`15.19%`), but it misses the OOS Sharpe gate by a hair. TLT and GLD already
  get selected when they trend, so the extra slots mostly add correlated
  exposure and cost.
- **H5 — weekly rebalancing is expensive and worse.** The selected weekly row
  loses about `2.6` CAGR points, raises turnover from `5.35x` to `11.04x` and
  lifts cost from `4.31%` to `7.87%` of initial capital. The classic weekly row
  also breaches the drawdown cap (`31.55%`).
- **Equal weight beats inverse-vol.** The selected inverse-vol row has a
  slightly better IS result but a lower OOS CAGR (`14.49%`) and Sharpe
  (`0.986`). Equal weight is the cleaner, more robust choice.

---

## 6. Full-period and leverage checks

Selected and robust full-period results on $250,000:

| Book | CAGR | Sharpe | Sortino | MaxDD | Worst month | Turnover/yr | Cost | Cost % init | Final equity | Avg gross | Max gross | Avg names | Exposure |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Selected | 12.43% | 0.91 | 0.83 | 22.31% | -9.63% | 5.06x | $32,891 | 13.16% | $1,805,874 | 0.95x | 1.00x | 7.2 | 95.1% |
| Robust | 11.57% | 0.90 | 0.82 | 19.53% | -8.99% | 4.96x | $29,529 | 11.81% | $1,587,463 | 0.93x | 1.00x | 6.7 | 95.1% |
| Classic 12-1 | 8.62% | 0.69 | 0.61 | 24.65% | -10.52% | 5.44x | $25,569 | 10.23% | $1,009,323 | 0.92x | 1.00x | 6.6 | 92.6% |

Cost is dominated by slippage: the selected book pays `$31,938` of slippage
and `$954` of regulatory fees over the full run, with zero commission and zero
margin interest. The monthly cadence keeps turnover near 5x a year; weekly
rebalancing roughly doubles it and does not improve returns.

### Leverage sensitivity (selected 185d / 8)

Leverage up to 1.25x was tested only as a sensitivity, not as the headline.
Margin interest is charged at the shared 7.5% annual rate and is not ignored.

| Gross target | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS margin cost |
|---:|---:|---:|---:|---:|---:|
| 1.00x | 9.12% | 15.72% | 1.008 | 22.31% | $0 |
| 1.10x | 9.26% | 16.38% | 0.96 | 24.39% | $28,357 |
| 1.15x | 9.29% | 16.72% | 0.95 | 25.42% | $43,769 |
| 1.20x | 9.37% | 17.00% | 0.92 | 26.42% | $60,223 |
| 1.25x | 9.41% | 17.33% | 0.91 | 27.44% | $76,264 |

The extra return is not free: Sharpe falls below the gate and drawdown rises
toward the cap. A separate 231-session / 8-name book at 1.25x reached `19.15%`
OOS CAGR with `1.00` Sharpe and `25.31%` MaxDD, but its IS CAGR was only
`7.33%`, so it fails the IS gate. **No leverage setting produced a gate-passing
CAGR anywhere near 28%.**

---

## 7. Year-by-year against V10.1

These are full-run calendar-year returns on the same dates and starting
capital. V10.1 figures are from the committed real-data walk-forward in
`docs/strategy_v11_backtest.md`; V10.1 trades its own concentrated
QQQ/TQQQ/QLD/BIL/SPY universe, so this is a reference comparison, not a
like-for-like mandate.

| Year | Selected | Robust | V10.1 | Selected minus V10.1 |
|---|---:|---:|---:|---:|
| 2010 | +5.84% | +4.77% | +16.63% | -10.79 pp |
| 2011 | -1.99% | +0.79% | -18.51% | +16.52 pp |
| 2012 | +8.55% | +9.00% | +25.95% | -17.40 pp |
| 2013 | +31.73% | +30.94% | +114.48% | -82.75 pp |
| 2014 | +12.88% | +11.61% | +44.38% | -31.50 pp |
| 2015 | +3.39% | +3.04% | -1.31% | +4.70 pp |
| 2016 | +10.48% | +4.86% | -1.25% | +11.73 pp |
| 2017 | +16.01% | +15.25% | +117.33% | -101.32 pp |
| 2018 | -1.33% | -4.88% | +11.14% | -12.47 pp |
| 2019 | +21.59% | +18.20% | +38.63% | -17.04 pp |
| 2020 | +24.26% | +27.54% | +54.30% | -30.04 pp |
| 2021 | +25.99% | +19.75% | +66.78% | -40.79 pp |
| 2022 | +4.56% | +4.56% | -22.11% | +26.67 pp |
| 2023 | +5.51% | +8.31% | +100.18% | -94.67 pp |
| 2024 | +19.04% | +21.70% | +56.90% | -37.86 pp |
| 2025 | +23.51% | +21.28% | +1.47% | +22.04 pp |
| 2026 | +6.86% | +5.61% | -14.05% | +20.91 pp |

The pattern is exactly what a diversified trend book should do: it gives up
large upside in the strongest 3x-QQQ bull years, but it is positive in 2011,
2015, 2016, 2022 and 2026 when V10.1 is having a bad year. The selected book's
worst full-run year is `−1.99%` (2011); its worst OOS year is `+4.59%` (2022).

### OOS year detail

| Year | Selected | Robust |
|---|---:|---:|
| 2019 | +16.72% | +13.40% |
| 2020 | +24.26% | +27.55% |
| 2021 | +25.98% | +19.75% |
| 2022 | +4.59% | +4.57% |
| 2023 | +5.51% | +8.31% |
| 2024 | +19.02% | +21.69% |
| 2025 | +23.49% | +21.28% |
| 2026 | +6.86% | +5.61% |

All eight OOS years are strictly positive for both books. The standalone OOS
2019 return differs slightly from the full-run 2019 row because the standalone
run restarts at $250,000 on 2019-01-01 while the full run carries 2018 capital
forward.

---

## 8. Answer to the track question

**Is diversified trend following a real edge here?** Yes, but it is a
Sharpe/drawdown edge, not a 28%-CAGR edge. On an unbiased multi-asset ETF
universe it beats the old V11S-M5R ETF baseline on CAGR (`15.72%` vs `5.64%`)
and Sharpe (`1.01` vs `0.49`) while staying inside the 30% drawdown cap. It
delivers a more stable calendar-year profile than concentrated V10.1 and turns
the 2022 loss into a small gain. It does **not** beat buy-and-hold SPY on raw
CAGR in this particular 2019–2026 window, but it does beat SPY on Sharpe and
max drawdown.

**What is the highest CAGR inside the 30% drawdown cap?** `15.72%` OOS CAGR
with the selected 185-session / 8-name / equal-weight / monthly book. The
conservative 189-session / 7-name version gives `15.20%` with a higher Sharpe
(`1.025`) and lower drawdown (`19.51%`) and is the better risk-adjusted
choice. Neither reaches 28%, and leverage within the 1.25x limit does not
produce a gate-passing 28% path.
