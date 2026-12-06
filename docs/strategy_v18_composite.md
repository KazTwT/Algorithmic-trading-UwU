# Strategy V18 — custom composite engine (the V6-style build)

**Status:** research only. **Not live, not paper-eligible, no orders placed.**
This branch does not touch V10.1, the execution path, broker credentials or live
settings. No tuning was performed after the first result; one a-priori
configuration was run.

**Branch:** `loop/v18` · **Code:** `tools/v18_composite_engine.py`,
`tools/v18_backtest_runner.py` · **Result:** base engine **rejected**.

---

## 1. Plain verdict

The base V18 engine is **worse than the current best honest book** and fails the
40 % CAGR / 25 % MaxDD gate on CAGR.

| Book | OOS CAGR | OOS MaxDD | Verdict |
|---|---:|---:|---|
| **V18 base (this run)** | **6.81 %** | **16.30 %** | **REJECTED** |
| Current best honest book (blend) | 24.26 % | 24.95 % | current best |
| Gap vs current best | **−17.45 pp** | **+8.65 pp lower DD** | CAGR failure |

The engine passes the drawdown half of the gate with room to spare, but it is
not close on return: **6.81 % OOS CAGR vs 24.26 % for the current best**. The
gap is **−17.45 percentage points**, far larger than any plausible implementation
noise. It also misses the 40 % CAGR gate by **33.19 points**.

Per the operator's keep-only-if-better rule, the base is already worse than the
current best on the same out-of-sample window, so **no additional components
were tested and none were kept**. The required row is recorded at the end of
this document.

There is **no winner**. Because the base result fails, there is no
`UNREJECTED` tag to consider.

---

## 2. Universe and data provenance

- Universe: the 17 ETFs in `data/yahoo`:
  `SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC`.
- `data/yahoo_div` is **not present in this worktree**, so the optional
  factor/sector set was not available and was not used. No substitute data was
  invented.
- Bars are the pinned Yahoo snapshot already in the repository. No synthetic
  series, no back-filled tickers, no ticker is carried before its first bar or
  after its last bar. `XLRE` starts 2015-10-08 and `XLC` starts 2018-06-19;
  both enter the candidate set only from their real inception dates.
- Prices are total-return adjusted through the existing loader
  (`adjclose/close` applied to the whole bar).
- Measurement window: **2011-01-03 → 2026-12-02**. In-sample:
  **2011-01-03 → 2018-12-31**. Out-of-sample: **2019-01-01 → 2026-12-02**.
- Starting capital: **$250,000** per run.

The 17-ETF universe is a fixed current ETF set, so there is a mild universe
selection bias; there is no stock survivorship snapshot and no delisted-name
back-fill in this track. The result nevertheless fails, so no survivorship
excuse is needed.

---

## 3. The one a-priori configuration

All values below were fixed before the first result was inspected.

| Layer | Parameter | Value |
|---|---|---:|
| Universe | real ETFs in `data/yahoo` | 17 |
| Regime | SPY close > SMA200 | required condition A |
| Regime | SPY 20-session vol < trailing 80th pct | required condition B |
| Regime | both / one / neither | 1.0× / 0.5× / cash |
| Regime | trailing percentile window | 252 sessions |
| Ranking | 126-session return weight | 0.45 |
| Ranking | 63-session return weight | 0.30 |
| Ranking | trend weight, `close/SMA200 − 1` clipped to [−1, 1] | 0.25 |
| Ranking | eligibility | 126-session return > 0 |
| Ranking | held names | top 8 |
| Selection refresh | weekly (ISO week change); risk checks daily | 5 sessions |
| Sizing | inverse 20-session vol, equal risk budget | — |
| Sizing | per-name floor / cap (risk-normalised base allocation) | 8 % / 20 % |
| Sizing | sector cap | 50 % |
| Sizing | portfolio vol target, trailing 63-session covariance | 20 % |
| Sizing | correlation fallback when <63 overlapping returns | 0.35 |
| Sizing | gross cap | 1.25× |
| Compounding | pyramid adds of original tranche at +10 % / +20 % | 0.25× each |
| Stops | breakeven ratchet once peak close ≥ +8 % | stop at entry |
| Stops | chandelier | highest close − 3.0 × ATR(14) |
| Stops | hard stop | −15 % from original entry |
| Risk brake | gross ladder | 1.25 → 1.00 at −8 % → 0.75 at −14 % → 0.50 at −20 % |
| Risk brake | recovery | restore one step after +5 % from the ladder trough |
| Rebalance | band / minimum trade | 20 % / 1 % of equity |
| Execution | decision / fill | session-N close → N+1 open |
| Costs | shared `CostModel` | 0 commission, SEC/TAF, 5 bps half-spread, 10 bps impact, 5 % ADV cap, 7.5 % margin |

