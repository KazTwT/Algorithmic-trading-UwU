# Strategy V10 â” Leveraged ETF Rotation Scorecard

**Status:** locked, verified, audited end-to-end on **16 years** of real history
(Â§14), then upgraded once and re-audited (**V10.1**, Â§15). Measured on real
adjusted OHLCV at 1Ã— and 2Ã— costs.

**Verdict in one line:** V10.1 compounds **32.6 % CAGR at 1Ã— costs (31.4 % at
2Ã—)** over 16 years with a **38.0 % worst drawdown**, against QQQ's 18.0 % /
35.1 % and buy-and-hold TQQQ's 36.6 % / 81.7 %. That is +4.3 pp of CAGR and
â’19.9 pp of drawdown versus the locked V10 baseline (28.3 % / 57.8 %). It still
does **not** reach 35 % out of sample â” 2010â“2019 is 29.0 %, 2024â“2026 is 27.5 %
â” and the target is met only in the 2020â“2026 window (37.9 % / 36.2 %).
Â§3â“Â§9 are the pre-audit numbers, Â§14 the 16-year audit, Â§15 the V10.1 upgrade,
Â§16 the code audit, Â§17 the cutover, Â§18 the cross-universe test, Â§19 the
Stage 1/2 overhaul audit (which corrects the harness volume cap), and **Â§20 the
final two-phase overhaul and audit** (live-host data integrity, session clock,
stale quotes, volume edge, config robustness).

> **16-year audit, 2026-11-29:** four genuine defects found and fixed (a sizing
> lookahead at the execution session's close, cent-quantised share marks, a
> one-cent quoting tick applied to split-adjusted sub-dollar series, and a
> fixed worst-case fill bound that a cheap quote could breach). Results here and
> in Â§14 are post-fix; Â§14.5 has the before/after.

> **Stage 1/2 overhaul, 2026-11-29:** the execution-volume cap now uses the
> prior session's volume, not the execution session's full volume. Where Â§19
> differs from earlier tables, Â§19 is authoritative. No strategy rule changed.

---

## 1. What V10 is

One fund at a time, never more than 1.0Ã— account gross. Leverage comes from the
fund itself (TQQQ 3Ã—, QLD 2Ã—), so the ETF's own embedded financing and
volatility decay are the only borrowing cost â” no margin interest is charged and
none should be.

Signals are read on the session-N close and executed at the **session-N+1
open**, structurally enforced by the simulator.

| Regime | Condition (QQQ) | Holding |
|---|---|---|
| `RISK_OFF` | close â¤ SMA200 (5-session confirmation), **or** SMA50 < SMA200 (dead cross), **or** vol20 â¥ 60 % | 100 % BIL |
| `CALM` | trend OK and vol20 â¤ 20 % | 100 % TQQQ |
| `ELEVATED` | trend OK and 20 % < vol20 â¤ 32 % | 100 % QLD |
| `CHOPPY` | trend OK and vol20 > 32 % | 100 % QQQ |
| `DIP` *(off by default)* | risk-off, RSI2 â¤ 12, within 6 % of SMA200 | 50 % QLD / 50 % BIL |

Re-entry needs **3 consecutive closes at least 1.25 % above the SMA200** after
being risk-off. That rule is what removed the 2022 bear-rally whipsaws; the
1.25 % clearance band is V10.1's single change (Â§15).

Locked parameters: `slow_sma 200`, `fast_sma 50`, `use_dual_sma true`,
`confirm_sessions 5`, `reentry_confirm 3`, `reentry_buffer 0.0125`,
`vol_window 20`, `vol_calm 0.20`, `vol_high 0.32`, `panic_vol 0.60`,
`calm_asset TQQQ`, `elevated_asset QLD`, `choppy_asset QQQ`, `cash_asset BIL`,
`min_history 200`. Inert switches kept for reproducibility: `vol_band 0.0`,
`exit_buffer 0.0`, `risk_off_asset BIL`, `risk_off_trend false` (all rejected in
Â§15).

Every threshold is a round number chosen from a plateau, not a peak (Â§10).

## 2. Data

Isolated cache `tmp/v10_etf_ohlcv/` (never shared with V8/V9): `TQQQ`, `QLD`,
`QQQ`, `SPY`, `UPRO`, `SSO`, `BIL`, `SHY`, 2019-01-02 â’ 2026-11-27.

Yahoo adjusted OHLC (`adjclose/close` scaling) so total return includes
dividends. Integrity checks run before any backtest:

| Check | Result |
|---|---|
| Rows per ticker | 1,988 each |
| Date sets identical to QQQ | 8 / 8 exact, zero missing, zero extra |
| Single-day moves > 45 % (split cliffs) | none in any ticker |
| Largest real moves | TQQQ +35.2 % / â’34.5 %, UPRO â’34.9 % (March 2020) |
| Open gaps > 10 % | only March 2020 crash days (real) |
| BIL / SHY behaviour | 0.1 % max daily move, 554 / 138 flat sessions (cash-like) |

## 3. Results â” three splits, both cost legs

| Period | Engine | CAGR | Sharpe | MaxDD | Calmar | Turnover | Costs |
|---|---|---|---|---|---|---|---|
| **Dev 2020â“2023** | V10 1Ã— | **51.31 %** | 1.23 | 32.67 % | 1.57 | 16.8Ã—/yr | $22,528 |
| | V10 2Ã— | 49.56 % | 1.20 | 32.70 % | 1.52 | 17.0Ã—/yr | $43,063 |
| | SPY | 11.76 % | 0.61 | 33.72 % | 0.35 | â” | â” |
| | QQQ | 18.11 % | 0.75 | 35.12 % | 0.52 | â” | â” |
| | TQQQ B&H | 22.99 % | 0.67 | **81.66 %** | 0.28 | â” | â” |
| **Holdout 2024â“2026** | V10 1Ã— | **22.91 %** | 0.68 | 34.29 % | 0.67 | 18.3Ã—/yr | $12,445 |
| | V10 2Ã— | 21.76 % | 0.66 | 34.39 % | 0.63 | 18.3Ã—/yr | $24,053 |
| | SPY | 17.42 % | 1.08 | 18.76 % | 0.93 | â” | â” |
| | QQQ | 18.66 % | 0.89 | 22.77 % | 0.82 | â” | â” |
| | TQQQ B&H | 28.98 % | 0.72 | 58.04 % | 0.50 | â” | â” |
| **Full 2020â“2026** | V10 1Ã— | **36.62 %** | 0.95 | 34.30 % | 1.07 | 17.5Ã—/yr | $82,228 |
| | V10 2Ã— | 35.18 % | 0.92 | 34.42 % | 1.02 | 17.5Ã—/yr | $152,620 |
| | SPY | 14.01 % | 0.75 | 33.72 % | 0.42 | â” | â” |
| | QQQ | 18.03 % | 0.79 | 35.12 % | 0.51 | â” | â” |
| | TQQQ B&H | 24.51 % | 0.67 | **81.66 %** | 0.30 | â” | â” |
| | **V9 (locked)** | 18.02 % | 1.06 | 15.89 % | 1.13 | 10.0Ã—/yr | $23,097 |

$250,000 start. V10 ends at $1.30 M (dev), $454 k (holdout), $2.14 M (full).
Margin interest is **$0.00** in every run â” gross never exceeds 1.0Ã—.

Cost drag of doubling every spread and fee: â’1.75 pp (dev), â’1.15 pp (holdout),
â’1.44 pp (full). Nothing breaks.

Against V9 the trade is explicit: **+18.6 pp of CAGR for +18.4 pp of drawdown**.

## 4. Year by year (1Ã— costs, full run)

| Year | V10 | SPY | QQQ | TQQQ B&H | V10 regime mix (sessions) |
|---|---|---|---|---|---|
| 2020 | **+79.88 %** | +17.24 % | +45.97 % | +100.13 % | RISK_OFF 40, CALM 74, ELEV 103, CHOP 36 |
| 2021 | **+74.13 %** | +30.51 % | +29.24 % | +91.35 % | CALM 185, ELEV 62, CHOP 5 |
| 2022 | **â’19.14 %** | â’18.65 % | â’33.22 % | â’79.68 % | RISK_OFF 238, ELEV 13 |
| 2023 | **+110.89 %** | +26.71 % | +55.91 % | +204.92 % | CALM 191, RISK_OFF 50, ELEV 9 |
| 2024 | **+64.65 %** | +25.59 % | +27.74 % | +66.72 % | CALM 202, ELEV 50 |
| 2025 | **+8.06 %** | +18.01 % | +21.01 % | +35.21 % | CALM 150, ELEV 26, RISK_OFF 74 |
| 2026 YTD | **â’1.43 %** | +7.44 % | +6.54 % | â’6.14 % | CALM 128, ELEV 66, RISK_OFF 29, CHOP 5 |

The 2022 line is the design working: â’19 % against TQQQ's â’80 %, in 238
risk-off sessions. The 2025 line is the design failing: 74 risk-off sessions
and 26 in QLD through a +35 % TQQQ year, mostly the April 2025 tariff crash.

## 5. Monte Carlo â” 10,000 paths

| Split | CAGR p5 / p50 / p95 | MaxDD p5 / p50 / p95 |
|---|---|---|
| Dev 1Ã— | 53.56 / 70.86 / 86.89 | 24.28 / 36.47 / 61.25 |
| Dev 2Ã— | 51.27 / 68.68 / 84.68 | 24.81 / 37.17 / 62.25 |
| Holdout 1Ã— | â’7.88 / 39.65 / 70.34 | 25.65 / 45.04 / 87.31 |
| Holdout 2Ã— | â’10.29 / 37.84 / 68.71 | 25.96 / 45.66 / 88.82 |
| Full 1Ã— | 30.65 / 49.55 / 60.87 | 28.59 / 42.77 / 74.54 |
| Full 2Ã— | 28.52 / 47.85 / 59.26 | 29.04 / 43.61 / 75.87 |

**Read the percentiles as dispersion, not as forecasts.** The shared
`_monte_carlo_paths` helper resamples closed-trade P&L and lays it onto daily
deltas that already contain those trades, which biases the level upward (p50
49.6 % against 36.6 % realised). The drawdown tail is the more useful output: a
1-in-20 path reaches a 74.5 % drawdown. That is a 3Ã— ETF being a 3Ã— ETF.

## 6. Where the drawdown comes from

Worst episode on the dev split: **â’32.67 %**, 2023-07-18 â’ 2023-10-26, recovered
by year end. Holding: TQQQ, regime CALM. QQQ fell ~10 % in that window; a 3Ã—
fund fell 33 %. No regime rule can help â” the SMA200 was never breached.

Full-period worst: â’34.30 %, in the 2026 window, same mechanism.

This is the real cost of the strategy and it is not a bug: the ladder only
protects against *trend* breaks, not against a fast 10 % pullback inside an
intact uptrend.

## 7. Ablation â” every rule earns its place (dev, 1Ã— / 2Ã—)

| Variant | 1Ã— CAGR | 1Ã— Sharpe | 1Ã— DD | 2Ã— CAGR |
|---|---|---|---|---|
| **Locked V10** | 51.31 | 1.23 | 32.67 | 49.56 |
| No vol ladder (TQQQ whenever trend OK) | 52.65 | 1.09 | **48.05** | 52.34 |
| No dual-SMA (dead-cross gate removed) | 49.56 | 1.19 | 34.36 | 47.70 |
| No re-entry confirmation | 46.35 | 1.14 | 33.35 | 44.44 |
| 2Ã— cap (QLD maximum) | 37.35 | 1.09 | 34.35 | 37.09 |
| 1Ã— cap (QQQ maximum) | 20.36 | 1.16 | 18.27 | 20.14 |

The volatility ladder buys back **15.4 pp of drawdown for 1.3 pp of CAGR** â” the
best trade in the design. The 3Ã— engine is worth 14 pp of CAGR over a 2Ã— cap.
Removing the re-entry confirmation costs 5 pp: that rule is load-bearing.

## 8. Experiment log (dev split only, 1Ã— unless stated)

Built in this order; every line is a real simulator run on real data.

1. **Baseline ladder** (confirm 3, no dual SMA, no re-entry confirm):
   40.29 % CAGR, Sharpe 1.01, **DD 48.0 %**, 2022 â’42.2 %. Fail: drawdown.
2. **+ dual SMA** (SMA50 > SMA200 gate): 43.11 / 1.07 / 39.73. 2022 improves
   to â’35.6 %. Direction right, still too deep.
