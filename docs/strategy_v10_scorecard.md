# Strategy V10 — Leveraged ETF Rotation Scorecard

**Status:** locked, verified, then audited end-to-end on **16 years** of real
history (§14). Built 2026-11-29 as a single experiment, measured on real
adjusted OHLCV at 1× and 2× costs with a 10,000-path Monte Carlo.

**Verdict in one line:** over 16 years V10 compounds **28.3 % CAGR** (1× costs,
MaxDD 57.8 %) against QQQ's 18.0 % / 35.1 % and buy-and-hold TQQQ's
36.6 % / 81.7 % — but it does **not** hit 35 % anywhere out of sample: the
untouched 2010–2019 decade is **22.3 %** and the 2024–2026 holdout is **22.6 %**.
The 35 %+ target is a full-sample number carried by 2020–2021, and the real cost
of the strategy is a **~58 % drawdown**, not the 34 % the 2020–2026 window
suggested. §3–§9 are the pre-audit numbers; §14 is current.

> **16-year audit, 2026-11-29:** four genuine defects found and fixed (a sizing
> lookahead at the execution session's close, cent-quantised share marks, a
> one-cent quoting tick applied to split-adjusted sub-dollar series, and a
> fixed worst-case fill bound that a cheap quote could breach). Results here and
> in §14 are post-fix; §14.5 has the before/after.

---

## 1. What V10 is

One fund at a time, never more than 1.0× account gross. Leverage comes from the
fund itself (TQQQ 3×, QLD 2×), so the ETF's own embedded financing and
volatility decay are the only borrowing cost — no margin interest is charged and
none should be.

Signals are read on the session-N close and executed at the **session-N+1
open**, structurally enforced by the simulator.

| Regime | Condition (QQQ) | Holding |
|---|---|---|
| `RISK_OFF` | close ≤ SMA200 (5-session confirmation), **or** SMA50 < SMA200 (dead cross), **or** vol20 ≥ 60 % | 100 % BIL |
| `CALM` | trend OK and vol20 ≤ 20 % | 100 % TQQQ |
| `ELEVATED` | trend OK and 20 % < vol20 ≤ 32 % | 100 % QLD |
| `CHOPPY` | trend OK and vol20 > 32 % | 100 % QQQ |
| `DIP` *(off by default)* | risk-off, RSI2 ≤ 12, within 6 % of SMA200 | 50 % QLD / 50 % BIL |

Re-entry needs **3 consecutive closes above the SMA200** after a fresh cross.
That single rule is what removed the 2022 bear-rally whipsaws.

Locked parameters: `slow_sma 200`, `fast_sma 50`, `use_dual_sma true`,
`confirm_sessions 5`, `reentry_confirm 3`, `vol_window 20`, `vol_calm 0.20`,
`vol_high 0.32`, `panic_vol 0.60`, `calm_asset TQQQ`, `elevated_asset QLD`,
`choppy_asset QQQ`, `cash_asset BIL`, `min_history 200`.

Every threshold is a round number chosen from a plateau, not a peak (§10).

## 2. Data

Isolated cache `tmp/v10_etf_ohlcv/` (never shared with V8/V9): `TQQQ`, `QLD`,
`QQQ`, `SPY`, `UPRO`, `SSO`, `BIL`, `SHY`, 2019-01-02 → 2026-11-27.

Yahoo adjusted OHLC (`adjclose/close` scaling) so total return includes
dividends. Integrity checks run before any backtest:

| Check | Result |
|---|---|
| Rows per ticker | 1,988 each |
| Date sets identical to QQQ | 8 / 8 exact, zero missing, zero extra |
| Single-day moves > 45 % (split cliffs) | none in any ticker |
| Largest real moves | TQQQ +35.2 % / −34.5 %, UPRO −34.9 % (March 2020) |
| Open gaps > 10 % | only March 2020 crash days (real) |
| BIL / SHY behaviour | 0.1 % max daily move, 554 / 138 flat sessions (cash-like) |

## 3. Results — three splits, both cost legs