Two implementation details are declared because the spec is silent on them:
selection refreshes weekly while regime, stops, ladder and execution are checked
every session; and the per-name 8 %/20 % bounds apply to the risk-normalised
base allocation before the portfolio-volatility scaler, so a de-risked book can
put less than 8 % of equity in every name while preserving the relative risk
budget. The hard per-name equity cap of 20 % is still enforced after scaling.

---

## 4. Spec-to-code map

| Spec item | Code location | Behaviour |
|---|---|---|
| One a-priori parameter set | `tools/v18_composite_engine.py:73` `V18Config` | all constants above |
| Real ETF load, point-in-time membership | `tools/v18_composite_engine.py:843` `load_feed` | existing `load_yahoo_snapshot` / `feed_from_snapshot` |
| Regime gate | `:260` `_regime_multiplier` | SMA200 + trailing 80th-pct vol20, 1.0/0.5/0.0 |
| Trailing vol percentile | `:248` `_expanding_percentile` | point-in-time 252-session window |
| Custom composite score | `:273` `_score_row` | 0.45×126d + 0.30×63d + 0.25×clipped trend |
| Positive 126d requirement / top 8 | `:304` `_select` | require `ret126 > 0`, sort, take 8 |
| Inverse-vol equal-risk sizing, bounds | `:158` `bounded_normalise`, `:511` `_desired_targets` | inverse 20d vol, floor/cap |
| Portfolio vol target | `:314` `_realized_vol` | trailing 63-session covariance, 20 % target |
| Sector / name / gross caps | `:511` `_desired_targets`, `:623` `_reconcile` | 50 % / 20 % / 1.25× |
| Drawdown ladder + recovery | `:355` `_ladder_update` | 1.25/1.00/0.75/0.50, one step per +5 % |
| Pyramid + breakeven + chandelier + hard stop | `:511` `_desired_targets` | 0.25× at +10/+20, entry stop at +8 %, peak−3ATR, −15 % |
| Session-N close → N+1 open | `:724` `run`, `:623` `_reconcile` | pending weights consumed one session later |
| Shared cost model / slippage / margin | `:412` `_execute`, `:769` `_finalize` | `CostModel`, margin interest on debit cash |
| Walk-forward / MC / tables | `tools/v18_backtest_runner.py:50` `main` | IS/OOS, 4 folds, 1,000 paths |

---

## 5. Measurement protocol

- Decisions are formed only from indicators available at the session-N close.
  Every fill uses session-N+1 open plus the shared `CostModel` (no same-bar
  close execution, no lookahead).
- Costs: zero per-share commission, SEC Section 31 and FINRA TAF on sales,
  5 bps base half-spread widening to 35 bps for illiquid names, 10 bps
  square-root impact coefficient, 5 % prior-session volume cap, 7.5 % annual
  margin interest on negative cash, $0.000001 price tick for adjusted quotes.
- 4-fold walk-forward uses four contiguous 4-year folds:
  2011–2014, 2015–2018, 2019–2022, 2023–2026. Each fold restarts at $250k.
- Monte Carlo: 1,000 paths, 21-session block bootstrap of the OOS daily equity
  returns, seed 18, $250k start. Blocks preserve short-horizon autocorrelation.
- Annualised turnover is total traded notional divided by average equity and
  elapsed years; it is high because selection refreshes weekly and the
  rebalance band can trim/add every session.

### Realised cost burden

| Window | Total cost | % of $250k initial | Slippage | Margin interest | Turnover / yr |
|---|---:|---:|---:|---:|---:|
| IS 2011–2018 | $51,456 | 20.58 % | $31,685 | $18,740 | 25.12× |
| OOS 2019–2026 | $56,321 | 22.53 % | $37,220 | $17,982 | 25.62× |
| Full 2011–2026 | $133,544 | 53.42 % | $86,071 | $44,810 | 25.42× |

The cost drag is real and large, but it is not the explanation for a 17-point
CAGR gap: the book's realised volatility is only about 11 %, so the engine is
simply not taking enough market risk to reach the target.

---

## 6. In-sample / out-of-sample result

| Window | CAGR | Sharpe | MaxDD | Volatility | Total return | Avg names | Trades |
|---|---:|---:|---:|---:|---:|---:|---:|
| IS 2011-01-03 → 2018-12-31 | 4.87 % | 0.51 | 14.99 % | 10.30 % | 46.10 % | 6.8 | 1,249 |
| **OOS 2019-01-01 → 2026-12-02** | **6.81 %** | **0.66** | **16.30 %** | **10.98 %** | **68.29 %** | **6.6** | **1,262** |
| Full 2011-01-03 → 2026-12-02 | 5.83 % | 0.59 | 16.27 % | 10.64 % | 145.98 % | 6.7 | 2,528 |

### Gate and comparison

| Book | OOS CAGR | OOS MaxDD | OOS Sharpe | 40 % CAGR gate | 25 % DD gate |
|---|---:|---:|---:|---|---|
| **V18 base** | **6.81 %** | **16.30 %** | **0.66** | **FAIL (−33.19 pp)** | **PASS** |
| V10.1 reference | 29.48 % | 39.56 % | 0.82 | — | FAIL (by its own 25 % rule) |
| Current best blend | 24.26 % | 24.95 % | — | — | PASS |
| V11 trend reference | 16.80 % | 23.00 % | ~1.04 | — | PASS |