3. **Grid over confirm Ã— re-entry confirm Ã— panic vol** (24 combos, Â§10):
   all 24 pass the 35 %/35 %/1.1 gate; surface is flat in `confirm_sessions`
   because the dead-cross gate fires first.
4. **Fast-SMA pullback de-risk tested and rejected**: 34.85 / 1.00 / 34.84.
   QQQ dips below its 50-day too often in a grinding bull (2021 drops from
   +74 % to +31 %) â” 41Ã— turnover for a worse result. Reverted.
5. **Dip re-entry tested and rejected**: 39.59 / 1.01 / 44.07 (with the
   whipsaw filter off). Kept in the code, off by default.
6. **TQQQ/UPRO blend tested and rejected**: 38.92 / 1.03 / 39.03. Adds
   correlation, not return.
7. **Locked**: dual SMA + confirm 5 + re-entry confirm 3 â’ 51.31 / 1.23 / 32.67.
8. **Holdout run once**, after locking: 22.91 / 0.68 / 34.29. Not tuned.
9. **Full run + 10k MC**: 36.62 / 0.95 / 34.30.

## 9. Verdict

**Does V10 hit 35 %+ CAGR out of sample? No.** Dev 51.3 %, full 36.6 %,
holdout **22.9 %**. The honest OOS expectation is in the low-to-mid twenties,
not the thirties. The full-sample 36.6 % is real arithmetic but it is carried by
2020 (+79.9 %), 2021 (+74.1 %) and 2023 (+110.9 %) â” the three years a 3Ã— Nasdaq
fund compounded hardest. Strip those and the engine returns roughly market
returns with triple the drawdown.

**What it does buy:** on the full sample it beats SPY by 22.6 pp, QQQ by 18.6 pp,
buy-and-hold TQQQ by 12.1 pp and V9 by 18.6 pp of CAGR â” while keeping the
worst drawdown to 34 % against TQQQ's 82 %. Risk-adjusted (Calmar 1.07) it is
better than any of them except V9, and V9 earns a third of the return.

**What it costs:** a 34 % peak-to-trough ride, a 74 % drawdown in the 5th
percentile MC path, 17.5Ã— annual turnover, and a demonstrated ability to lag a
simple 3Ã— fund badly for a whole year (2025: +8 % against +35 %) whenever the
regime filter whipsaws. It also carries a structural risk that the backtest
cannot show: a leveraged ETF held through a gap-down crash loses more than the
rule can exit in time.

**Honest summary:** V10 is a legitimate, tested, lookahead-free implementation
of a well-known idea, and its long-run numbers are excellent. Its out-of-sample
number is not 35 %; anyone quoting 36.6 % as the expectation is quoting 2020
and 2021 twice.

## 10. Parameter robustness (dev, 1Ã— / 2Ã—)

24-combination grid over `confirm_sessions` â {3,4,5,6}, `reentry_confirm` â
{2,3,4}, `panic_vol` â {0.45, 0.60}:

* **24 / 24 pass** all three dev gates (CAGR â¥ 35 %, MaxDD â¤ 35 %, Sharpe â¥ 1.1).
* 1Ã— CAGR range **48.0 â“ 52.9 %**, MaxDD **32.74 %** in every single combo.
* 2Ã— CAGR range **46.3 â“ 51.0 %**.
* `confirm_sessions` is inert between 3 and 6 because the dead-cross gate
  triggers first â” the locked value 5 is stated for clarity, not tuned.
* The one real choice is `reentry_confirm`: 2 is best (52.9 %), 3 is locked as
  the middle of 2â“4 rather than the peak, costing 1.4 pp for robustness.

## 11. Files

Active strategy:

* `trading/services/strategy_v10.py` â” regime ladder, pure decision function.
* `trading/services/v10_simulator.py` â” clock, broker, costs, metrics, feed.
* `trading/services/engine_v10.py` â” live dispatch host: replay, sizing, plan.
* `trading/services/execution_costs.py` â” shared cost model (was `v8_costs.py`).
* `trading/tests/test_strategy_v10.py` â” regime, accounting and upgrade tests.
* `trading/tests/test_engine_v10.py` â” live host and sole-strategy settings tests.

Research harnesses live in `tmp/` and are never committed: `v10_fetch.py`,
`v10_run16.py`, `v10_bugaudit.py`, `v10_11_experiments.py`, with the raw JSON
next to them.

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

* Monte Carlo levels are dispersion-only (see Â§5); drawdown percentiles are the
  usable part.
* Adjusted prices embed dividend reinvestment, which no live account gets
  exactly; the bias is small (BIL/SHY yield folded into price) and always
  flatters the cash sleeve slightly.
* Costs are a half-spread plus square-root impact from the shared `CostModel`,
  scaled Ã—2 for the pessimistic leg; they do not model borrow, hard-to-borrow
  or borrow fee on leveraged ETFs (irrelevant for long-only) and they do not
  model a halted or gapping market where the next open is far from the signal.
* One holdout, one run, no peeking. The 2025 shortfall was found *after* the
  holdout was opened and was deliberately not tuned away.

---

# 14. 16-Year Stress Test & Forensic Bug Audit (2026-11-29)

Frozen code, no parameter was touched. The 2010â“2019 decade and the 2024â“2026
holdout are reported exactly as the locked config produced them.

## 14.1 Data

Isolated cache `tmp/v10_etf_ohlcv_16y/`: `TQQQ`, `QLD`, `QQQ`, `SPY`, `BIL`,
2010-02-11 (TQQQ inception) â’ 2026-11-27, Yahoo adjusted OHLC
(`adjclose/close` scaling on O/H/L, adjusted close kept, volume unscaled).

| Check | Result |
|---|---|
| Rows per ticker | 4,225 each |
| Date sets identical to QQQ | 5 / 5 exact â” 0 missing, 0 extra, 0 duplicates |
| Single-day moves > 45 % | 0 in every ticker (no fake split cliffs) |
| OHLC / volume violations | 0 in every ticker (high â¥ max(o,c), low â¤ min(o,c)) |
| Largest real moves | TQQQ â’34.47 % and +35.24 %, QLD â’24.28 % / +23.49 % (2020-03-16, 2025-04-09) |
| BIL | never moves more than 0.08 % in a session (cash-like) |

Warmup: the 200-day SMA is fully populated at 2010-12-01 (202 QQQ sessions from
2010-02-11), so the OOS decade starts exactly where the data permits.

## 14.2 Untouched 10-year OOS â” 2010-12-01 â’ 2019-12-31

| Engine | CAGR | Sharpe | Sortino | MaxDD | Calmar | Turnover | Costs | $250k â’ |
|---|---|---|---|---|---|---|---|---|
| **V10 1Ã—** | **22.33 %** | 0.73 | 0.62 | **57.84 %** | 0.39 | 10.03Ã— | $41,612 | $1,554,176 |
| **V10 2Ã—** | **21.18 %** | 0.70 | 0.60 | 58.18 % | 0.36 | 10.01Ã— | $78,175 | $1,427,515 |
| SPY | 13.70 % | 0.97 | â” | 19.35 % | 0.71 | â” | â” | â” |
| QQQ | 17.77 % | 1.05 | â” | 22.80 % | 0.78 | â” | â” | â” |
| TQQQ B&H | 45.73 % | 1.00 | â” | 58.08 % | 0.79 | â” | â” | â” |

This is the decisive table. V10 beat QQQ by 4.6 pp of CAGR but with **2.5Ã— the
drawdown**, and it delivered **half of buy-and-hold TQQQ's return with the same
58 % peak-to-trough loss**. The trend filter did not buy crash protection in
this decade; it bought whipsaw.

Choppy-year detail (V10 1Ã— vs the underlying):

| Year | V10 | MaxDD in year | SPY | QQQ | TQQQ |
|---|---|---|---|---|---|
| 2011 | **â’24.45 %** | 37.63 % | +0.85 % | +1.89 % | â’12.02 % |
| 2015 | **â’22.29 %** | 43.83 % | +1.29 % | +9.77 % | +18.20 % |
| 2016 | **â’3.62 %** | 23.67 % | +13.59 % | +9.41 % | +18.63 % |
| 2018 | **+0.51 %** | 31.58 % | â’5.25 % | â’1.85 % | â’23.70 % |

2011 and 2015 are the honest failure modes: exiting five sessions *after* the
SMA200 break put the sell on 2015-08-24, the single worst open of the decade,
and re-entering three sessions after the reclaim bought back 25 % higher. In
both years the account lost money while the 3Ã— fund it was rotating into made
money.

## 14.3 Full 16 years â” 2010-12-01 â’ 2026-11-27

| Engine | CAGR | Sharpe | Sortino | MaxDD | Calmar | Vol | Turnover | Trades | Win | PF | Costs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **V10 1Ã—** | **28.32 %** | 0.83 | 0.70 | **57.84 %** | 0.49 | 40.1 % | 16.53Ã— | 127 | 52.8 % | 1.77 | $596,776 |
| **V10 2Ã—** | **26.75 %** | 0.80 | 0.67 | 58.18 % | 0.46 | 39.9 % | 16.43Ã— | 125 | 51.2 % | 1.73 | $1,013,092 |
| SPY | 13.89 % | 0.85 | â” | 33.72 % | 0.41 | â” | â” | â” | â” | â” | â” |
| QQQ | 18.00 % | 0.90 | â” | 35.12 % | 0.51 | â” | â” | â” | â” | â” | â” |
| TQQQ B&H | 36.56 % | 0.82 | â” | 81.66 % | 0.45 | â” | â” | â” | â” | â” | â” |

$250,000 â’ **$13,356,712** at 1Ã—, **$10,980,851** at 2Ã—. Doubling costs costs
1.57 pp of CAGR (2Ã— drag). Margin interest charged: **$0.00** in both legs, by
construction.

Against TQQQ buy-and-hold V10 trades 8.2 pp of CAGR for 23.8 pp of MaxDD and
wins Calmar (0.49 vs 0.45) while ending dead level on Sharpe (0.83 vs 0.82).
Against QQQ it has *lower* risk-adjusted return over the full span â” this is a
levered-beta engine with partial crash protection, not an alpha engine.

10,000-path Monte Carlo (full span, dispersion only â” see Â§5):

| Leg | CAGR p5 / p50 / p95 | MaxDD p5 / p50 / p95 |
|---|---|---|
| 1Ã— | 26.69 / 33.87 / 37.96 % | 48.60 / 66.01 / 97.83 % |
| 2Ã— | 24.85 / 32.26 / 36.40 % | 50.27 / 67.90 / 99.43 % |

The bootstrap median drawdown (66 %) is far worse than the realised 57.8 %: the
single historical path is a favourable sample of the strategy's own sequence
risk.

Year by year (V10 1Ã—, full 16-year run):

| Year | V10 | MaxDD | Sharpe | SPY | QQQ | TQQQ |
|---|---|---|---|---|---|---|
| 2010* | +3.32 % | 2.20 % | 2.73 | +4.46 % | +2.59 % | +7.95 % |
| 2011 | â’24.45 % | 37.63 % | â’0.56 | +0.85 % | +1.89 % | â’12.02 % |
| 2012 | +22.64 % | 31.80 % | 0.71 | +14.17 % | +15.89 % | +44.09 % |
| 2013 | +114.55 % | 17.22 % | 2.38 | +29.00 % | +32.43 % | +119.28 % |
| 2014 | +47.83 % | 23.27 % | 1.18 | +14.56 % | +20.12 % | +60.85 % |
| 2015 | â’22.29 % | 43.83 % | â’0.33 | +1.29 % | +9.77 % | +18.20 % |
| 2016 | â’3.62 % | 23.67 % | 0.01 | +13.59 % | +9.41 % | +18.63 % |
| 2017 | +112.23 % | 14.61 % | 2.67 | +20.78 % | +31.49 % | +112.91 % |
| 2018 | +0.51 % | 31.58 % | 0.24 | â’5.25 % | â’1.85 % | â’23.70 % |
| 2019 | +25.75 % | 29.04 % | 0.82 | +31.09 % | +38.41 % | +130.54 % |
| 2020 | +72.47 % | 30.51 % | 1.35 | +17.24 % | +45.97 % | +100.13 % |
| 2021 | +74.43 % | 25.95 % | 1.44 | +30.51 % | +29.24 % | +91.35 % |
| 2022 | â’19.11 % | 20.25 % | â’1.87 | â’18.65 % | â’33.22 % | â’79.68 % |
| 2023 | +112.08 % | 33.01 % | 1.99 | +26.71 % | +55.91 % | +204.92 % |
| 2024 | +64.95 % | 32.53 % | 1.28 | +25.59 % | +27.74 % | +66.72 % |
| 2025 | +7.68 % | 27.31 % | 0.39 | +18.01 % | +21.01 % | +35.21 % |
| 2026 YTD | â’2.34 % | 34.82 % | 0.20 | +7.44 % | +6.54 % | â’6.14 % |