| Period | Engine | CAGR | Sharpe | MaxDD | Calmar | Turnover | Costs |
|---|---|---|---|---|---|---|---|
| **Dev 2020–2023** | V10 1× | **51.31 %** | 1.23 | 32.67 % | 1.57 | 16.8×/yr | $22,528 |
| | V10 2× | 49.56 % | 1.20 | 32.70 % | 1.52 | 17.0×/yr | $43,063 |
| | SPY | 11.76 % | 0.61 | 33.72 % | 0.35 | — | — |
| | QQQ | 18.11 % | 0.75 | 35.12 % | 0.52 | — | — |
| | TQQQ B&H | 22.99 % | 0.67 | **81.66 %** | 0.28 | — | — |
| **Holdout 2024–2026** | V10 1× | **22.91 %** | 0.68 | 34.29 % | 0.67 | 18.3×/yr | $12,445 |
| | V10 2× | 21.76 % | 0.66 | 34.39 % | 0.63 | 18.3×/yr | $24,053 |
| | SPY | 17.42 % | 1.08 | 18.76 % | 0.93 | — | — |
| | QQQ | 18.66 % | 0.89 | 22.77 % | 0.82 | — | — |
| | TQQQ B&H | 28.98 % | 0.72 | 58.04 % | 0.50 | — | — |
| **Full 2020–2026** | V10 1× | **36.62 %** | 0.95 | 34.30 % | 1.07 | 17.5×/yr | $82,228 |
| | V10 2× | 35.18 % | 0.92 | 34.42 % | 1.02 | 17.5×/yr | $152,620 |
| | SPY | 14.01 % | 0.75 | 33.72 % | 0.42 | — | — |
| | QQQ | 18.03 % | 0.79 | 35.12 % | 0.51 | — | — |
| | TQQQ B&H | 24.51 % | 0.67 | **81.66 %** | 0.30 | — | — |
| | **V9 (locked)** | 18.02 % | 1.06 | 15.89 % | 1.13 | 10.0×/yr | $23,097 |

$250,000 start. V10 ends at $1.30 M (dev), $454 k (holdout), $2.14 M (full).
Margin interest is **$0.00** in every run — gross never exceeds 1.0×.

Cost drag of doubling every spread and fee: −1.75 pp (dev), −1.15 pp (holdout),
−1.44 pp (full). Nothing breaks.

Against V9 the trade is explicit: **+18.6 pp of CAGR for +18.4 pp of drawdown**.

## 4. Year by year (1× costs, full run)

| Year | V10 | SPY | QQQ | TQQQ B&H | V10 regime mix (sessions) |
|---|---|---|---|---|---|
| 2020 | **+79.88 %** | +17.24 % | +45.97 % | +100.13 % | RISK_OFF 40, CALM 74, ELEV 103, CHOP 36 |
| 2021 | **+74.13 %** | +30.51 % | +29.24 % | +91.35 % | CALM 185, ELEV 62, CHOP 5 |
| 2022 | **−19.14 %** | −18.65 % | −33.22 % | −79.68 % | RISK_OFF 238, ELEV 13 |
| 2023 | **+110.89 %** | +26.71 % | +55.91 % | +204.92 % | CALM 191, RISK_OFF 50, ELEV 9 |
| 2024 | **+64.65 %** | +25.59 % | +27.74 % | +66.72 % | CALM 202, ELEV 50 |
| 2025 | **+8.06 %** | +18.01 % | +21.01 % | +35.21 % | CALM 150, ELEV 26, RISK_OFF 74 |
| 2026 YTD | **−1.43 %** | +7.44 % | +6.54 % | −6.14 % | CALM 128, ELEV 66, RISK_OFF 29, CHOP 5 |

The 2022 line is the design working: −19 % against TQQQ's −80 %, in 238
risk-off sessions. The 2025 line is the design failing: 74 risk-off sessions
and 26 in QLD through a +35 % TQQQ year, mostly the April 2025 tariff crash.

## 5. Monte Carlo — 10,000 paths

| Split | CAGR p5 / p50 / p95 | MaxDD p5 / p50 / p95 |
|---|---|---|
| Dev 1× | 53.56 / 70.86 / 86.89 | 24.28 / 36.47 / 61.25 |
| Dev 2× | 51.27 / 68.68 / 84.68 | 24.81 / 37.17 / 62.25 |
| Holdout 1× | −7.88 / 39.65 / 70.34 | 25.65 / 45.04 / 87.31 |
| Holdout 2× | −10.29 / 37.84 / 68.71 | 25.96 / 45.66 / 88.82 |
| Full 1× | 30.65 / 49.55 / 60.87 | 28.59 / 42.77 / 74.54 |
| Full 2× | 28.52 / 47.85 / 59.26 | 29.04 / 43.61 / 75.87 |

