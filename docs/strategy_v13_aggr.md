# Strategy V13 — aggressive leveraged momentum (maximum return)

**Status:** `AGGRESSIVE - DIAGNOSTIC ONLY`. This is a research-only, no-order
backtest. It is **not promotable**, **not safe**, and must never be described as
safe or production-ready. It does not touch V10.1, execution code, settings,
credentials, or orders.

> **Highest CAGR in this diagnostic.** The highest CAGR is the **TQQQ
> buy-and-hold control: 35.73 % CAGR with an 81.66 % maximum drawdown** (2022:
> −79.09 %; worst calendar month 2020-03: −38.13 %). Among the rotation
> variants, the highest CAGR is the **trend-gated top-3 with a 30 % volatility
> target: 16.71 % CAGR with a 54.41 % maximum drawdown**. The concentrated
> top-2 momentum variant did **not** produce the highest return: 7.70 % CAGR
> with 88.51 % maximum drawdown.

> **3x ETF risk, stated plainly.** A 3x ETF can lose **80–95 %** in a bad cycle.
> These funds can be **closed or reverse-split**, and a reverse split can reset
> the quoted price and share count even when the economic exposure is unchanged.
> Leverage is supplied by the fund, so there is no margin loan in this book, but
> daily rebalancing, volatility decay, path dependence, and fund closures are
> still fully borne by the holder. A 3x fund is not a buy-and-hold substitute
> for the underlying index.

## 1. What was run

| Item | Value |
|---|---|
| Universe | `data/yahoo_aggr`, 18 leveraged ETFs: 14 equity/sector 3x funds, plus UCO (3x crude), UGL (2x gold), TMF (3x Treasuries), TYD (3x Treasuries) |
| Data | Real Yahoo daily OHLCV, total-return adjusted; no synthetic data |
| Warm-up | 2010 bars build the 200-session history |
| First signal | 2010-12-31 close |
| Evaluation | 2011-01-03 → 2026-12-04, 4,005 sessions, 15.9 years |
| Capital | $250,000 per strategy |
| Signals | Session-N close; execution at session-N+1 open |
| Ranking | 126-session total return, descending |
| Trend gate | Close above the name's own 200-session simple moving average |
| Rebalance | Monthly, equal weight among selected names |
| Vol targeting | Trailing 20-session covariance of the selected basket; gross = min(1.0, target vol / realised vol) |
| Costs | Shared `CostModel`: $0 commission, SEC/TAF, 5–35 bps half-spread, 10 bps × √participation impact, micro-cent fill tick |
| Margin | None; cash-only book, $0 margin |
| Execution cap | 5 % of trailing 20-session average dollar volume per order, carried to later sessions until the fixed target share count is reached |
| Label | Every row is `AGGRESSIVE - DIAGNOSTIC ONLY` |

The first signal is formed on 2010-12-31 and filled on 2011-01-03. A name is
eligible only after it has 200 sessions of its own history, so funds launched
after 2010 enter the ranking on their real inception plus warm-up. The common
calendar is the union of all 18 series.

Metric definitions: Sharpe is the annualised mean of daily net returns divided
by their daily standard deviation, with rf = 0; Calmar is CAGR divided by max
drawdown; turnover is total traded notional divided by average equity divided
by years; cost is the shared `CostModel` total (spread, impact, SEC/TAF).

## 2. Data provenance and survivorship bias

The snapshot contains exactly these 18 series:

| Ticker | Rows | First bar | Last bar |
|---|---:|---|---|
| CURE | 3,892 | 2011-06-15 | 2026-12-04 |
| DFEN | 2,411 | 2017-05-03 | 2026-12-04 |
| DUSL | 2,412 | 2017-05-03 | 2026-12-04 |
| EDC | 4,257 | 2010-01-04 | 2026-12-04 |
| FAS | 4,257 | 2010-01-04 | 2026-12-04 |
| LABU | 2,899 | 2015-05-28 | 2026-12-04 |
| NAIL | 2,841 | 2015-08-19 | 2026-12-04 |
| RETL | 4,125 | 2010-07-14 | 2026-12-04 |
| SOXL | 4,211 | 2010-03-11 | 2026-12-04 |
| TMF | 4,257 | 2010-01-04 | 2026-12-04 |
| TNA | 4,257 | 2010-01-04 | 2026-12-04 |
| TQQQ | 4,230 | 2010-02-11 | 2026-12-04 |
| TYD | 4,257 | 2010-01-04 | 2026-12-04 |
| UCO | 4,257 | 2010-01-04 | 2026-12-04 |
| UGL | 4,257 | 2010-01-04 | 2026-12-04 |
| UPRO | 4,257 | 2010-01-04 | 2026-12-04 |
| UTSL | 2,412 | 2017-05-03 | 2026-12-04 |
| YINN | 4,257 | 2010-01-04 | 2026-12-04 |

Data handling:

- **Adjusted total return.** `adjclose/close` is applied to open, high and low;
  the adjusted close is used for ranking and marking. Splits and dividends do
  not create fake price cliffs.
- **Header repair.** The repository CSVs carry the trailing `volume,adjclose`
  values under swapped labels. The loader identifies the price-like trailing
  column instead of trusting the header, so both layouts parse correctly.
- **One corrupt row removed.** DFEN 2024-06-03 prints
  `o=28.75 h=29.28 l=0.27 c=10.17` between surrounding prices near 28. That is a
  bad print, not a real move. The row is dropped; the surrounding two-session
  return is used instead. No other row in the 18-series snapshot fails the
  OHLC sanity check.
- **Survivorship bias.** The list is today's surviving fund set. Leveraged
  funds that were closed or liquidated are absent, so the sample is biased
  toward funds that survived. This matters more for 3x products than for broad
  ETFs because closures are common.

## 3. Variant table

Every row is `AGGRESSIVE - DIAGNOSTIC ONLY`.

| Strategy | CAGR | Sharpe | MaxDD | Worst year | Calmar | Turnover/yr | Cost ($) | Cost % init | Cost %/yr | Holdings (target / avg, range) | Status |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---|---|
| Top-2 | 7.70% | 0.42 | 88.51% | 2022 -51.97% | 0.09 | 9.95x | $172,351 | 67.59% | 1.89% | 2 / 2.1 (1-4) | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-5 | 15.95% | 0.56 | 65.42% | 2022 -53.95% | 0.24 | 7.79x | $256,267 | 101.56% | 1.47% | 5 / 4.8 (1-8) | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 no gate | 15.78% | 0.55 | 81.45% | 2022 -42.08% | 0.19 | 8.76x | $225,069 | 88.85% | 1.53% | 3 / 3.1 (3-5) | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 base | 14.72% | 0.53 | 73.10% | 2022 -53.67% | 0.20 | 8.73x | $214,519 | 84.68% | 1.57% | 3 / 3.0 (1-5) | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 25% vol | 16.23% | 0.65 | 48.49% | 2022 -27.87% | 0.33 | 6.49x | $162,042 | 63.97% | 1.17% | 3 / 3.2 (1-5) | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 30% vol | 16.71% | 0.62 | 54.41% | 2022 -33.33% | 0.31 | 7.22x | $179,153 | 70.72% | 1.29% | 3 / 3.1 (1-5) | AGGRESSIVE - DIAGNOSTIC ONLY |
| TQQQ buy & hold | 35.73% | 0.81 | 81.66% | 2022 -79.09% | 0.44 | 0.00x | $446 | 0.18% | 0.00% | 1 / 1.0 (1-1) | AGGRESSIVE - DIAGNOSTIC ONLY |

Notes:

- **Cost ($)** is cumulative transaction cost over the whole run.
  **Cost % init** is that dollar amount divided by the $250,000 starting
  capital; it can exceed 100 % when the equity compounds. **Cost %/yr** is the
  average annual cost drag as a percentage of average equity.
- **Holdings** is target count / realised average (minimum–maximum). Realised
  counts can exceed the target when a 5 %-ADV order is still being worked and
  the next monthly signal arrives before the previous target is complete.
  For the top-5 variant the target is 5, the realised average is 4.8, and the
  range is 1–8. The early years have fewer than five eligible names; the high
  end is carried-over execution, not a bigger selection.