\* 2010 is 19 sessions (from 2010-12-01). Worst realised drawdown of the whole
16 years: **â’57.84 %**, 2015-07-20 â’ 2016-06-27, 564 sessions underwater.

Regime attribution (sessions / PnL): CALM 2,629 / +$6.68M, ELEVATED 479 /
+$5.81M, RISK_OFF 867 / +$1.09M, CHOPPY 46 / â’$0.47M. The RISK_OFF sleeve is
genuinely additive over 16 years (+$1.09M) â” it simply does not pay for itself
in a V-shaped year.

## 14.4 Bugs found and fixed

Audited line-by-line against the 16-year run. Four genuine defects, all in
execution/accounting â” none in the decision ladder.

**Bug 1 â” sizing read the execution session's close (lookahead).**
`run()` called `_mark(session)` (close prices) before `_reconcile()`, which fills
at that session's *open*. Every target weight, trim quantity and `gross_cap` was
therefore computed from equity that already included the rest of the day's move.
Fixed by marking at the open before the reconcile (`_mark(session, at_open=True)`)
and re-marking at the close afterwards. Isolated effect on the 2020â“2026 window:
**+0.68 pp of phantom CAGR** (36.64 % â’ 35.96 %).
*Test:* `test_trim_uses_the_open_mark_not_the_execution_close` â” a trim executed
on a session that closes 60 % higher must be identical to one that closes flat;
on the old code it sold 130 shares where it should sell 329.

**Bug 2 â” share marks were quantised to cents.**
`_mark()` stored `_money(price)`, i.e. two decimals, on a split-adjusted series
that quotes at $0.30â“$1.00 in 2010â“2016. A $0.3669 TQQQ mark became $0.37 â” a
**0.85 % equity error** feeding sizing, trims and the reported curve. Fixed with
a micro-cent `_price()` helper: money is still rounded to cents at the cash
level, prices are not.
*Test:* `test_adjusted_marks_keep_sub_cent_precision`.

**Bug 3 â” the cent quoting tick invented slippage on cheap adjusted quotes.**
`CostModel.execution_price()` rounded the fill to `0.01`. On an adjusted $0.3669
quote that is ~136 bps of rounding *per fill*, dwarfing the 5 bps spread it was
meant to model: 2010â“2019 total costs were **$86,139 (34 % of starting capital)**
when the honest figure is **$41,612**. Fixed by adding an explicit `price_tick`
field to `CostModel` (**default unchanged at one cent**, so V8/V9 and live order
estimates are bit-identical) and quoting the adjusted backtest at a 1e-6 tick.
*Test:* `test_price_tick_controls_fill_rounding` â” 5 bps of modelled spread must
not become 85 bps of rounding.

**Bug 4 â” the worst-case fill bound was a hardcoded 0.4 %.**
`_reconcile()` sized buys with `price_bound = 1.004` while one cent on a $0.37
quote is 2.7 %. The cash cushion could be eaten, and it was: **101 sessions with
a debit cash balance**, worst **â’$993.39**, i.e. account gross above 1.0Ã— â” the
one invariant V10 claims. Fixed by deriving the bound from the cost model itself
(widest half-spread + full impact + one quoting tick) and by asserting
non-negative cash after *every* reconcile instead of only at the end.
*Tests:* `test_cash_stays_positive_on_a_sub_dollar_quote_with_a_cent_tick`,
`test_buy_fill_never_exceeds_the_cash_on_hand`.