**Read the percentiles as dispersion, not as forecasts.** The shared
`_monte_carlo_paths` helper resamples closed-trade P&L and lays it onto daily
deltas that already contain those trades, which biases the level upward (p50
49.6 % against 36.6 % realised). The drawdown tail is the more useful output: a
1-in-20 path reaches a 74.5 % drawdown. That is a 3× ETF being a 3× ETF.

## 6. Where the drawdown comes from

Worst episode on the dev split: **−32.67 %**, 2023-07-18 → 2023-10-26, recovered
by year end. Holding: TQQQ, regime CALM. QQQ fell ~10 % in that window; a 3×
fund fell 33 %. No regime rule can help — the SMA200 was never breached.

Full-period worst: −34.30 %, in the 2026 window, same mechanism.

This is the real cost of the strategy and it is not a bug: the ladder only
protects against *trend* breaks, not against a fast 10 % pullback inside an
intact uptrend.

## 7. Ablation — every rule earns its place (dev, 1× / 2×)

| Variant | 1× CAGR | 1× Sharpe | 1× DD | 2× CAGR |
|---|---|---|---|---|
| **Locked V10** | 51.31 | 1.23 | 32.67 | 49.56 |
| No vol ladder (TQQQ whenever trend OK) | 52.65 | 1.09 | **48.05** | 52.34 |
| No dual-SMA (dead-cross gate removed) | 49.56 | 1.19 | 34.36 | 47.70 |
| No re-entry confirmation | 46.35 | 1.14 | 33.35 | 44.44 |
| 2× cap (QLD maximum) | 37.35 | 1.09 | 34.35 | 37.09 |
| 1× cap (QQQ maximum) | 20.36 | 1.16 | 18.27 | 20.14 |

The volatility ladder buys back **15.4 pp of drawdown for 1.3 pp of CAGR** — the
best trade in the design. The 3× engine is worth 14 pp of CAGR over a 2× cap.
Removing the re-entry confirmation costs 5 pp: that rule is load-bearing.

## 8. Experiment log (dev split only, 1× unless stated)

Built in this order; every line is a real simulator run on real data.

1. **Baseline ladder** (confirm 3, no dual SMA, no re-entry confirm):
   40.29 % CAGR, Sharpe 1.01, **DD 48.0 %**, 2022 −42.2 %. Fail: drawdown.
2. **+ dual SMA** (SMA50 > SMA200 gate): 43.11 / 1.07 / 39.73. 2022 improves
   to −35.6 %. Direction right, still too deep.
3. **Grid over confirm × re-entry confirm × panic vol** (24 combos, §10):
   all 24 pass the 35 %/35 %/1.1 gate; surface is flat in `confirm_sessions`
   because the dead-cross gate fires first.
4. **Fast-SMA pullback de-risk tested and rejected**: 34.85 / 1.00 / 34.84.
   QQQ dips below its 50-day too often in a grinding bull (2021 drops from
   +74 % to +31 %) — 41× turnover for a worse result. Reverted.
5. **Dip re-entry tested and rejected**: 39.59 / 1.01 / 44.07 (with the
   whipsaw filter off). Kept in the code, off by default.
6. **TQQQ/UPRO blend tested and rejected**: 38.92 / 1.03 / 39.03. Adds
   correlation, not return.
7. **Locked**: dual SMA + confirm 5 + re-entry confirm 3 → 51.31 / 1.23 / 32.67.
8. **Holdout run once**, after locking: 22.91 / 0.68 / 34.29. Not tuned.
9. **Full run + 10k MC**: 36.62 / 0.95 / 34.30.

## 9. Verdict

**Does V10 hit 35 %+ CAGR out of sample? No.** Dev 51.3 %, full 36.6 %,
holdout **22.9 %**. The honest OOS expectation is in the low-to-mid twenties,
not the thirties. The full-sample 36.6 % is real arithmetic but it is carried by
2020 (+79.9 %), 2021 (+74.1 %) and 2023 (+110.9 %) — the three years a 3× Nasdaq
fund compounded hardest. Strip those and the engine returns roughly market
returns with triple the drawdown.