- **Top-2 did not beat top-5.** The concentrated book was repeatedly whipsawed
  between leveraged sector, commodity and Treasury funds. The diversified
  five-name book had a higher CAGR and a much smaller drawdown in this sample.
- **Missing slots are not held in cash.** When fewer than N names pass the
  trend gate, the book equal-weights the names that do pass. In the early years
  the top-5 book is sometimes a one-, two- or three-name book at full gross,
  which is one reason its realised holdings average is below five.

## 4. Year table

Calendar-year total returns, net of costs. `2026*` is year-to-date through
2026-12-04. Every column is `AGGRESSIVE - DIAGNOSTIC ONLY`.

| Year | Top-2 | Top-5 | Top-3 no gate | Top-3 base | Top-3 25% vol | Top-3 30% vol | TQQQ |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2011 | 39.87% | 15.17% | 29.03% | 29.03% | 25.28% | 24.84% | -12.02% |
| 2012 | 16.82% | 18.03% | 23.36% | 21.64% | 20.87% | 23.29% | 52.29% |
| 2013 | 83.25% | 86.69% | 71.60% | 71.71% | 37.59% | 43.95% | 139.73% |
| 2014 | 4.49% | 36.79% | 16.89% | 16.92% | 4.39% | 3.18% | 57.09% |
| 2015 | -31.67% | -19.56% | -6.00% | -16.14% | -7.09% | -11.23% | 17.23% |
| 2016 | 1.34% | 4.15% | 6.86% | -1.81% | 10.61% | 7.63% | 11.38% |
| 2017 | 79.01% | 82.48% | 68.81% | 67.40% | 69.85% | 74.71% | 118.06% |
| 2018 | -41.13% | -16.51% | -33.55% | -27.69% | -21.45% | -21.09% | -19.79% |
| 2019 | -5.64% | -2.41% | 8.23% | 2.27% | 5.32% | 4.02% | 133.83% |
| 2020 | -47.82% | 20.24% | -35.93% | 0.11% | 11.11% | 6.62% | 110.05% |
| 2021 | 78.62% | 61.26% | 85.66% | 84.70% | 34.55% | 44.09% | 82.98% |
| 2022 | -51.97% | -53.95% | -42.08% | -53.67% | -27.87% | -33.33% | -79.09% |
| 2023 | 85.13% | 20.11% | 52.16% | 16.92% | 13.42% | 15.60% | 198.05% |
| 2024 | 5.39% | -1.04% | -24.94% | -24.86% | -3.42% | -4.46% | 58.27% |
| 2025 | 69.24% | 72.35% | 112.11% | 132.02% | 107.17% | 118.21% | 34.35% |
| 2026* | 2.28% | 33.30% | 58.44% | 58.58% | 42.60% | 51.31% | -5.76% |

## 5. Drawdown detail

| Strategy | MaxDD | Peak | Trough | Trough month | Worst calendar month | Worst month return | Status |
|---|---:|---|---|---|---|---:|---|
| Top-2 | 88.51% | 2018-01-23 | 2020-10-30 | 2020-10 | 2020-03 | -45.64% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-5 | 65.42% | 2018-01-26 | 2020-03-18 | 2020-03 | 2022-09 | -35.08% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 no gate | 81.45% | 2018-01-23 | 2020-03-20 | 2020-03 | 2020-03 | -46.61% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 base | 73.10% | 2018-01-23 | 2020-03-18 | 2020-03 | 2022-09 | -34.59% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 25% vol | 48.49% | 2018-01-23 | 2020-03-18 | 2020-03 | 2022-09 | -24.25% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 30% vol | 54.41% | 2018-01-23 | 2020-03-18 | 2020-03 | 2022-09 | -29.55% | AGGRESSIVE - DIAGNOSTIC ONLY |
| TQQQ buy & hold | 81.66% | 2021-11-19 | 2022-12-28 | 2022-12 | 2020-03 | -38.13% | AGGRESSIVE - DIAGNOSTIC ONLY |