Not bugs, confirmed clean: no future-bar reads anywhere in `V10Feed` (indicators
are cumulative up to `as_of`, ADV uses `index-1`), exact N-close â’ N+1-open fills
(`reference_price` equals that session's open in all 253 trades), no same-day
flip on one ticker, no wash trades while a target is unchanged, warmup frames
report `ready=False` and sit in BIL, and a missing bar skips the trade rather
than fabricating a price. After the fixes an independent recomputation of equity
from open prices matches the simulator's own equity to the cent on
**4,021 / 4,021 reconciles** (max gap 0.000 %), with **0** cash and **0** gross
breaches.

## 14.5 Before vs after (all figures 1Ã— / 2Ã—)

| Window | Pre-audit CAGR | Post-fix CAGR | Pre MaxDD | Post MaxDD | Pre costs | Post costs |
|---|---|---|---|---|---|---|
| 2010â“2019 OOS | 22.18 / 21.18 % | **22.33 / 21.18 %** | 58.30 / 58.77 % | **57.84 / 58.18 %** | $86,139 / $111,670 | **$41,612 / $78,175** |
| 2010â“2026 full | 28.50 / 27.19 % | **28.32 / 26.75 %** | 58.30 / 58.77 % | **57.84 / 58.18 %** | $661,939 / $1,082,608 | **$596,776 / $1,013,092** |
| 2020â“2023 dev | 51.31 / 49.56 % | **50.35 / 48.37 %** | 32.67 / 32.70 % | **33.01 / 32.94 %** | â” | â” |
| 2024â“2026 holdout | 22.91 / 21.76 % | **22.58 / 21.34 %** | 34.29 / 34.39 % | **35.05 / 35.00 %** | â” | â” |
| 2020â“2026 full | 36.62 / 35.18 % | **35.96 / 34.37 %** | 34.30 / 34.42 % | **35.05 / 35.01 %** | â” | â” |

The fixes are not flattering: the 2010s improve (cheap-quote slippage was pure
fiction) while 2020â“2026 gets *worse* by ~0.7 pp, because that is what removing
a beneficial lookahead does. The 35 %+ full-period claim survives at 1Ã—
(35.96 %) and dies at 2Ã— (34.37 %).

## 14.6 Whipsaw diagnostics (report only â” nothing tuned)

Over 4,022 sessions: **122 regime changes**, of which **84 are vol-ladder-only**
flips between CALM / ELEVATED / CHOPPY with the trend intact. `vol20` sits within
Â±2 pp of the 20 % threshold on **12.8 %** of all sessions and within Â±2 pp of the
32 % threshold on **4.1 %**. **23 ladder round-trips revert within five
sessions**, and those windows own **92 of 253 trades and 43.8 % of all traded
notional**.

Concrete: 2016-01-04 â’ 01-07 churned TQQQ â’ QLD â’ TQQQ â’ BIL in four sessions;
2011-03-22 â’ 03-23 sold TQQQ for QLD and bought TQQQ back the next day. Each
round trip pays two spreads plus impact, and with a 3Ã— fund the move between the
two fills is often larger than the spread. Roughly two fifths of the strategy's
turnover is threshold chatter, not trend following. A hysteresis band or a
minimum dwell time would remove it â” that is a *new hypothesis for a new
strategy*, not a fix, and it was deliberately not applied to frozen V10.

## 14.7 Does V10 survive 16 years? Honest verdict

**It survives, but not as advertised.**

* It never blew up, never borrowed, never exceeded 1.0Ã— gross, and compounded
  $250k into $13.4M at 1Ã— costs â” 28.3 % CAGR over 16 years on real dividends,
  1Ã— and 2Ã— costs and a 10k-path bootstrap.
* It beat QQQ by 10.3 pp of CAGR and SPY by 14.4 pp.
* It beat buy-and-hold TQQQ on Calmar (0.49 vs 0.45) with 23.8 pp less drawdown.
* **It does not earn 35 %.** Not out of sample in 2010â“2019 (22.3 %), not in
  2024â“2026 (22.6 %), and not at 2Ã— costs over the full span (26.8 %).
* Its worst drawdown is **â’57.8 %**, not the â’34 % the 2020â“2026 window showed.
  A 58 % loss is beyond what most mandates tolerate, and the bootstrap median is
  66 %.
* Its crash protection is real but narrow: it saved the account in 2022
  (â’19.1 % vs TQQQ â’79.7 %) and cost it dearly in 2011, 2015 and 2016, when the
  5-session exit and 3-session re-entry sold the low and bought the recovery.

V10 as frozen is a defensible levered-beta rotation with genuine bear-market
protection and a fat left tail. It is not a 35 % CAGR machine, and no accounting
fix changes that â” the four bugs above were worth about one percentage point and
all of them moved the numbers in the *favourable* direction, so fixing them
lowered the headline rather than rescuing it.

Harnesses (not committed â” `tmp/` is untracked): `v10_fetch16.py` (16-year
ingest), `v10_run16.py` (split runner with optional curve/trade dump),
`tmp_v10_stats.py` (shared cost model and stats), `v10_dq16.py` (data quality),
`v10_audit.py` (reconcile-by-reconcile forensic audit + whipsaw attribution),
`v10_inspect16.py` (yearly/drawdown inspection). Results:
`tmp/v10_oos10_fix.json`, `tmp/v10_full16_fix.json`, plus the pre-fix
`tmp/v10_oos10.json`, `tmp/v10_full16.json` for the Â§14.5 deltas.

Reproduce:

```bash
python tmp/v10_fetch16.py
python tmp/v10_dq16.py
V10_ARGS="oos10 1.0,2.0 oos10_fix"   V10_DUMP=1 python manage.py shell -c "$(cat tmp/v10_run16.py)"
V10_ARGS="full16 1.0,2.0 full16_fix" V10_DUMP=1 V10_MC=10000 python manage.py shell -c "$(cat tmp/v10_run16.py)"
python manage.py shell -c "$(cat tmp/v10_audit.py)"
```
---

# 15. V10.1 â” Upgrade Audit (2026-11-29)

One continuous autonomous run: three candidate upgrades, each ablated alone,
each swept across a neighbouring parameter plateau, everything compared at 1Ã—
and 2Ã— costs. Exactly one mechanism survived; the default config carries that
mechanism and nothing else.

## 15.1 Protocol and the gates that were applied

Data: `GLD` and `TLT` were added to the existing 16-year cache
(`tmp/v10_etf_ohlcv_16y/`) with the same fetch, scaling and integrity checks as
Â§14.1 â” 4,225 rows each, date sets identical to QQQ, zero missing/extra/dupe
bars, zero |move| > 45 %, zero OHLC/volume violations. Nothing in `tmp/` is
staged in Git.

Every candidate was measured on 2010-12-01 â’ 2019-12-31, 2020-01-01 â’
2026-11-27 and 2010-12-01 â’ 2026-11-27 at 1Ã— and 2Ã— costs, against the locked
baseline (`28.32 % / 26.75 %` CAGR, `57.84 % / 58.18 %` MaxDD, `16.53Ã— /
16.43Ã—` turnover over the full span). A candidate is kept only if it clears all
of:

| Gate | Requirement |
|---|---|
| G1 | Full-period CAGR beats the baseline at **both** 1Ã— and 2Ã— costs |
| G2 | Full-period MaxDD no worse than baseline + 2.0 pp |
| G3 | Full-period Sharpe no worse than baseline â’ 0.02 |
| G4 | Plateau: the improvement has the same sign on at least 2 of 3 neighbouring parameter values |
| G5 | No window loses CAGR at 2Ã— costs (cross-window sign stability) |

G5 is the guard against exactly the thing this mission forbids: a rule that
wins on the aggregate by being fitted to the 2015 or 2024 hole we already know
about. A parameter is never locked at its grid maximum; where a plateau exists,
the middle value is locked.

## 15.2 Locked baseline (re-measured, no overrides)

| Window | Leg | CAGR | Sharpe | Sortino | MaxDD | Calmar | Turnover | Costs |
|---|---|---|---|---|---|---|---|---|
| 2010â“2019 | 1Ã— | 22.33 % | 0.73 | 0.62 | 57.84 % | 0.39 | 10.03Ã— | $41,612 |
| 2010â“2019 | 2Ã— | 21.18 % | 0.70 | 0.60 | 58.18 % | 0.36 | 10.01Ã— | $78,175 |
| 2020â“2026 | 1Ã— | 35.96 % | 0.93 | 0.79 | 35.05 % | 1.03 | 17.57Ã— | $79,046 |
| 2020â“2026 | 2Ã— | 34.37 % | 0.91 | 0.76 | 35.01 % | 0.98 | 17.52Ã— | $148,135 |
| 2010â“2026 | 1Ã— | 28.32 % | 0.83 | 0.70 | 57.84 % | 0.49 | 16.53Ã— | $596,776 |
| 2010â“2026 | 2Ã— | 26.75 % | 0.80 | 0.67 | 58.18 % | 0.46 | 16.43Ã— | $1,013,092 |

## 15.3 Upgrade A â” volatility-ladder hysteresis: REJECTED

`vol_band` widens both ladder thresholds: the rung only steps *up* once vol20
clears the line by the band, and only steps *down* once it falls short of it.

Full 16 years, 1Ã— / 2Ã—:

| `vol_band` | CAGR 1Ã— | CAGR 2Ã— | MaxDD 1Ã— / 2Ã— | Turnover 1Ã— | Costs 1Ã— |
|---|---|---|---|---|---|
| 0 (locked) | 28.32 % | 26.75 % | 57.84 / 58.18 % | 16.53Ã— | $596,776 |
| 1 pp | 27.49 % | 26.46 % | 58.46 / 58.69 % | 13.25Ã— | $432,365 |
| 2 pp | 28.11 % | 27.05 % | 58.46 / 58.69 % | 9.69Ã— | $339,771 |
| **3 pp** | **28.44 %** | **27.58 %** | 58.56 / 58.85 % | 6.80Ã— | $258,258 |
| 4 pp | 27.67 % | 26.86 % | 58.56 / 58.85 % | 6.39Ã— | $207,192 |
| 5 pp | 27.69 % | 26.94 % | 58.56 / 58.85 % | 5.88Ã— | $194,759 |
| 10 pp | 27.47 % | 26.80 % | 55.34 / 55.68 % | 4.96Ã— | $157,857 |

Turnover falls monotonically with the band â” 16.5Ã— â’ 5.0Ã— â” and that part is
real and robust: **the ladder chatter costs roughly $340k at 1Ã— and $415k at 2Ã—
over 16 years**. But the CAGR response is a hump with its maximum at exactly
3 pp: 2 pp (28.11 %) and 4 pp (27.67 %) are both *below* the locked baseline,
and 1 pp is clearly worse. That is the textbook "only one exact number works"
pattern â” G4 fails, and 3 pp is also the grid maximum, so locking it would be
curve-fitting a threshold to the 2019â“2021 vol path. MaxDD is slightly worse at
every band that helps.

**Verdict: reject.** `vol_band` stays 0.0. The honest takeaway is a cost
diagnostic, not a CAGR upgrade: the ladder's own whipsaw is the single largest
addressable cost in V10, and buying the saving requires a rule that is not
identifiable from this data.

## 15.4 Upgrade B1 â” SMA200 downside buffer: NO-OP

`exit_buffer` requires a close below `SMA200 Ã— (1 â’ buffer)` before the
risk-off counter advances. 1 %, 2 % and 3 % all reproduce the baseline **to the
dollar**, in all three windows, at both cost legs (28.32 / 26.75 %).

The reason is structural and worth recording: the `SMA50 < SMA200` dead cross
always fires before five consecutive closes below the SMA200, so the confirmed-
below counter never decides a single exit in 16 years. Widening the SMA200 line
changes nothing; the dead cross owns the exit. (An earlier coupled version of
this test also lowered the re-entry bar as a side effect and did move the
numbers â” that is B2's mechanism leaking into B1, and the two were decoupled
before any conclusion was drawn.)

**Verdict: reject as a no-op.** `exit_buffer` stays 0.0 (the switch is kept in
the config only so this ablation reproduces).

## 15.5 Upgrade B2 â” re-entry clearance band: KEPT at 1.25 %

A reclaim now has to clear the SMA200 by `reentry_buffer` for the three
consecutive sessions that re-arm risk. Full 16 years, 1Ã— / 2Ã—:

| `reentry_buffer` | CAGR 1Ã— | CAGR 2Ã— | MaxDD 1Ã— / 2Ã— | Sharpe 1Ã— | Turnover 1Ã— |
|---|---|---|---|---|---|
| 0 (locked) | 28.32 % | 26.75 % | 57.84 / 58.18 % | 0.83 | 16.53Ã— |
| 0.5 % | 29.86 % | 28.62 % | 53.25 / 53.46 % | 0.86 | 16.42Ã— |
| 1.0 % | 34.57 % | 32.68 % | 38.39 / 38.94 % | 0.97 | 16.33Ã— |
| **1.25 % (locked)** | **32.46 %** | **31.59 %** | **37.95 / 38.35 %** | **0.93** | **16.91Ã—** |
| 1.5 % | 31.46 % | 30.17 % | 36.58 / 36.99 % | 0.90 | 16.94Ã— |
| 2.0 % | 29.55 % | 27.95 % | 41.73 / 41.95 % | 0.87 | 17.52Ã— |
| 3.0 % | 22.71 % | 20.95 % | 53.59 / 55.91 % | 0.73 | 20.06Ã— |

Five of six tested values beat the baseline at both cost legs, with MaxDD lower
in every one of them: a genuine sign plateau from 0.5 % to 2.0 %. Above 2 % the
rule starts missing real recoveries and collapses (3 % â’ 22.71 %).

The *magnitude* peaks at exactly 1.0 %, and 1.0 % is **not** what got locked.
Following the same rule that produced `reentry_confirm = 3` (middle of the
plateau, not the peak), the locked value is **1.25 %**, the centre of the
positive range. It is also locally flat: 1.25 % and 1.5 % produce identical
2020â“2026 results (37.90 % / 36.23 %), which is what plateau stability looks
like; the 1.0 % peak buys a further 2.1 pp of full-period CAGR that its
neighbours do not confirm.

Mechanism, stated before the numbers were read: a reclaim that is still inside
~1 % of the SMA200 is inside one ordinary day's noise, and those are precisely
the reclaims that fail within a week. Requiring clearance filters them without
changing anything about the exit or the bear-market protection.

**Verdict: keep the mechanism at 1.25 %.** It does not change risk: margin
interest is $0.00, max gross seen 0.9978Ã—, zero decision errors, and the
per-session cash assertion never fires.

## 15.6 Upgrade C â” defensive RISK_OFF sleeve: REJECTED

`risk_off_asset` = `GLD` or `TLT` while that fund is above its own SMA200,
falling back to BIL otherwise. Full 16 years, 1Ã— / 2Ã—:

| Sleeve | CAGR 1Ã— | CAGR 2Ã— | MaxDD 1Ã— / 2Ã— | Turnover 1Ã— | Costs 1Ã— |
|---|---|---|---|---|---|
| BIL (locked) | 28.32 % | 26.75 % | 57.84 / 58.18 % | 16.53Ã— | $596,776 |
| GLD + trend | 29.17 % | 27.09 % | 55.88 / 56.67 % | 21.58Ã— | $779,222 |
| TLT + trend | 28.54 % | 26.81 % | 58.15 / 59.29 % | 19.47Ã— | $743,419 |
| GLD, trend switch off (control) | 28.32 % | 26.75 % | 57.84 / 58.18 % | 16.53Ã— | $596,776 |

The control is exact, so the trend switch is what does the work. On the
aggregate GLD clears G1â“G4 (+0.85 pp at 1Ã—, +0.34 pp at 2Ã—, MaxDD â’2 pp), but it
fails G5 outright: **2010â“2019 loses 0.56 pp at 1Ã— and 1.05 pp at 2Ã—**, while
2020â“2026 gains 2.7 pp. That is a bet on the post-2020 gold bull dressed as a
defensive rule, and it costs +31 % turnover and +31 % in fees to make it. TLT is
flat-to-negative with a *worse* drawdown.

**Verdict: reject.** `risk_off_asset` stays `BIL`; the sleeve does not earn its
turnover.

## 15.7 Combined candidates (deliberately not adopted)

| Combination | CAGR 1Ã— / 2Ã— | MaxDD 1Ã— / 2Ã— | Turnover 1Ã— |
|---|---|---|---|
| B2 1.0 % + GLD (B2aC1) | 35.13 / 32.99 % | 38.22 / 38.97 % | 21.61Ã— |
| A 3 pp + B2 1.0 % (A3B2a) | 34.06 / 33.56 % | 40.86 / 41.37 % | 6.87Ã— |
| A 3 pp + B2 1.0 % + GLD (A3B2aC1) | 34.88 / 34.07 % | 40.69 / 41.41 % | 12.20Ã— |

The only configurations that approach 35 % over 16 years are built from
components that already failed their own plateau or cross-window test â” A's 3 pp
peak band and C's window-flipping GLD sleeve. Stacking two rejected peaks until
the aggregate number looks good is precisely the curve fitting this protocol
exists to prevent, so none of them was adopted. V10.1 carries B2 only.

## 15.8 V10.1 â” what it is, and its numbers

**V10.1 = locked V10 + `reentry_buffer = 0.0125`.** Nothing else changed:
`vol_band` 0.0, `exit_buffer` 0.0, `risk_off_asset` BIL, `risk_off_trend`
false, every original threshold untouched.

| Window | Leg | CAGR | Sharpe | Sortino | MaxDD | Calmar | Turnover | Costs |
|---|---|---|---|---|---|---|---|---|
| 2010â“2019 | 1Ã— | 28.76 % | 0.89 | 0.77 | 37.95 % | 0.76 | 8.41Ã— | $49,996 |
| 2010â“2019 | 2Ã— | 27.63 % | 0.87 | 0.75 | 38.35 % | 0.72 | 8.40Ã— | $93,966 |
| 2020â“2026 | 1Ã— | 37.90 % | 0.98 | 0.81 | 33.35 % | 1.14 | 18.25Ã— | $80,830 |
| 2020â“2026 | 2Ã— | 36.23 % | 0.95 | 0.78 | 33.48 % | 1.08 | 18.19Ã— | $151,252 |
| 2010â“2026 | 1Ã— | **32.46 %** | 0.93 | 0.79 | **37.95 %** | 0.86 | 16.91Ã— | $941,724 |
| 2010â“2026 | 2Ã— | **31.59 %** | 0.91 | 0.77 | 38.35 % | 0.82 | 16.81Ã— | $1,679,596 |

$250,000 â’ **$22,167,702** (1Ã—) / **$19,959,784** (2Ã—); 125 / 124 closed trades,
win rate 56.8 % / 56.5 %, profit factor 1.96 / 1.95, margin interest $0.00.

Versus the locked baseline over the full span: **+4.14 pp of CAGR at 1Ã—, +4.84 pp
at 2Ã—, MaxDD â’19.9 / â’19.8 pp, Calmar 0.49 â’ 0.86, Sharpe 0.83 â’ 0.93** â” and
the improvement holds in both halves independently (+6.4 pp in 2010â“2019,
+1.9 pp in 2020â“2026).

Year by year (V10.1 1Ã—, full 16-year run):

| Year | V10.1 | V10 | Î” | SPY | QQQ | TQQQ |
|---|---|---|---|---|---|---|
| 2010* | +3.32 % | +3.32 % | 0.0 | +4.46 % | +2.59 % | +7.95 % |
| 2011 | â’12.65 % | â’24.45 % | +11.8 | +0.85 % | +1.89 % | â’12.02 % |
| 2012 | +41.90 % | +22.64 % | +19.3 | +14.17 % | +15.89 % | +44.09 % |
| 2013 | +95.95 % | +114.55 % | â’18.6 | +29.00 % | +32.43 % | +119.28 % |
| 2014 | +19.19 % | +47.83 % | â’28.6 | +14.56 % | +20.12 % | +60.85 % |
| 2015 | +3.79 % | â’22.29 % | +26.1 | +1.29 % | +9.77 % | +18.20 % |
| 2016 | +10.44 % | â’3.62 % | +14.1 | +13.59 % | +9.41 % | +18.63 % |
| 2017 | +112.23 % | +112.23 % | 0.0 | +20.78 % | +31.49 % | +112.91 % |
| 2018 | +8.34 % | +0.51 % | +7.8 | â’5.25 % | â’1.85 % | â’23.70 % |
| 2019 | +23.15 % | +25.75 % | â’2.6 | +31.09 % | +38.41 % | +130.54 % |
| 2020 | +69.77 % | +72.47 % | â’2.7 | +17.24 % | +45.97 % | +100.13 % |
| 2021 | +74.37 % | +74.43 % | â’0.1 | +30.51 % | +29.24 % | +91.35 % |
| 2022 | â’14.48 % | â’19.11 % | +4.6 | â’18.65 % | â’33.22 % | â’79.68 % |
| 2023 | +97.15 % | +112.08 % | â’14.9 | +26.71 % | +55.91 % | +204.92 % |
| 2024 | +51.31 % | +64.95 % | â’13.6 | +25.59 % | +27.74 % | +66.72 % |
| 2025 | +11.57 % | +7.68 % | +3.9 | +18.01 % | +21.01 % | +35.21 % |
| 2026 YTD | +10.31 % | â’2.34 % | +12.7 | +7.44 % | +6.54 % | â’6.14 % |

\* 19 sessions. Worst drawdown moved from 2015-07â’2016-06 (the old â’57.8 %) to
**2018-08-29 â’ 2019-10-02** (â’37.95 %), so the gain is not a single-episode
artifact: the rule changes the shape of the whole path, not just the 2015 hole.
2022 protection is preserved and improved: â’14.48 % versus TQQQ â’79.68 %.

## 15.9 Verdict

**V10.1 gets materially closer to 35 % but does not reach it.** Full-period
32.46 % at 1Ã— and 31.59 % at 2Ã—; 37.90 % / 36.23 % in the 2020â“2026 window, and
28.76 % / 27.63 % in the 2010â“2019 decade. It clears 35 % only in the modern
window.

What it really buys is not return but shape: **the drawdown goes from 57.8 % to
38.0 % while CAGR rises 4.1 pp** â” Calmar nearly doubles (0.49 â’ 0.86) and the
strategy stops losing money in the whipsaw years (2011, 2015, 2016) that were
V10's worst behaviour. The price is paid in clean bull years: â’28.6 pp in 2014,
â’14.9 pp in 2023, â’13.6 pp in 2024, because waiting for a 1.25 % clearance
means occasionally buying the recovery a little higher.

Two of the three requested upgrades were rejected and one mechanism was kept:

* **A (hysteresis)** â” real cost saving, no identifiable CAGR rule; the response
  peaks at exactly one band width. Rejected.
* **B1 (exit buffer)** â” a literal no-op: the dead cross always fires first.
  Rejected, and recorded so nobody re-tests it.
* **B2 (re-entry clearance)** â” kept, at the plateau centre rather than the
  peak. This is the only change in the default config.
* **C (GLD/TLT sleeve)** â” wins on the aggregate, loses in 2010â“2019, costs 31 %
  more turnover. Rejected.

Every configuration that crests 35 % over 16 years requires the rejected peak
parameters; 34.88 % is available only by stacking two of them. The defensible
number is **32.5 % / 31.6 % with a 38 % drawdown**, and it is honestly
in-sample: the whole 2010â“2026 span has been seen, so 1.25 % is a plateau-centre
choice, not an out-of-sample confirmation. The clean next test is a different
universe (the same rule on SPY/SSO or a single 2Ã— fund) â” that is a new
experiment, not more tuning here.

Reproduce:

```bash
python tmp/v10_fetch_defensive.py                       # GLD, TLT into the 16y cache
V10_SET="base,A1,A2,A3,A4,A5,A6"          python manage.py shell -c "$(cat tmp/v10_11_experiments.py)"
V10_SET="B1a,B1b,B1c,B2d,B2a,B2f,B2e,B2b,B2c" python manage.py shell -c "$(cat tmp/v10_11_experiments.py)"
V10_SET="C1,C2,C3"                        python manage.py shell -c "$(cat tmp/v10_11_experiments.py)"
V10_SET="A3B2a,B2aC1,A3B2aC1"             python manage.py shell -c "$(cat tmp/v10_11_experiments.py)"
```

Raw results: `tmp/v10_11_results.json`, `tmp/v10_final_{oos10,recent,full16}.json`.
## 16. Code, math and state-machine audit (V10.1)

A second audit pass, run after Â§15, looking only for implementation defects â”
not for a better strategy. Every rule, threshold and `reentry_buffer = 0.0125`
is unchanged; the question was whether the code computes what Â§1 and Â§15 say it
computes.

### 16.1 Method

`tmp/v10_bugaudit.py` re-derives everything from the CSVs with plain Python
loops (no shared code with `v10_simulator.py`) and compares against the
simulator's own 16-year run:

| # | Check | Result |
|---|---|---|
| A | `SMA50` / `SMA200` / `vol20` / `vol60` / `high252` at 9 probe indices on QQQ and TQQQ vs brute-force means and population std of log returns Ã— â252 | exact (â¤1e-9) |
| A | window lengths: `vol20[19]` NaN and `vol20[20]` finite; `sma_slow[198]` NaN and `sma_slow[199]` finite | correct, no off-by-one |
| B | lookahead: re-fitting the series truncated at 4 cut points reproduces `sma_fast`, `sma_slow`, `vol20`, `vol60`, `rsi2`, `high252` at the cut | identical |
| C | state machine: an independent re-implementation of Â§1's ladder (below/above counters, `reentry_confirm`, dead cross, panic, ladder rungs) labels all **4,021** sessions of the full run | 0 mismatches |
| D | ledger: cash rebuilt from every fill and fee vs reported cash; every closed trade's PnL recomputed FIFO-average from the raw fills | **0.00** drift; PnL 21,871,855.91 vs 21,871,855.94 |
| E | per-session invariants over 4,022 sessions: `equity == cash + long_value`, `cash â¥ 0`, `gross â¤ 1.0` | all hold |
| F | CAGR, Sharpe and MaxDD recomputed from the equity curve | 32.46 % / 0.93 / 37.95 % â” match to the printed digit |
| G | every one of the 255 fills sits inside its own session's high/low and has a bar | all pass |

The 351 exactly-flat equity sessions in (F) are the cash proxy, not a stale
mark: BIL's adjusted close is unchanged on 1,653 of its 4,225 sessions, and a
BIL book marks exactly flat on those days.

The 3-cent gap in (D) is the micro-cent rounding of the blended `entry_price`
(6 dp) accumulated over 255 fills on a $22 M book; it does not touch cash, which
reconciles exactly. Left alone deliberately â” "fixing" it would rewrite the
realised-PnL line of every closed trade for a sub-cent effect.

### 16.2 The one defect found and fixed

**Consecutive-session counters were frozen, not reset, across an unevaluable
session.** When a session had no frame (`frame is None`, or `frame.ready` false
â” a hole in the regime series, or history below `min_history`),
`generate_v10_decision` returned cash but carried `below_count` and
`above_count` over unchanged. Those counters are documented as counting
*consecutive* closes, so a session that could not be evaluated breaks the chain
and must reset them.

Impact of the freeze was in the unsafe direction on re-entry: two pre-gap
reclaims plus one fresh reclaim reached `reentry_confirm = 3` and bought the
full 3Ã— TQQQ book on a single verified session. Measured on the same state
(`above_count = 2`, one clear reclaim):

| | `above_count` | regime |
|---|---|---|
| old (frozen counters) | 3 | **CALM â” 100 % TQQQ** |
| fixed (counters reset) | 1 | RISK_OFF, `reentry_confirm` |

Fix: both counters reset in the not-ready branch (`strategy_v10.py`), with
`regime`, `ladder` and the (inert) cooldown clock left as they were. Four
regression tests in `V10DataGapTests` pin it: reset on `frame is None`, reset on
`ready=False`, one reclaim after a gap does **not** re-enter, three still do.

**Metric impact: exactly zero.** The 16-year cache has identical session
calendars for all seven funds and no frame is ever missing inside a run
(`decision_errors = 0` in every leg), so the branch is never taken. All six
stress legs below are bit-identical â” CAGR, MaxDD, Sharpe, final equity, trade
count â” to the Â§15.8 numbers. This is a latent correctness fix, not a
performance change, and it is reported that way.

### 16.3 Stress test after the fix

Same cache, same frozen config, both cost legs, no overrides
(`frozen_cfg=True` on every run):

| Window | Costs | CAGR | Sharpe | MaxDD | Calmar | PF | Trades | Turnover | Final | Costs paid |
|---|---|---|---|---|---|---|---|---|---|---|
| 2010-12-01 â’ 2019-12-31 | 1Ã— | 28.76 % | 0.89 | 37.95 % | 0.76 | 2.99 | 47 | 8.41Ã— | $2,473,565 | $49,996 |
| 2010-12-01 â’ 2019-12-31 | 2Ã— | 27.63 % | 0.87 | 38.35 % | 0.72 | 2.89 | 47 | 8.40Ã— | $2,283,910 | $93,966 |
| 2020-01-01 â’ 2026-11-27 | 1Ã— | 37.90 % | 0.98 | 33.35 % | 1.14 | 1.91 | 71 | 18.25Ã— | $2,284,906 | $80,830 |
| 2020-01-01 â’ 2026-11-27 | 2Ã— | 36.23 % | 0.95 | 33.48 % | 1.08 | 1.88 | 71 | 18.19Ã— | $2,100,747 | $151,252 |
| 2010-12-01 â’ 2026-11-27 | 1Ã— | 32.46 % | 0.93 | 37.95 % | 0.86 | 1.96 | 125 | 16.91Ã— | $22,167,702 | $941,724 |
| 2010-12-01 â’ 2026-11-27 | 2Ã— | 31.59 % | 0.91 | 38.35 % | 0.82 | 1.95 | 124 | 16.81Ã— | $19,959,784 | $1,679,596 |

Benchmarks over the full span, for scale (1Ã— or 2Ã— makes no difference to them):

| | CAGR | Sharpe | MaxDD |
|---|---|---|---|
| SPY buy & hold | 13.89 % | 0.85 | 33.72 % |
| QQQ buy & hold | 18.00 % | 0.90 | 35.12 % |
| TQQQ buy & hold | 36.56 % | 0.82 | 81.66 % |

So V10.1 in the full window still gives up **4.1 pp of CAGR to TQQQ buy &
hold** and buys a **43.7 pp smaller drawdown** (38.0 % vs 81.7 %) for it â”
Sharpe 0.93 vs 0.82, Calmar 0.86 vs 0.45. In 2020â“2026 it beats TQQQ outright
(37.90 % vs 24.51 %, DD 33.35 % vs 81.66 %); in 2010â“2019 it does not
(28.76 % vs 45.73 %), which is the honest weak spot and has not changed.

Every leg: `margin_interest = $0.00`, `max_gross = 0.9978 / 0.9966 / 0.9961 /
0.9939`, `decision_errors = 0`, no debit-cash assertion raised.

### 16.4 Gates

* `python manage.py check` â’ exit 0, no issues.
* `python manage.py test trading.tests -v 1` â’ **70 tests, OK** (66 + the 4 new
  gap tests).

### 16.5 Reproduce

```bash
python manage.py shell -c "$(cat tmp/v10_bugaudit.py)"    # A-G audit, 0 failures
V10_ARGS="full16 1.0,2.0 recheck_full16" python manage.py shell -c "$(cat tmp/v10_run16.py)"
V10_ARGS="oos10 1.0,2.0 recheck_oos10"   python manage.py shell -c "$(cat tmp/v10_run16.py)"
V10_ARGS="recent 1.0,2.0 recheck_recent" python manage.py shell -c "$(cat tmp/v10_run16.py)"
```

Raw output: `tmp/v10_recheck_{oos10,recent,full16}.json`.
## 17. Cutover â” V10.1 is now the only strategy

Everything the system can trade is in Â§1. The strategies this scorecard was
measured against have been deleted rather than left dormant, and the live
dispatch that used to run V7 now runs V10.1.

### 17.1 Removed

| Removed | What it was |
|---|---|
| `services/strategy_v7.py` | V7 Titan engine: RHI gating, Mansfield RS, 25 slots, pyramid ratchets |
| `services/strategy_v5.py` | V5 macro-regime momentum engine + advanced-order bracket entries |
| `services/strategy_v8.py`, `v8_data.py`, `v8_simulator.py`, `test_fixtures_v8.py`, `v8_coverage_probe.py` | V8 portfolio-construction strategy, its data loader, simulator and probe |
| `services/strategy_v9.py`, `v9_simulator.py` | V9 strategy and simulator |
| `services/short_strategy.py` | Short Alpha engine (bear breakdown / short book) |
| `services/strategy_engine.py`, `signal_generator.py` | legacy `MomentumTradingStrategy` and its rank-weighting helper |
| `services/historical_simulator.py` | the V5/V7 walk-forward simulator behind the Time Machine |
| `services/walk_forward_backtester.py` | unreferenced legacy walk-forward backtester |
| `commands/v7_backtest.py`, `backtest.py`, `v8_backtest.py`, `v8_shadow_run.py`, `v8_data_sync.py`, `v8_coverage_probe.py`, `research_ingest.py`, `execute_rebalance.py` | every strategy-specific / V8-research command |
| `services/research_models.py`, `research_loader.py`, `migrations/0015_add_research_models.py` | V8 research tables and loader |
| `tests/test_parity_v8.py`, `test_shadow_run_v8.py`, `test_research_loader_v8.py`, `test_strategy_v9.py`, `tests_strategy_v5/6/7/8.py`, `tests_v7_*`, `tests_e2e_v7_titan.py`, `tests_v8_simulator.py`, `tests_walk_forward_backtester.py`, `tests_adversarial.py`, `tests.py` | strategy and simulator test suites for the removed engines |
| `docs/strategy_v7_*` (2), `docs/strategy_v8_gate_scorecard.md`, `docs/strategy_v9_scorecard.md`, `strategy-v8-spec.md` | specifications and scorecards for the removed strategies |
| `templates/trading/how_it_works_v7.html` | the V7 specification page |

`STRATEGY_CHOICES` is now `[("v10", "Strategy V10.1 (Leveraged ETF Rotation)")]`,
the field default is `v10`, and migration `0015_v10_sole_strategy` rewrites any
stored legacy value to `v10` before altering the field.

### 17.2 How V10.1 replaced V7

`trading/services/engine_v10.py` is the new live host. It:

1. reads the ETF basket's daily bars from `trading_pricedata` (adjusted close
   for the regime, raw close for sizing) â” read-only, the table is never written;