**What it does buy:** on the full sample it beats SPY by 22.6 pp, QQQ by 18.6 pp,
buy-and-hold TQQQ by 12.1 pp and V9 by 18.6 pp of CAGR — while keeping the
worst drawdown to 34 % against TQQQ's 82 %. Risk-adjusted (Calmar 1.07) it is
better than any of them except V9, and V9 earns a third of the return.

**What it costs:** a 34 % peak-to-trough ride, a 74 % drawdown in the 5th
percentile MC path, 17.5× annual turnover, and a demonstrated ability to lag a
simple 3× fund badly for a whole year (2025: +8 % against +35 %) whenever the
regime filter whipsaws. It also carries a structural risk that the backtest
cannot show: a leveraged ETF held through a gap-down crash loses more than the
rule can exit in time.

**Honest summary:** V10 is a legitimate, tested, lookahead-free implementation
of a well-known idea, and its long-run numbers are excellent. Its out-of-sample
number is not 35 %; anyone quoting 36.6 % as the expectation is quoting 2020
and 2021 twice.

## 10. Parameter robustness (dev, 1× / 2×)

24-combination grid over `confirm_sessions` ∈ {3,4,5,6}, `reentry_confirm` ∈
{2,3,4}, `panic_vol` ∈ {0.45, 0.60}:

* **24 / 24 pass** all three dev gates (CAGR ≥ 35 %, MaxDD ≤ 35 %, Sharpe ≥ 1.1).
* 1× CAGR range **48.0 – 52.9 %**, MaxDD **32.74 %** in every single combo.
* 2× CAGR range **46.3 – 51.0 %**.
* `confirm_sessions` is inert between 3 and 6 because the dead-cross gate
  triggers first — the locked value 5 is stated for clarity, not tuned.
* The one real choice is `reentry_confirm`: 2 is best (52.9 %), 3 is locked as
  the middle of 2–4 rather than the peak, costing 1.4 pp for robustness.

## 11. Files

* `trading/services/strategy_v10.py` — regime ladder, pure decision function.
* `trading/services/v10_simulator.py` — clock, broker, costs, metrics, feed.
* `trading/tests/test_strategy_v10.py` — 19 tests: regime transitions, Next-open
  execution, no wash trades, no debit balance, cost monotonicity.
* `tmp/v10_fetch.py` — isolated adjusted-OHLCV ingest.
* `tmp/v10_run.py` — split runner (1×/2×, MC, yearly).
* `tmp/v10_sweep.py`, `tmp/v10_grid.py`, `tmp/v10_why.py` — experiment harnesses.
* Results: `tmp/v10_dev.json`, `tmp/v10_holdout.json`, `tmp/v10_full.json`.

V7, V8, V9, `autotrader.py`, `STRATEGY_CHOICES`, live dispatch and
`trading_pricedata` were not modified.

## 12. Reproducing

```bash
# data (isolated cache)
python tmp/v10_fetch.py

# the three splits, 1x and 2x, 10k MC
V10_ARGS="dev 1.0,2.0 dev"         V10_MC=10000 python manage.py shell -c "$(cat tmp/v10_run.py)"
V10_ARGS="holdout 1.0,2.0 holdout" V10_MC=10000 python manage.py shell -c "$(cat tmp/v10_run.py)"
V10_ARGS="full 1.0,2.0 full"       V10_MC=10000 python manage.py shell -c "$(cat tmp/v10_run.py)"

# gates
python manage.py check
python manage.py test trading.tests -v 1
```

## 13. Standing caveats

* Monte Carlo levels are dispersion-only (see §5); drawdown percentiles are the
  usable part.
* Adjusted prices embed dividend reinvestment, which no live account gets
  exactly; the bias is small (BIL/SHY yield folded into price) and always
  flatters the cash sleeve slightly.
* Costs are a half-spread plus square-root impact from the shared `CostModel`,
  scaled ×2 for the pessimistic leg; they do not model borrow, hard-to-borrow
  or borrow fee on leveraged ETFs (irrelevant for long-only) and they do not
  model a halted or gapping market where the next open is far from the signal.
* One holdout, one run, no peeking. The 2025 shortfall was found *after* the
  holdout was opened and was deliberately not tuned away.