V18 is not promoted. It is a low-volatility, cost-heavy allocation that fails
the return gate and is dominated by the current best on CAGR, while being
safer on drawdown. The gate requires both return and drawdown; the return half
is decisive.

---

## 7. Four-fold walk-forward table

| Fold | Window | CAGR | Sharpe | MaxDD | Volatility | Total return | Trades | Cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2011-01-03 → 2014-12-31 | 7.33 % | 0.68 | 12.67 % | 11.40 % | 32.59 % | 609 | $23,485 |
| 2 | 2015-01-02 → 2018-12-31 | 2.61 % | 0.33 | 14.90 % | 9.07 % | 10.82 % | 630 | $21,108 |
| 3 | 2019-01-02 → 2022-12-30 | 10.23 % | 0.90 | 11.82 % | 11.56 % | 47.60 % | 569 | $27,164 |
| 4 | 2023-01-03 → 2026-12-02 | 4.44 % | 0.44 | 12.54 % | 11.32 % | 18.46 % | 658 | $25,357 |

The folds are consistent with the headline: every fold is positive, but only
the 2019–2022 fold reaches double-digit CAGR, and none is near 40 %. The
2015–2018 fold is the weakest at 2.61 % CAGR with a 14.90 % drawdown.

---

## 8. Monte Carlo (1,000 paths, 21-session blocks, seed 18)

| Statistic | CAGR | MaxDD |
|---|---:|---:|
| 5th percentile | 0.67 % | 11.42 % |
| 25th percentile | 4.42 % | — |
| Median | 6.79 % | 17.39 % |
| 75th percentile | 9.52 % | — |
| 95th percentile | 13.29 % | 30.15 % |

- Probability of CAGR ≥ 40 %: **0.00**
- Probability of MaxDD ≤ 25 %: **0.86**
- Median final equity from $250k: **$419,873**

Even the 95th-percentile bootstrap CAGR (13.29 %) is far below the 40 % gate.
The bootstrap does not rescue the result.

---

## 9. Per-year table (full 2011–2026 run)

| Year | Return | Sharpe | MaxDD | Sessions |
|---|---:|---:|---:|---:|
| 2011 | −4.58 % | −0.37 | 11.85 % | 252 |
| 2012 | 3.40 % | 0.38 | 8.72 % | 250 |
| 2013 | 29.74 % | 1.96 | 7.24 % | 252 |
| 2014 | 3.58 % | 0.39 | 8.17 % | 252 |
| 2015 | −10.62 % | −0.95 | 14.17 % | 252 |
| 2016 | 6.32 % | 1.03 | 4.15 % | 252 |
| 2017 | 14.86 % | 1.76 | 4.01 % | 251 |
| 2018 | 0.95 % | 0.14 | 8.07 % | 251 |
| 2019 | 11.19 % | 1.30 | 5.14 % | 252 |
| 2020 | 19.87 % | 1.40 | 9.28 % | 253 |
| 2021 | 22.81 % | 1.42 | 7.13 % | 252 |
| 2022 | −10.04 % | −1.63 | 10.62 % | 251 |
| 2023 | 3.54 % | 0.41 | 10.31 % | 250 |
| 2024 | 1.18 % | 0.16 | 6.81 % | 252 |
| 2025 | 10.01 % | 1.06 | 6.51 % | 250 |
| 2026 | −0.77 % | −0.02 | 10.57 % | 231 |

The OOS run restarts from $250k and produces essentially the same years:
2019 +11.50 %, 2020 +19.85 %, 2021 +22.82 %, 2022 −10.07 %, 2023 +3.47 %,
2024 +1.25 %, 2025 +9.97 %, 2026 −1.04 %.

Three negative years (2011, 2015, 2022) and two near-flat years (2018, 2026)
show the book is not a smooth compounder. The best year, 2013 (+29.74 %), is an
IS year and is still below the 40 % CAGR gate.

---

## 10. Keep-only-if-better log

| Change | OOS CAGR | OOS MaxDD | OOS Sharpe | Decision |
|---|---:|---:|---:|---|
| Base V18 composite (this document) | 6.81 % | 16.30 % | 0.66 | **no improvement** vs 24.26 % / 24.95 % current best; stop |

No follow-up component was tested because the base already failed the
same-window comparison. No parameter was changed after the result was seen.

---

## 11. Verdict

**REJECTED.** The base V18 engine produces **6.81 % OOS CAGR / 16.30 % OOS
MaxDD / 0.66 OOS Sharpe** on real ETF data from 2019–2026. It passes the 25 %
drawdown gate but misses the 40 % CAGR gate by 33.19 points and is 17.45 points
worse than the current best honest book on CAGR. The result is not a winner and
does not earn an `UNREJECTED` tag. No components were accumulated after the base
result.