2. **replays** the `strategy_v10` state machine over the stored history on every
   cycle, so the decision is a pure function of the bars and no counter can go
   stale across a restart, a missed cycle or a manual run;
3. sizes the target weights against portfolio equity, capped at 100 % gross;
4. hands the whole-share allocation to `AutoTraderService.rebalance()`, which
   sells first, then buys â” so the account can never borrow.

`AutoTraderService.run_cycle()` no longer has a strategy switch: the V7 branch,
the V5/`mega` branch and the `short_alpha` branch are gone, and every cycle is a
V10.1 cycle. The kill switch and the intraday floor no longer read the V7 phase
table; they derive from the portfolio's own starting capital
(`capital_guard`: floor = 60 % of starting capital). `check_emergency_kill_switch`
lost its now meaningless `operational_phase` argument, and `submit_v5_oto_entry`
and the V5 bracket path were deleted with V5.

The Time Machine simulator (`/test/`) now runs `v10_simulator` over the stored
window instead of the deleted `HistoricalSimulator`, and the dashboard's regime
card reports the V10.1 rung the strategy will act on rather than a separate RHI
score that could disagree with the cycle log.

### 17.3 A safety bug the cutover exposed

`V10Engine.plan()` originally treated "not enough history" as the strategy's own
cash default and returned `BIL 100 %`. Wiring that into the live host meant the
first smoke run **liquidated all 20 open positions** because the ETF basket had
no priced history yet (rolled back in the smoke test, but real in production).