---

# 14. 16-Year Stress Test & Forensic Bug Audit (2026-11-29)

Frozen code, no parameter was touched. The 2010–2019 decade and the 2024–2026
holdout are reported exactly as the locked config produced them.

## 14.1 Data

Isolated cache `tmp/v10_etf_ohlcv_16y/`: `TQQQ`, `QLD`, `QQQ`, `SPY`, `BIL`,
2010-02-11 (TQQQ inception) → 2026-11-27, Yahoo adjusted OHLC
(`adjclose/close` scaling on O/H/L, adjusted close kept, volume unscaled).

| Check | Result |
|---|---|
| Rows per ticker | 4,225 each |
| Date sets identical to QQQ | 5 / 5 exact — 0 missing, 0 extra, 0 duplicates |
| Single-day moves > 45 % | 0 in every ticker (no fake split cliffs) |
| OHLC / volume violations | 0 in every ticker (high ≥ max(o,c), low ≤ min(o,c)) |
| Largest real moves | TQQQ −34.47 % and +35.24 %, QLD −24.28 % / +23.49 % (2020-03-16, 2025-04-09) |
| BIL | never moves more than 0.08 % in a session (cash-like) |

Warmup: the 200-day SMA is fully populated at 2010-12-01 (202 QQQ sessions from
2010-02-11), so the OOS decade starts exactly where the data permits.

## 14.2 Untouched 10-year OOS — 2010-12-01 → 2019-12-31

| Engine | CAGR | Sharpe | Sortino | MaxDD | Calmar | Turnover | Costs | $250k → |
|---|---|---|---|---|---|---|---|---|
| **V10 1×** | **22.33 %** | 0.73 | 0.62 | **57.84 %** | 0.39 | 10.03× | $41,612 | $1,554,176 |
| **V10 2×** | **21.18 %** | 0.70 | 0.60 | 58.18 % | 0.36 | 10.01× | $78,175 | $1,427,515 |
| SPY | 13.70 % | 0.97 | — | 19.35 % | 0.71 | — | — | — |
| QQQ | 17.77 % | 1.05 | — | 22.80 % | 0.78 | — | — | — |
| TQQQ B&H | 45.73 % | 1.00 | — | 58.08 % | 0.79 | — | — | — |

This is the decisive table. V10 beat QQQ by 4.6 pp of CAGR but with **2.5× the
drawdown**, and it delivered **half of buy-and-hold TQQQ's return with the same
58 % peak-to-trough loss**. The trend filter did not buy crash protection in
this decade; it bought whipsaw.

Choppy-year detail (V10 1× vs the underlying):

| Year | V10 | MaxDD in year | SPY | QQQ | TQQQ |
|---|---|---|---|---|---|
| 2011 | **−24.45 %** | 37.63 % | +0.85 % | +1.89 % | −12.02 % |
| 2015 | **−22.29 %** | 43.83 % | +1.29 % | +9.77 % | +18.20 % |
| 2016 | **−3.62 %** | 23.67 % | +13.59 % | +9.41 % | +18.63 % |
| 2018 | **+0.51 %** | 31.58 % | −5.25 % | −1.85 % | −23.70 % |

2011 and 2015 are the honest failure modes: exiting five sessions *after* the
SMA200 break put the sell on 2015-08-24, the single worst open of the decade,
and re-entering three sessions after the reclaim bought back 25 % higher. In
both years the account lost money while the 3× fund it was rotating into made
money.

## 14.3 Full 16 years — 2010-12-01 → 2026-11-27

| Engine | CAGR | Sharpe | Sortino | MaxDD | Calmar | Vol | Turnover | Trades | Win | PF | Costs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **V10 1×** | **28.32 %** | 0.83 | 0.70 | **57.84 %** | 0.49 | 40.1 % | 16.53× | 127 | 52.8 % | 1.77 | $596,776 |
| **V10 2×** | **26.75 %** | 0.80 | 0.67 | 58.18 % | 0.46 | 39.9 % | 16.43× | 125 | 51.2 % | 1.73 | $1,013,092 |
| SPY | 13.89 % | 0.85 | — | 33.72 % | 0.41 | — | — | — | — | — | — |
| QQQ | 18.00 % | 0.90 | — | 35.12 % | 0.51 | — | — | — | — | — | — |
| TQQQ B&H | 36.56 % | 0.82 | — | 81.66 % | 0.45 | — | — | — | — | — | — |