The worst calendar month and the max-drawdown trough month are different
questions. For the top-2 book, the deepest drawdown bottomed in 2020-10, but
the single worst month was 2020-03. Both are shown.

## 6. Variant 3 — does the gate reduce drawdown without killing CAGR?

The top-3 decomposition isolates the two gates. Every row is
`AGGRESSIVE - DIAGNOSTIC ONLY`.

| Top-3 rule | CAGR | Sharpe | MaxDD | Worst year | Calmar | Turnover/yr | Cost %/yr | Status |
|---|---:|---:|---:|---|---:|---:|---:|---|
| No trend gate, no vol target | 15.78% | 0.55 | 81.45% | 2022 -42.08% | 0.19 | 8.76x | 1.53% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Trend gate, no vol target (base) | 14.72% | 0.53 | 73.10% | 2022 -53.67% | 0.20 | 8.73x | 1.57% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Trend gate + 25% vol target | 16.23% | 0.65 | 48.49% | 2022 -27.87% | 0.33 | 6.49x | 1.17% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Trend gate + 30% vol target | 16.71% | 0.62 | 54.41% | 2022 -33.33% | 0.31 | 7.22x | 1.29% | AGGRESSIVE - DIAGNOSTIC ONLY |

Answer:

- The **200-session trend gate** cuts max drawdown from 81.45 % to 73.10 %
  (−8.35 pp) at a cost of about 1.06 pp of CAGR (15.78 % → 14.72 %). It helps
  drawdown, but it is not free.
- The **volatility gate** is the more useful risk control in this sample. At a
  25 % target it cuts max drawdown to 48.49 % (−24.6 pp versus the base) while
  *raising* CAGR to 16.23 %. At 30 % it cuts max drawdown to 54.41 % and raises
  CAGR to 16.71 %. The gate is not killing CAGR; it is avoiding some of the
  worst compounding damage. That is still a diagnostic result on one sample,
  not a promise that vol targeting will always improve return.

## 7. Monte Carlo (1,000 block-bootstrap paths)

Method: 21-session blocks are sampled with replacement from each strategy's
realised daily net returns, reconstructed to the same 4,005-session length.
This preserves short-term autocorrelation and fat tails at the block scale, but
it does **not** re-run the signal on a new price path. It is a distributional
stress test, not a re-simulation of the strategy's path dependency.

Seed `20261206`; 1,000 paths; block length 21 sessions. The 95th-percentile
MaxDD is the bad tail: 95 % of bootstrap paths had a drawdown no larger than
that value. Every row is `AGGRESSIVE - DIAGNOSTIC ONLY`.

| Strategy | Median CAGR | 5th pct CAGR | 95th pct MaxDD | P(DD >= 70%) | P(DD >= 80%) | P(DD >= 90%) | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| Top-2 | 8.11% | -12.80% | 98.14% | 89.6% | 68.4% | 36.2% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-5 | 16.12% | -0.17% | 89.90% | 48.4% | 21.3% | 5.0% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 no gate | 16.88% | -4.05% | 94.99% | 71.1% | 45.0% | 16.1% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 base | 15.50% | -3.72% | 93.96% | 70.7% | 37.9% | 12.2% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 25% vol | 16.76% | 4.78% | 74.24% | 7.6% | 1.7% | 0.2% | AGGRESSIVE - DIAGNOSTIC ONLY |
| Top-3 + 30% vol | 17.24% | 3.40% | 80.78% | 19.2% | 5.4% | 0.5% | AGGRESSIVE - DIAGNOSTIC ONLY |
| TQQQ buy & hold | 37.03% | 7.15% | 94.25% | 78.1% | 43.6% | 12.3% | AGGRESSIVE - DIAGNOSTIC ONLY |

Reading the table:

- The **top-2** book has a high probability of a 70 % drawdown in the bootstrap
  (89.6 %) and a 36.2 % probability of a 90 % drawdown. Its 5th-percentile CAGR
  is negative. This is not a maximum-return strategy in this sample; it is a
  drawdown machine with occasional explosive years.