The strategy's not-ready branch is right to say "no risk"; the host is wrong to
execute it. `plan()` now returns `ready: False` â” and therefore trades nothing â”
when the last session's frame is unevaluable, or when any target in the ladder
has no usable price. "I cannot see the market" is a no-op, never a sell signal.
Both cases are pinned by tests (`test_warmup_history_refuses_to_trade`,
`test_missing_target_price_refuses_to_rebalance`).

### 17.4 Gates

* `python manage.py check` â’ exit 0.
* `python manage.py test trading.tests -v 1` â’ **44 tests, OK**: the strategy,
  accounting and upgrade suites plus the new live-host and settings tests (the
  suites for the removed strategies were deleted with them).
* `python manage.py makemigrations --check --dry-run` â’ *No changes detected*.
* `python manage.py migrate --plan` â’ only `0015_v10_sole_strategy` pending.
* grep across `trading/` for `V7 | v7 | V8 | v8_ | V9 | v9_ | strategy_v5/7/8/9 |
  historical_simulator | short_strategy` â’ only historical migration `0014`
  (immutable history) and one deliberate legacy-coercion assertion in
  `test_engine_v10.py`.
* Paper-mode dispatch smoke (rolled back): cycle reports
  `strategy=v10, regime=RISK_OFF, "no usable price for target BIL; refusing to
  rebalance", total_executed=None` â” i.e. it refuses rather than liquidates.

### 17.5 What is deliberately left

Not strategies, and untouched: order routing, risk manager, kill switch,
notifications, broker clients, market calendar, momentum scores (an input the UI
displayed before this work and still displays), the persistence state engine,
and the V10.1 backtest/metrics code itself. `tmp/` remains untracked and out of
Git. Untracked developer scratch scripts under `scratch/` and notes under
`.agents/` are not application code; they were left alone.

---

# 18. Cross-Universe Test â” same rule on the S&P 500 (2026-11-29)

Â§15.9 named the clean next experiment: run the frozen V10.1 rule on a different
universe. This section reports that test. **Nothing was tuned, and the result is
negative**: the Nasdaq edge does not transfer to the S&P 500.

## 18.1 Setup

Frozen config, exact defaults from `strategy_v10.py`
(`reentry_buffer = 0.0125`, `vol_band = 0`, `exit_buffer = 0`), only the asset
mapping changed:

| Slot | QQQ universe (V10.1) | S&P universe (this test) |
|---|---|---|
| regime ticker | `QQQ` | `SPY` |
| `calm_asset` | `TQQQ` (3Ã—) | `SSO` (2Ã—) |
| `elevated_asset` | `QLD` (2Ã—) | `SPY` (1Ã—) |
| `choppy_asset` | `QQQ` (1Ã—) | `SPY` (1Ã—) |
| `cash_asset` | `BIL` | `BIL` |

Data: the same 16-year cache at `tmp/v10_etf_ohlcv_16y/` with `SSO` added using
the identical fetch, adjustment and integrity checks as Â§14.1. Window:
2010-12-01 â’ 2026-11-27 (4,022 sessions), $250,000 start, the same shared
`CostModel` at 1Ã— and 2Ã—, SPY as the benchmark. One run per cost leg, no
parameter sweep.

## 18.2 Results

| Engine | Leg | CAGR | Sharpe | Sortino | MaxDD | Calmar | Turnover | Trades | Win | PF | Final |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **V10.1-SP** | 1Ã— | **12.92 %** | 0.69 | 0.59 | **29.76 %** | 0.43 | 10.17Ã— | 85 | 40.0 % | 2.57 | $1,736,872 |
| **V10.1-SP** | 2Ã— | **12.07 %** | 0.66 | 0.56 | 30.35 % | 0.40 | 10.15Ã— | 85 | 36.5 % | 2.42 | $1,540,094 |
| SPY buy & hold | â” | 13.89 % | **0.85** | â” | 33.72 % | 0.41 | â” | â” | â” | â” | â” |

Cost drag: â’0.85 pp of CAGR, less than the QQQ universe's â’1.21 pp because
the S&P sleeve trades less.

Regime attribution (1Ã—, sessions / PnL): CALM 2,966 / +$1.33 M, ELEVATED 110 /
+$0.11 M, RISK_OFF 945 / +$0.04 M, CHOPPY 0 sessions. Because the 2010â“2026 S&P
drawdowns that broke the SMA200 also carried the vol spike, the ladder never
selected the 1Ã— choppy rung; it went from 2Ã— SSO straight to BIL.

Both legs: `decision_errors = 0`, `max_gross = 1.0000 / 0.9949`, no debit-cash
assertion. The strategy ends in BIL, matching the final RISK_OFF regime.

## 18.3 Verdict

**The rule does not generalise.** On the S&P 500 it returns **0.97 pp less than
buy-and-hold SPY** (12.92 % vs 13.89 %) and gives up 0.16 of Sharpe while saving
only 3.96 pp of drawdown (29.8 % vs 33.7 %). Calmar is a hair better (0.43 vs
0.41), so the risk-adjusted result is approximately a tie, not an edge. Doubling
costs only widens the loss.

This is exactly what the Â§14.7 verdict predicted and it strengthens it: the
QQQ-universe result is **levered Nasdaq beta with a trend brake**, not a
transferable timing signal. The S&P version holds 2Ã— SSO only 74 % of sessions
and spends 23 % in bills, and that de-risking did not pay for the lost exposure.
A version with `calm_asset = SPY` (no leverage) would have been strictly worse.

**Recommendation:** keep V10.1 on the Nasdaq universe. Do **not** deploy the
S&P mapping; it is recorded here so nobody re-runs it expecting a free lunch.
The test also closes the Â§15.9 open item â” the next honest step would be a
different *mechanism* (hysteresis or a minimum dwell time, Â§14.6), not another
asset mapping.

## 18.4 Reproduce

```bash
# Stage 1 corrected re-run: tmp/ai_backtest.py is the cross-universe script and
# writes tmp/ai_cross_universe_results.json.  The older tmp/cross_universe_spy.py
# preserves the pre-correction run for comparison.
.venv\Scripts\python.exe C:\Users\Student\Documents\Codex\2026-11-29\you-can-automate-this-using-opencode\outputs\historical_backtest.py
```

Raw output: `tmp/ai_cross_universe_results.json` (corrected) and the older
`tmp/cross_universe_spy_1.0x.json` / `tmp/cross_universe_spy_2.0x.json`
(pre-correction). The corrected numbers above use the prior-session volume cap
described in Â§19.1.

---

# 19. Stage 1/2 Overhaul Audit (2026-11-29)

This section records a fresh harness audit and a pre-registered walk-forward
test. **No strategy rule was changed.** The only code change was a harness
correction plus one live-host safety fix described in Â§19.5.

## 19.1 Stage 1 â” harness correction

The audit found one real look-ahead in execution capacity: the 5 % participation
cap used the **execution session's full volume**, which is only known at the
close, while the fill is at the open. It now uses the **prior session's volume**.
The cap still binds (16 / 126 fills at 1Ã—), so this is a genuine liquidity
constraint, not a free lunch: removing the cap entirely would lift full-period
1Ã— CAGR from 32.64 % to 32.89 % and final equity from $22.67 M to $23.35 M.

No other look-ahead was found: indicators use data up to `as_of`; decisions use
session-N close and fills use session-N+1 open; positions are marked at the open
before reconciliation; ADV uses `index - 1`; the universe is a fixed ETF basket
with no cross-sectional selection; warm-up frames are `ready=False`.

## 19.2 Corrected baseline (prior-session volume cap)

| Window | Leg | CAGR | Sharpe | MaxDD | Calmar | PF | Trades | Turnover | Final | Costs |
|---|---|---|---|---|---|---|---|---|---|---|
| 2010â“2019 | 1Ã— | 29.03 % | 0.90 | 37.95 % | 0.77 | 3.04 | 48 | 8.40Ã— | $2,522,018 | $50,485 |
| 2010â“2019 | 2Ã— | 27.88 % | 0.87 | 38.35 % | 0.73 | 2.93 | 48 | 8.40Ã— | $2,323,947 | $94,771 |
| 2020â“2026 | 1Ã— | 37.90 % | 0.98 | 33.35 % | 1.14 | 1.91 | 71 | 18.25Ã— | $2,284,906 | $80,830 |
| 2020â“2026 | 2Ã— | 36.23 % | 0.95 | 33.48 % | 1.08 | 1.88 | 71 | 18.19Ã— | $2,100,747 | $151,252 |
| 2024â“2026 | 1Ã— | 27.52 % | 0.77 | 33.34 % | 0.83 | 1.62 | 28 | 19.48Ã— | $505,114 | $13,012 |
| 2024â“2026 | 2Ã— | 26.12 % | 0.75 | 33.46 % | 0.78 | 1.59 | 28 | 19.39Ã— | $489,163 | $25,436 |
| 2010â“2026 | 1Ã— | **32.64 %** | 0.93 | 37.95 % | 0.86 | 1.94 | 126 | 16.95Ã— | **$22,666,432** | $983,782 |
| 2010â“2026 | 2Ã— | **31.43 %** | 0.91 | 38.35 % | 0.82 | 1.92 | 124 | 16.90Ã— | **$19,586,899** | $1,701,111 |

Margin interest: **$0.00** in every leg; max gross: 0.9978 / 0.9966.
The difference from the task's pre-audit baseline is the volume-cap correction:
full 1Ã— +0.18 pp, full 2Ã— â’0.16 pp; 2010â“2019 +0.27 / +0.25 pp.
The 2024â“2026 rows are **V10.1** (1.25 % re-entry clearance), not the locked-V10
22.58 % in Â§14.5; the higher holdout is the upgrade, not the harness change.