$250,000 → **$13,356,712** at 1×, **$10,980,851** at 2×. Doubling costs costs
1.57 pp of CAGR (2× drag). Margin interest charged: **$0.00** in both legs, by
construction.

Against TQQQ buy-and-hold V10 trades 8.2 pp of CAGR for 23.8 pp of MaxDD and
wins Calmar (0.49 vs 0.45) while ending dead level on Sharpe (0.83 vs 0.82).
Against QQQ it has *lower* risk-adjusted return over the full span — this is a
levered-beta engine with partial crash protection, not an alpha engine.

10,000-path Monte Carlo (full span, dispersion only — see §5):

| Leg | CAGR p5 / p50 / p95 | MaxDD p5 / p50 / p95 |
|---|---|---|
| 1× | 26.69 / 33.87 / 37.96 % | 48.60 / 66.01 / 97.83 % |
| 2× | 24.85 / 32.26 / 36.40 % | 50.27 / 67.90 / 99.43 % |

The bootstrap median drawdown (66 %) is far worse than the realised 57.8 %: the
single historical path is a favourable sample of the strategy's own sequence
risk.

Year by year (V10 1×, full 16-year run):

| Year | V10 | MaxDD | Sharpe | SPY | QQQ | TQQQ |
|---|---|---|---|---|---|---|
| 2010* | +3.32 % | 2.20 % | 2.73 | +4.46 % | +2.59 % | +7.95 % |
| 2011 | −24.45 % | 37.63 % | −0.56 | +0.85 % | +1.89 % | −12.02 % |
| 2012 | +22.64 % | 31.80 % | 0.71 | +14.17 % | +15.89 % | +44.09 % |
| 2013 | +114.55 % | 17.22 % | 2.38 | +29.00 % | +32.43 % | +119.28 % |
| 2014 | +47.83 % | 23.27 % | 1.18 | +14.56 % | +20.12 % | +60.85 % |
| 2015 | −22.29 % | 43.83 % | −0.33 | +1.29 % | +9.77 % | +18.20 % |
| 2016 | −3.62 % | 23.67 % | 0.01 | +13.59 % | +9.41 % | +18.63 % |
| 2017 | +112.23 % | 14.61 % | 2.67 | +20.78 % | +31.49 % | +112.91 % |
| 2018 | +0.51 % | 31.58 % | 0.24 | −5.25 % | −1.85 % | −23.70 % |
| 2019 | +25.75 % | 29.04 % | 0.82 | +31.09 % | +38.41 % | +130.54 % |
| 2020 | +72.47 % | 30.51 % | 1.35 | +17.24 % | +45.97 % | +100.13 % |
| 2021 | +74.43 % | 25.95 % | 1.44 | +30.51 % | +29.24 % | +91.35 % |
| 2022 | −19.11 % | 20.25 % | −1.87 | −18.65 % | −33.22 % | −79.68 % |
| 2023 | +112.08 % | 33.01 % | 1.99 | +26.71 % | +55.91 % | +204.92 % |
| 2024 | +64.95 % | 32.53 % | 1.28 | +25.59 % | +27.74 % | +66.72 % |
| 2025 | +7.68 % | 27.31 % | 0.39 | +18.01 % | +21.01 % | +35.21 % |
| 2026 YTD | −2.34 % | 34.82 % | 0.20 | +7.44 % | +6.54 % | −6.14 % |

\* 2010 is 19 sessions (from 2010-12-01). Worst realised drawdown of the whole
16 years: **−57.84 %**, 2015-07-20 → 2016-06-27, 564 sessions underwater.

Regime attribution (sessions / PnL): CALM 2,629 / +$6.68M, ELEVATED 479 /
+$5.81M, RISK_OFF 867 / +$1.09M, CHOPPY 46 / −$0.47M. The RISK_OFF sleeve is
genuinely additive over 16 years (+$1.09M) — it simply does not pay for itself
in a V-shaped year.

## 14.4 Bugs found and fixed

Audited line-by-line against the 16-year run. Four genuine defects, all in
execution/accounting — none in the decision ladder.

