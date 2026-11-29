# Strategy V10 — Leveraged ETF Rotation Scorecard

**Status:** locked and verified. Built 2026-11-29 as a single experiment, measured
on real adjusted OHLCV at 1× and 2× costs with a 10,000-path Monte Carlo.

**Verdict in one line:** V10 delivers **36.6 % CAGR over the full 6.9 years**
(1× costs, MaxDD 34.3 %) versus V9's 18.0 % — but it does **not** hit 35 % out
of sample: the untouched 2024–2026 holdout is **22.9 % CAGR** with a 34.3 %
drawdown. The 35 %+ target is a full-sample number, carried by 2020–2021.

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