## 19.3 The 2Ã— âdragâ is cost, not leverage

`1Ã—` and `2Ã—` are **transaction-cost multipliers**, not portfolio leverage. Both
legs hold the same funds and report average gross â 0.99Ã—. Doubling spreads,
impact, commissions and regulatory fees raises paid costs from $983,782 to
$1,701,111, lowers CAGR by 1.21 pp, deepens drawdown by 0.40 pp and lowers final
equity by $3.08 M through compounding. That is expected path-dependent cost
drag, not a broken leverage control.

The sub-period dollar figures are also not additive: each split is a separate
$250,000 run. The 2010â“2019 run ends at $2.522 M; compounding the 2020â“2026
37.90 % for its 6.9 years implies â $23.20 M, versus the actual full-run
$22.67 M. The gap is sequence/cost/path, not missing capital.

## 19.4 Stage 2 â” pre-registered walk-forward test

Two economically motivated mechanisms were tested on both halves and both cost
legs. Full-period results are shown; OOS/recent results are in
`tmp/ai_stage2_results.json`.

| Variant | Full CAGR 1Ã— / 2Ã— | Full MaxDD 1Ã— / 2Ã— | OOS CAGR 1Ã— / 2Ã— | Recent CAGR 1Ã— / 2Ã— | Verdict |
|---|---|---|---|---|---|
| Baseline | 32.64 / 31.43 % | 37.95 / 38.35 % | 29.03 / 27.88 % | 37.90 / 36.23 % | keep |
| `vol_band` 2 pp | 32.67 / 32.03 % | 40.50 / 40.87 % | 28.21 / 27.29 % | 38.53 / 37.54 % | reject: DD worse, OOS 1Ã— worse |
| `vol_band` 3 pp | 33.20 / 32.31 % | 40.43 / 40.80 % | 29.00 / 28.11 % | 38.60 / 37.76 % | reject: DD worse, OOS 1Ã— flat |
| `vol_band` 4 pp | 32.71 / 31.77 % | 40.02 / 40.07 % | 28.97 / 28.06 % | 36.83 / 36.03 % | reject: DD worse, recent lower |
| vol-target 20 % | 31.75 / 30.39 % | 39.15 / 39.50 % | 28.07 / 26.95 % | 36.39 / 34.59 % | reject: lower returns, DD worse |
| vol-target 24 % | 32.49 / 31.09 % | 37.95 / 38.35 % | â” | â” | reject: no return gain |

Hysteresis reduces turnover sharply (16.95Ã— â’ 7.46Ã— at 3 pp) and cuts fees, but
it does not clear the drawdown gate, and the 3 pp peak is the same isolated
plateau Â§15.3 rejected. The vol-target overlay lowers return, not drawdown. No
candidate cleared **both halves and both cost legs** with a lower drawdown, so
none was adopted. The 2Ã— friction is therefore not a leverage bug to âfixâ; it
is the cost of trading, and reducing it requires a mechanism that currently
trades away drawdown protection.

## 19.5 Live-host safety fix

`V10Engine.plan()` used to silently skip a target that could not buy one share,
then sell every existing position because it was no longer âwanted.â Equity
below one share would therefore be liquidated into cash. It now returns
`ready: False` with `cannot afford one share of target ...; refusing to
rebalance`, matching the existing âdata problem is a no-op, not a sell signalâ
policy. Regression test:
`trading/tests/test_engine_v10.py::V10EnginePlanTests::test_unaffordable_target_refuses_instead_of_liquidating`.

## 19.6 TSLA â” separate survivorship-biased outlier

TSLA is not part of the ETF baseline and was not used to tune V10.1. Its data
starts 2010-06-29; the V10 ETF window starts 2010-12-01 after the 200-day SMA
warm-up.

| Engine | Window | CAGR | Sharpe | MaxDD | Final |
|---|---|---|---|---|---|
| TSLA buy & hold | 2010-06-29 â’ 2026-11-27 (inception) | 40.03 % | 0.87 | 73.63 % | $62,787,764 |
| TSLA buy & hold | 2010-12-01 â’ 2026-11-27 (matching) | 38.11 % | 0.85 | 73.63 % | $43,668,122 |
| TSLA buy & hold | 2010-12-01 â’ 2019-12-31 | 31.69 % | 0.80 | 53.51 % | $3,044,614 |
| TSLA buy & hold | 2020-01-02 â’ 2026-11-27 | 46.49 % | 0.92 | 73.63 % | $3,486,264 |
| V10 ladder, TSLA as risk asset | 2010-12-01 â’ 2026-11-27 | 36.23 % | 0.88 | 56.64 % | $34,711,812 |

TSLA buy-and-hold beats the V10-TSLA variant on return but has a 73.6 %
drawdown. The V10-TSLA variant cuts the drawdown to 56.6 % and still trails the
ETF baseline on Calmar (0.64 vs 0.86). Its profit factor of 48.9 is not
meaningful with only 38 trades and a few enormous winners. TSLA is a famous
ex-post survivor; this table is a selection-bias stress case, not evidence that
the strategy generalises to single stocks.

## 19.7 Files and reproduced outputs

- `tmp/ai_backtest.py` â” research-only runner currently re-running the TSLA comparison.
- `tmp/ai_stage1_results.json` â” baseline, volume audit, dollar math, TSLA.
- `tmp/ai_stage2_results.json` â” walk-forward variants and both halves.
- `tmp/ai_cross_universe_results.json` â” corrected S&P cross-universe run.
- `tmp/ai_tsla_results.json` â” TSLA inception/matching B&H metrics.
- `tmp/ai_history/TSLA.csv` â” downloaded adjusted daily history.
- Harness correction: `trading/services/v10_simulator.py` `volume_before()`.
- Live-host fix: `trading/services/engine_v10.py` unaffordable-target refusal.
- Regression test: `trading/tests/test_engine_v10.py`.

Reproduce:

```bash
.venv\Scripts\python.exe C:\Users\Student\Documents\Codex\2026-11-29\you-can-automate-this-using-opencode\outputs\historical_backtest.py
```

The runner executes `tmp/ai_backtest.py` with network/subprocess blocked. The
downloaded data is untracked and must not be used without provenance checks.

---

# 20. Final Two-Phase Overhaul & Audit (2026-11-30)

A code-level pass over the four V10.1 modules and the live integration. **No
strategy rule, threshold or `DEFAULT_V10_CONFIG` value changed.** Phase 1 was a
static forensic audit of the decision, harness, live host and cost path; Phase 2
fixed every defect it could prove from the source and pinned each one with a
regression test.

The 16-year research harness and its cache were not re-run in this pass (the
execution environment allows no shell commands). Every change below is a no-op
on that dataset for a stated structural reason, so the Â§19.2 numbers stand
unchanged; the controller re-runs the suite after this turn.

## 20.1 Phase 1 â” findings

| # | Area | Finding | Severity | Disposition |
|---|---|---|---|---|
| D1 | live data | `engine_v10.load_bars()` returned **raw** open/high/low next to the **adjusted** close. A window straddling a fund split marked equity at the raw open and the adjusted close, then jumped by the split factor; dollar ADV was also inflated by `1/f` before a split. The Time Machine (`views.api_run_simulation`) consumes this mixed series. | high | fixed |
| D2 | live replay | `V10Engine.decision()` and `V10Simulator.run()` built their session clock from the **union of every fund's dates**. A date present only in BIL/SPY produced a missing frame, which the replay recorded as a decision error and a spurious cash day; the live host also ended on that date with `last_frame_ready=False` and skipped the cycle. | high | fixed |
| D3 | live sizing | `sizing_prices()` took the most recent raw close **regardless of its date**. A stale quote for a target (a failed ingestion) could size an order against a decision from a later session. | high | fixed |
| D4 | harness | When the prior session's volume was missing, `_execute()` fell back to the **execution session's own** volume â” the last residual look-ahead in the fill cap (Â§19.1 removed the main one). | medium | fixed |
| D5 | API robustness | `generate_v10_decision()`, `V10Feed()` and `V10Engine()` replaced the defaults with a caller's mapping, so a partial override (e.g. `{"reentry_buffer": 0.02}`) raised `KeyError` on the first missing key. | medium | fixed |
| D6 | harness default | `V10SimConfig.costs` defaulted to the **one-cent live tick** even though the simulator always reads an adjusted series â” the exact footgun that produced Â§14 bug 3 for callers who forgot to override it. | medium | fixed |
| D7 | hygiene | `V10SimConfig.strategy_config` defaulted to the shared module-level `DEFAULT_V10_CONFIG` dict, and `sizing_prices()` issued one query per ticker. | low | fixed |
| D8 | diagnostics | `V10Simulator._decide()` counted every warm-up session (`frame is None` before `min_history`) as a "decision error". A Time Machine run from the first stored bar therefore reported ~200 errors that were actually normal warm-up. | low | fixed |

Confirmed clean, no change required: the ladder itself (Â§1/Â§16), the N-close â’
N+1-open ordering, the open-mark-before-reconcile rule, the per-session cash and
gross assertions, the `CostModel` fee formulas and the live order path
(`AutoTraderService.rebalance()` sells before it buys). `CostModel`'s one-cent
`price_tick` default is deliberately **not** changed: live order estimates need
it, and the simulator now carries the correct default itself.

## 20.2 Phase 2 â” fixes

**D1 â” one adjusted series.** `load_bars()` computes `factor =
adjusted_close / close` per bar and applies it to open/high/low, and divides
volume by the same factor (which preserves dollar volume). This reproduces the
research cache exactly (`tmp/v10_fetch16.py` scales O/H/L by `f` and volume by
`1/f`), so the Time Machine now simulates what the scorecard measured. Raw
`close` remains the *only* input to `latest_quotes()` / live sizing, because that
is the price a share actually trades at.

**D2 â” the regime fund is the clock.** `V10Feed.sessions_between()` defaults to
the regime ticker's dates (`calendar="regime"`); `calendar="union"` preserves the
old behaviour for diagnostics. `V10Engine.decision()` iterates
`feed.regime_series.dates`. A date QQQ did not trade can no longer create a
decision, a decision error or a skipped live cycle.

**D3 â” freshness is part of "priced".** `latest_quotes()` returns
`ticker -> (date, raw close)` in one query. `plan()` refuses the whole cycle when
any target's quote date differs from `decision.as_of`, with
`stale price for target TQQQ (YYYY-MM-DD); decision is YYYY-MM-DD; refusing to
rebalance`. This joins the existing "missing price" and "cannot afford one
share" refusals: a data problem is a no-op, never a half-executed rotation.

**D4 â” no fill without prior volume.** `_execute()` now returns 0 when
`volume_before()` is zero instead of borrowing today's full volume. The only
reachable case is a ticker whose first bar is the execution session; in the
16-year cache every execution has a prior session, so trade count and P&L are
bit-identical.

**D5 â” merged configs.** All three entry points merge a caller mapping over
`DEFAULT_V10_CONFIG`. Full configs behave exactly as before; partial overrides
now work instead of crashing.

**D6/D7 â” safe defaults.** `V10SimConfig` defaults to
`CostModel(price_tick=0.000001)` and to a fresh copy of the default config.
Callers that pass explicit costs (every 16-year run does, via
`tmp_v10_stats.cost_model`) are unaffected.

**D8 â” warm-up is not an error.** `_decide()` records a missing frame only when
the session is in range and past `min_history`; an early warm-up session still
goes to cash but no longer increments `decision_errors`. With the regime clock
(D2), an in-range missing frame is otherwise unreachable, so the diagnostic now
means what it says.

## 20.3 Regression tests added

`trading/tests/test_strategy_v10.py`:

* `V10SessionClockTests` â” `sessions_between()` follows QQQ; `calendar="union"`
  still returns the union; an unknown calendar raises; a stray BIL date does not
  add a simulated session or a decision error.
* `V10ExecutionVolumeTests` â” a buy whose prior bar is missing is refused; the
  same buy fills one session later; the simulator's default tick is `1e-6`.
* `V10PartialConfigTests` â” a partial decision override and a partial feed
  config both keep the locked values; sim configs do not share one dict.
* `V10AccountingPrecisionTests.test_a_prefix_run_is_identical_to_the_full_run`
  â” the walk-forward invariant: a run stopping at session *k* reproduces the
  full run's equity, cash and regime curve through *k* exactly.
* `V10WarmupDiagnosticsTests` â” warm-up sessions stay in cash but are not
  counted as decision errors.

`trading/tests/test_engine_v10.py`:

* `V10EngineDataIntegrityTests` â” `load_bars()` scales O/H/L and volume to the
  adjusted series (2:1 example); a stale target quote refuses to rebalance; a
  stray non-QQQ bar does not block a ready cycle and `as_of` is the QQQ session;
  a partial engine config keeps the defaults.

## 20.4 Why the published numbers do not move

* D1 is confined to the **live DB path**; the 16-year runner reads CSVs that are
  already fully adjusted.
* D2: all seven funds in the 16-year cache share an identical 4,225-session
  calendar, so `regime` and `union` are the same list; `decision_errors` was 0.
* D3 is live-only (`plan()`); the simulator has no quote table.
* D4: every execution in the cache has a prior session, so the removed fallback
  never fired.
* D5â“D7 are API/default changes; every audited run passes a full config and
  explicit costs. D8 is diagnostics-only and the audited run started after
  warm-up, where the count was already 0.

No claim in Â§1â“Â§19 is revised by this section. The honest verdict is unchanged:
V10.1 is a levered Nasdaq-beta rotation with a trend brake, **32.5 % / 31.4 %
CAGR over 2010â“2026 at 1Ã— / 2Ã— costs with a 38 % drawdown**, not a 35 %
out-of-sample machine.

## 20.5 Residual risks (recorded, not fixed)

* **Gap risk is structural.** A leveraged ETF can gap through the exit before
  the N+1 open; no simulator change can model a halt or a limit-down open.
* **The ladder's own whipsaw** remains the largest addressable cost (Â§14.6,
  Â§15.3); the hysteresis and vol-target variants still fail the drawdown gate.
* **Single-calendar assumption.** D2 makes the *regime* fund authoritative, but
  if QQQ itself stops updating while other funds continue, the host will size
  against a stale decision unless ingestion is monitored; the new stale-quote
  refusal (D3) catches the reverse case (target older than QQQ) but not a
  uniformly frozen feed. That needs an operations alert, not a strategy rule.
* **Survivorship / selection.** The ETF universe is fixed by design; Â§18 and
  Â§19.6 remain the evidence that the rule does not transfer to other universes.

## 20.6 Files touched

* `trading/services/strategy_v10.py` â” config merge.
* `trading/services/v10_simulator.py` â” regime session clock, prior-volume
  refusal, merged config, safe simulator defaults.
* `trading/services/engine_v10.py` â” adjusted OHLC series, regime replay clock,
  `latest_quotes()`, stale-quote refusal, single-query pricing, config merge.
* `trading/tests/test_strategy_v10.py`, `trading/tests/test_engine_v10.py` â”
  13 new regression tests.
* `trading/templates/trading/how_it_works_v10.html` â” corrected the data-path
  description.
* `docs/strategy_v10_scorecard.md` â” this section.

Gates for the controller (unchanged commands):

```bash
python manage.py check
python manage.py test trading.tests -v 1
python manage.py makemigrations --check --dry-run
```


## 21. Multi-slot short-window impact check

The opt-in `slot_mode="multi_slot"` allocator (5 core + 20 active slots, 4 %
per-slot cap, 95 % gross ceiling) was checked against the stored price cache.
This is a **short-window sanity check, not a full audit**.

* Window: 2024-10 to 2026-11 with a 12-1 momentum warm-up; the first live
  rebalance is therefore late 2025. ~84 stocks have the full window; the
  eligible universe grows to 521 as newer listings accumulate history.
* Rules: monthly ranking, core keep-rank 10, active keep-rank 40, 3-month
  minimum hold, at most 5 new active slots per month, integer shares, shared
  `CostModel` (5 bp half-spread + square-root impact + regulatory fees).
* Result: **44.86 % CAGR, 12.58 % MaxDD, 1.49 Sharpe, 1.93x annual turnover,
  final equity $223,210 on $100,000**.
* Same-universe equal-weight benchmark: **31.41 % CAGR, 7.96 % MaxDD**.
* Rough reference only: audited V10.1 2024–2026 was 27.52 % CAGR with a 33.34 %
  MaxDD over a different, ETF-only universe.

**Decision:** keep `slot_mode="v10_single"` as the default. The result is
encouraging but survivorship-biased (only currently listed, currently active
stocks are in the cache; delisted names are absent) and covers barely one year
of live rebalancing. Multi-slot stays an explicit operator opt-in and should
not be enabled for real money without a survivorship-free multi-year test.
The research script lives only under untracked `tmp/`.

# 22. V10.1 Zero-Defect / Market-Open Readiness Mission (2026-11-30)

This pass was driven by the live failure report:

> RapidFire repeatedly fails when a V10.1 cycle tries to buy BIL:
> `Concentration Limit Exceeded: Order for BIL would represent 99.6% of total
> portfolio value (maximum allowed: 30.0%)` (`PORTFOLIO_CONCENTRATION_EXCEEDED`).

The root cause was not a bad rule in V10.1: **100 % BIL is the intended
RISK_OFF allocation** when QQQ is below its 200-day SMA. It was a policy /
plumbing conflict between a one-ETF strategy and a 30 % single-stock cap.

## 22.1 Execution and risk

### BIL / V10 concentration (root cause and fix)
`RiskGuardrailService.validate_order()` already carved out the four V10 funds,
but the decision depended only on the **stored** `SystemSettings.strategy`
value. A deployment can hold a stale/legacy row while the running process is
V10.1-only, and the carve-out then disappears.

The rebalance path now carries an explicit `strategy_context` from
`AutoTraderService.rebalance()` -> `OrderRouterService.rebalance()` ->
`route_order()` -> `validate_order()`. The risk gate treats that context as
authoritative **only** when the symbol is one of `BIL/QQQ/QLD/TQQQ` and the
target comes from the V10.1 planner. Manual/API orders do not pass the context,
so a hand-entered BIL order is still capped at the configured 30 %. This is a
narrow capability, not a blanket bypass.

`tests/test_risk_v10_concentration.py` pins all four cases:
* V10 context + stale settings row -> 100 % BIL/TQQQ allowed;
* no context + stale settings row -> 30 % cap still rejects 99 % BIL;
* `multi_slot` context -> 30 % cap still applies;
* non-V10 equity -> 30 % cap still applies.

### Double-order / stale-open-order lockout
`OrderRouterService.rebalance()` used to ignore an unsettled order older than 30
minutes and then place a fresh order for the same symbol. That is a double-order
under a slow broker. All non-terminal statuses now lock the symbol regardless of
age: `PENDING`, `SUBMITTED`, `TRIGGERED`, `ACCEPTED`, `NEW`, `HELD` and
`PARTIALLY_FILLED` (`OPEN_ORDER_STATUSES`). Stale rows are logged for
reconciliation/cancellation but never bypassed.

`panic_liquidate_all()` now cancels pending buys **at the broker** as well as in
the local ledger; the previous local-only status flip could leave a live buy
working while the book was being liquidated.

### Broker sync freshness
`SnapTradeExecutionClient.sync_portfolio_positions()` marks the portfolio with
`_broker_sync_ok` / `_broker_sync_at` / `_broker_sync_error`. A broker-mode cycle
now refuses to plan unless **both** the positions endpoint confirmed the book
and the balance endpoint confirmed cash/equity. It logs one `CYCLE_RUN` error
and returns instead of sizing against stale local values. Paper mode is unchanged.

### Session-window consistency
`run_autotrader` and the RapidFire loop now use the same
`settings.TRADING_SESSION_MODE` as `should_run()` instead of a hard-coded
regular-session check. Regular is still the default; extended / 23-hour modes
are explicit opt-ins and no longer disagree between the outer supervisor and the
service.

## 22.2 Data readiness and the two meanings of "ready"

The live DB had **seven unapplied migrations** (portfolio 0008/0009, trading
0016-0020), including `broker_is_paper`, `Trade.source`, the V10 slot fields and
the manual-liquidation cooldown. `manage.py check` did not catch this because it
does not compare the schema, and the test suite builds a fresh database. The
daemon would have failed on its first model query. They are applied now, and
`run_autotrader` detects a pending migration plan at boot (not only an empty
schema) and migrates before starting. The Windows launchers also run
`migrate --noinput` first.

There are two different questions in `engine_v10.plan()` and they are now
reported separately:

* `decision_ready` -- did the state machine produce a decision from the stored
  bars?
* `data_ready` / `ready` -- is that decision based on the **previous completed
  NYSE session**, with every target priced on the same date?

A replay always produces a `decision`, even from a week-old bar. That is why a
log could say `RISK_OFF` while the cycle must still refuse to trade. The host
now requires `decision.as_of == previous_trading_session(today ET)`; a missing
session or a partial same-day bar returns `ready: False`, `data_ready: False`,
and the message `stale data: latest QQQ session is ...; expected ...`.

Data path fixes:
* `completed_sessions_only()` drops a same-day partial Yahoo bar until the
  regular/early close; the seed command and the on-demand backfill both use it.
* `ensure_v10_history()` treats "latest < previous completed session" as stale
  (the old 7-day window let a Monday run Friday's decision for two more days).
* `start_v10_history_refresh_thread()` refreshes the four funds once at boot and
  then every 15 minutes; `refresh_v10_history_if_stale()` has a 10-minute
  cooldown so an outage cannot hammer the provider.
* The paper-mode cycle can now self-heal missing history too; the old backfill
  was broker-mode only.

Current live check (`run_v10_paper_cycle --portfolio Biggy`):
`ready: True`, `as_of: 2026-11-27`, `RISK_OFF`, QQQ 650.99 vs SMA200 682.74,
20-day vol 47.9 %, target `BIL 100%`, 4,252 QQQ sessions, zero deltas.

## 22.3 UI and signals

* Dashboard Quick Trade defaulted to `NVDA` and estimated it at a fictitious
  `$150`; only BIL/QQQ/QLD/TQQQ are executable. It now defaults to BIL and uses
  the view's real raw closes (`BIL 91.67`, `QLD 71.75`, `QQQ 650.99`,
  `TQQQ 48.85`). Unknown tickers show `—` instead of a made-up price.
* Settings still rendered V7 telemetry (`RHI`, `SPY Benchmark`, ATR, "50 %
  Anti-Churn") on the V10.1 page. It now renders `RISK_OFF`, QQQ vs SMA200,
  20-day realised volatility and the target allocation, from the same V10 replay
  as the host.
* All state-changing endpoints (trade, unpend, cycle, rapid-fire, kill switch,
  circuit breaker reset, simulation) no longer use `@csrf_exempt`. The bundled
  JS already sends `X-CSRFToken`; a cross-site page can no longer POST a trade or
  trip the kill switch against localhost.
* Zombie signal rows are purged by migration 0016 and filtered by the dashboard
  queries; the live DB currently has zero trading signals.
* A manual order with no usable quote is now refused instead of being filled at
  the old invented `$150.00` price.
* The dashboard/settings regime description reports `data_stale` explicitly and
  disables `long_entry_allowed` when the replay is not on the expected session,
  so a stale dashboard can no longer look like a live signal.

## 22.4 Repository hygiene

* `.env` and `autotrader.lock` were tracked. They are now removed from the
  index; `.env` remains local and ignored. The secrets in the historical commit
  must still be rotated, because untracking does not erase Git history.
* `tmp/`, `project-1/`, `v8_*.json` and the stray `127.0.0.1` file are ignored.
  `git ls-files tmp` is empty.

## 22.5 Verification

```
python manage.py check                         # exit 0
python manage.py makemigrations --check --dry-run  # No changes detected
python manage.py test trading portfolio -v 1   # full guarded suite, OK
python manage.py run_v10_paper_cycle --portfolio Biggy  # ready True, no orders
```

Settings input validation rejects an unknown `execution_mode` (falls back to
`paper`) and an unknown `rapid_fire_mode` (falls back to `hybrid`); both paths
are covered by regression tests.

UI smoke: `/`, `/settings/`, `/simulator/`, `/how-it-works/`, `/portfolios/`,
`/signals/` all return 200; rendered HTML has no duplicate ids, unbalanced tags
or broken local assets. Headless Chrome screenshots of the dashboard and
settings were inspected after the fixes.

## 22.6 Residual limitations (not fixed)

* The strategy is still a levered Nasdaq-beta rotation with a structural gap
  risk through the exit; no code change removes that.
* A uniformly frozen feed (QQQ and every fund stop updating together) is now
  detected by the freshness check only up to the next expected session; alerting
  remains an operations concern.
* Historical secrets in Git require rotation outside this repository.
* The running daemon loaded its code before this pass; restart it to pick up the
  new cycle gates.