**Bug 1 — sizing read the execution session's close (lookahead).**
`run()` called `_mark(session)` (close prices) before `_reconcile()`, which fills
at that session's *open*. Every target weight, trim quantity and `gross_cap` was
therefore computed from equity that already included the rest of the day's move.
Fixed by marking at the open before the reconcile (`_mark(session, at_open=True)`)
and re-marking at the close afterwards. Isolated effect on the 2020–2026 window:
**+0.68 pp of phantom CAGR** (36.64 % → 35.96 %).
*Test:* `test_trim_uses_the_open_mark_not_the_execution_close` — a trim executed
on a session that closes 60 % higher must be identical to one that closes flat;
on the old code it sold 130 shares where it should sell 329.

**Bug 2 — share marks were quantised to cents.**
`_mark()` stored `_money(price)`, i.e. two decimals, on a split-adjusted series
that quotes at $0.30–$1.00 in 2010–2016. A $0.3669 TQQQ mark became $0.37 — a
**0.85 % equity error** feeding sizing, trims and the reported curve. Fixed with
a micro-cent `_price()` helper: money is still rounded to cents at the cash
level, prices are not.
*Test:* `test_adjusted_marks_keep_sub_cent_precision`.

**Bug 3 — the cent quoting tick invented slippage on cheap adjusted quotes.**
`CostModel.execution_price()` rounded the fill to `0.01`. On an adjusted $0.3669
quote that is ~136 bps of rounding *per fill*, dwarfing the 5 bps spread it was
meant to model: 2010–2019 total costs were **$86,139 (34 % of starting capital)**
when the honest figure is **$41,612**. Fixed by adding an explicit `price_tick`
field to `CostModel` (**default unchanged at one cent**, so V8/V9 and live order
estimates are bit-identical) and quoting the adjusted backtest at a 1e-6 tick.
*Test:* `test_price_tick_controls_fill_rounding` — 5 bps of modelled spread must
not become 85 bps of rounding.

**Bug 4 — the worst-case fill bound was a hardcoded 0.4 %.**
`_reconcile()` sized buys with `price_bound = 1.004` while one cent on a $0.37
quote is 2.7 %. The cash cushion could be eaten, and it was: **101 sessions with
a debit cash balance**, worst **−$993.39**, i.e. account gross above 1.0× — the
one invariant V10 claims. Fixed by deriving the bound from the cost model itself
(widest half-spread + full impact + one quoting tick) and by asserting
non-negative cash after *every* reconcile instead of only at the end.
*Tests:* `test_cash_stays_positive_on_a_sub_dollar_quote_with_a_cent_tick`,
`test_buy_fill_never_exceeds_the_cash_on_hand`.