- The **top-5** book has a better median CAGR and a much lower 70 %-drawdown
  probability (48.4 %), but the 5th-percentile CAGR is still roughly flat.
- The **25 % vol-targeted top-3** has the best 5th-percentile CAGR (4.78 %) and
  the lowest tail drawdown of the rotation variants: 7.6 % probability of a
  70 % drawdown, 0.2 % of a 90 % drawdown. It gives up some median CAGR versus
  the 30 % target.
- The **TQQQ control** has the highest median CAGR (37.03 %) and the best
  5th-percentile CAGR (7.15 %), but the highest drawdown tail: 78.1 % chance of
  a 70 % drawdown and a 94.25 % 95th-percentile max drawdown.

## 8. What this says about maximum return

- **Highest CAGR:** TQQQ buy-and-hold, **35.73 %**, with an **81.66 % max
  drawdown** and a −79.09 % year in 2022. That is the number and the pain that
  comes with it. It is a control row, not a recommendation.
- **Highest rotation CAGR:** trend-gated top-3 with a **30 % vol target**,
  **16.71 %**, with a **54.41 % max drawdown**. The 25 % version is close
  (16.23 %) with a smaller 48.49 % drawdown.
- **The concentrated top-2 book did not win.** It returned 7.70 % with an
  88.51 % drawdown. Diversifying to five names raised CAGR to 15.95 % and cut
  max drawdown to 65.42 %. In this sample, concentration added pain, not
  return.
- **Vol targeting was the best risk tool tested.** It cut drawdown by roughly
  17–25 pp versus the ungated/base top-3 while keeping or improving CAGR. That
  is an in-sample result, not a guarantee.
- **Nothing here is promotable.** The track is deliberately labelled
  `AGGRESSIVE - DIAGNOSTIC ONLY` on every row. High CAGR in a 2011–2026 sample
  that ends near a leveraged-equity bull-market high is exactly the kind of
  result that should not be extrapolated.

## 9. Risks and limitations

- **Survivorship bias.** The 18-fund list is today's surviving set. Closed
  funds are missing, which flatters every variant.
- **3x product risk.** Daily reset, volatility decay, path dependence, fund
  closure and reverse splits are real. A 3x fund can lose 80–95 % in a bad
  cycle. The TQQQ control's −79.09 % year in 2022 is the warning, not an
  outlier to ignore.
- **Execution assumptions.** Orders are capped at 5 % of 20-session average
  dollar volume and carried forward. Some of these funds were thin in their
  early years; the cap is a real constraint, and the realised holdings ranges
  show the effect. The model still assumes the order eventually fills at the
  modelled spread and impact. As a sensitivity check, removing the cap and
  filling the whole target at the next open gave top-2 5.89 % CAGR / 89.55 %
  max drawdown and top-5 15.49 % / 67.11 %; the cap does not manufacture the
  ranking.
- **Cost model.** The shared model charges 5–35 bps half-spread plus
  square-root impact, SEC/TAF and no commission. It does not model borrow,
  because the book is long-only and cash-only. It also does not model a fund
  halt, delisting, or a reverse-split operational event.
- **Monte Carlo.** Block bootstrapping resamples realised returns; it does not
  re-optimise the signal on a new path. It understates the strategy's true path
  dependency and overstates the independence of blocks beyond 21 sessions.
- **Single sample.** 2011–2026 is one path, ending after a long leveraged-equity
  bull run. The year table shows how much of the result comes from a handful of
  explosive years (2013, 2017, 2021, 2023, 2025). Remove those and the
  compounding story changes.
- **No live wiring.** Nothing in V10.1, execution, settings, or the live host
  was edited. No orders were placed. No credentials were used. No crypto is in
  the universe.

## 10. Reproduce

```bash
python tools/v13_aggr_backtest.py --output tmp/v13_aggr_results.json
```

The runner prints one summary line per variant and writes the full JSON
(metrics, year table, monthly table, Monte Carlo, data provenance and repairs).
The backtest is deterministic; the Monte Carlo seed is fixed at `20261206`.

`AGGRESSIVE - DIAGNOSTIC ONLY` — not promotable, not safe, not live.