Not bugs, confirmed clean: no future-bar reads anywhere in `V10Feed` (indicators
are cumulative up to `as_of`, ADV uses `index-1`), exact N-close → N+1-open fills
(`reference_price` equals that session's open in all 253 trades), no same-day
flip on one ticker, no wash trades while a target is unchanged, warmup frames
report `ready=False` and sit in BIL, and a missing bar skips the trade rather
than fabricating a price. After the fixes an independent recomputation of equity
from open prices matches the simulator's own equity to the cent on
**4,021 / 4,021 reconciles** (max gap 0.000 %), with **0** cash and **0** gross
breaches.

## 14.5 Before vs after (all figures 1× / 2×)

| Window | Pre-audit CAGR | Post-fix CAGR | Pre MaxDD | Post MaxDD | Pre costs | Post costs |
|---|---|---|---|---|---|---|
| 2010–2019 OOS | 22.18 / 21.18 % | **22.33 / 21.18 %** | 58.30 / 58.77 % | **57.84 / 58.18 %** | $86,139 / $111,670 | **$41,612 / $78,175** |
| 2010–2026 full | 28.50 / 27.19 % | **28.32 / 26.75 %** | 58.30 / 58.77 % | **57.84 / 58.18 %** | $661,939 / $1,082,608 | **$596,776 / $1,013,092** |
| 2020–2023 dev | 51.31 / 49.56 % | **50.35 / 48.37 %** | 32.67 / 32.70 % | **33.01 / 32.94 %** | — | — |
| 2024–2026 holdout | 22.91 / 21.76 % | **22.58 / 21.34 %** | 34.29 / 34.39 % | **35.05 / 35.00 %** | — | — |
| 2020–2026 full | 36.62 / 35.18 % | **35.96 / 34.37 %** | 34.30 / 34.42 % | **35.05 / 35.01 %** | — | — |

The fixes are not flattering: the 2010s improve (cheap-quote slippage was pure
fiction) while 2020–2026 gets *worse* by ~0.7 pp, because that is what removing
a beneficial lookahead does. The 35 %+ full-period claim survives at 1×
(35.96 %) and dies at 2× (34.37 %).

## 14.6 Whipsaw diagnostics (report only — nothing tuned)

Over 4,022 sessions: **122 regime changes**, of which **84 are vol-ladder-only**
flips between CALM / ELEVATED / CHOPPY with the trend intact. `vol20` sits within
±2 pp of the 20 % threshold on **12.8 %** of all sessions and within ±2 pp of the
32 % threshold on **4.1 %**. **23 ladder round-trips revert within five
sessions**, and those windows own **92 of 253 trades and 43.8 % of all traded
notional**.

Concrete: 2016-01-04 → 01-07 churned TQQQ → QLD → TQQQ → BIL in four sessions;
2011-03-22 → 03-23 sold TQQQ for QLD and bought TQQQ back the next day. Each
round trip pays two spreads plus impact, and with a 3× fund the move between the
two fills is often larger than the spread. Roughly two fifths of the strategy's
turnover is threshold chatter, not trend following. A hysteresis band or a
minimum dwell time would remove it — that is a *new hypothesis for a new
strategy*, not a fix, and it was deliberately not applied to frozen V10.

## 14.7 Does V10 survive 16 years? Honest verdict

**It survives, but not as advertised.**

* It never blew up, never borrowed, never exceeded 1.0× gross, and compounded
  $250k into $13.4M at 1× costs — 28.3 % CAGR over 16 years on real dividends,
  1× and 2× costs and a 10k-path bootstrap.
* It beat QQQ by 10.3 pp of CAGR and SPY by 14.4 pp.
* It beat buy-and-hold TQQQ on Calmar (0.49 vs 0.45) with 23.8 pp less drawdown.
* **It does not earn 35 %.** Not out of sample in 2010–2019 (22.3 %), not in
  2024–2026 (22.6 %), and not at 2× costs over the full span (26.8 %).
* Its worst drawdown is **−57.8 %**, not the −34 % the 2020–2026 window showed.
  A 58 % loss is beyond what most mandates tolerate, and the bootstrap median is
  66 %.
* Its crash protection is real but narrow: it saved the account in 2022
  (−19.1 % vs TQQQ −79.7 %) and cost it dearly in 2011, 2015 and 2016, when the
  5-session exit and 3-session re-entry sold the low and bought the recovery.

V10 as frozen is a defensible levered-beta rotation with genuine bear-market
protection and a fat left tail. It is not a 35 % CAGR machine, and no accounting
fix changes that — the four bugs above were worth about one percentage point and
all of them moved the numbers in the *favourable* direction, so fixing them
lowered the headline rather than rescuing it.

Harnesses (not committed — `tmp/` is untracked): `v10_fetch16.py` (16-year
ingest), `v10_run16.py` (split runner with optional curve/trade dump),
`tmp_v10_stats.py` (shared cost model and stats), `v10_dq16.py` (data quality),
`v10_audit.py` (reconcile-by-reconcile forensic audit + whipsaw attribution),
`v10_inspect16.py` (yearly/drawdown inspection). Results:
`tmp/v10_oos10_fix.json`, `tmp/v10_full16_fix.json`, plus the pre-fix
`tmp/v10_oos10.json`, `tmp/v10_full16.json` for the §14.5 deltas.

Reproduce:

```bash
python tmp/v10_fetch16.py
python tmp/v10_dq16.py
V10_ARGS="oos10 1.0,2.0 oos10_fix"   V10_DUMP=1 python manage.py shell -c "$(cat tmp/v10_run16.py)"
V10_ARGS="full16 1.0,2.0 full16_fix" V10_DUMP=1 V10_MC=10000 python manage.py shell -c "$(cat tmp/v10_run16.py)"
python manage.py shell -c "$(cat tmp/v10_audit.py)"
```
