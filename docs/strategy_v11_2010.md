# Strategy V11 — de-biased point-in-time 2010 universe

**Status:** research only. Measurement, not an optimisation. Not cleared for
paper or live. Date: 2026-12-05. Branch: `loop/v11-unbiased`.

This turn answers one question: does the V11S-M5R / `vt45` momentum edge
survive when the universe is chosen *before* the winners were known? The
snapshot is `data/yahoo_2010`, a deterministic 100-name sample of S&P 500
membership as of 2010-01-01, including names that later delisted. The runner
now reads it through `--universe 2010` (or `--data-dir data/yahoo_2010`).

No data CSVs were committed or modified. No V10.1, execution, broker, risk or
settings code changed. `data/yahoo_stocks` is untouched, so the earlier
survivorship-biased results remain reproducible.

---

## 1. Universe coverage and residual bias

`tools/loop/universe_2010.json` contains 100 names. Yahoo history exists for
**65 of those 100 names**; **35 drop out**.

| Coverage item | Count |
|---|---:|
| Names in the 2010 point-in-time sample | 100 |
| Names with any Yahoo CSV in `data/yahoo_2010` | 65 |
| Names with a full 2010-01-04 to 2026-12-04 history | 62 |
| Names with only partial history | 3 |
| Names with no data (dropped) | 35 |

The 35 names with no CSV are: `ACS, ARG, AVP, BJS, BMS, BTUUQ, CBS, CEPH,
CMA, CTXS, DNR, FLIR, FRX, HCBK, HNZ, IPG, JEC, LLTC, LO, MDP, MHS, MMC, MYL,
NOVL, NYX, PDCO, PKI, RDC, SWN, TIF, TSS, UTX, WIN, XL, XTO`. These are the
delisted / acquired names whose Yahoo series no longer exists.

Three surviving tickers have only partial history:

| Ticker | First bar | Last bar | Bars |
|---|---|---|---:|
| `LEG` | 2026-08-26 | 2026-08-26 | 1 |
| `Q` | 2025-10-27 | 2026-12-04 | 279 |
| `SHLD` | 2023-09-14 | 2026-12-04 | 810 |

The loader only sees a ticker between its own first and last Yahoo bar. It does
not backfill before inception or extend past the last observation, so `LEG`
never becomes eligible (`min_history=252`), while `Q` and `SHLD` can only enter
late in the window. If Yahoo has reused one of those symbols, the late data may
not belong to the 2010 company; either way it cannot be used before its first
bar. This is a second source of residual survivorship bias on top of the 35
total dropouts: the de-biased panel is still tilted toward names whose ticker
history survived to 2026.

The backtest therefore ranks at most 65 candidate names (66 loaded series
including SPY, which is regime-only and excluded from the book).

---

## 2. Run definition

Exactly the current best V11S-M5R / `vt45` configuration was used:

- 5 target names, 5 minimum / 8 maximum positions, rank weighting;
- pure 63-session, unclipped momentum (`momentum_blend = {"63": 1.0}`);
- 21-session selection and rebalance cadence;
- absolute trend gate: `close > SMA200` and 84-session return > 0;
- ATR stop 2.5x, 18% trailing stop, 15% max entry loss;
- `vol_target = 0.45`, `vol_cap = 0.60`, inverse-correlation proxy 0.20;
- default regime ladder, breaker and drawdown brakes;
- `cash_only = false`, `max_gross = 1.0`, so effective gross is capped at
  1.00x; no margin is used and no margin interest is charged.

Dates, split and costs are unchanged from the stock benchmark: start
`2010-01-04`, split `2019-01-01`, end `2026-12-02`, $250,000 initial capital,
and the default V11 cost model.

The only config change is `max_names_per_sector = 100` instead of `4`. In this
snapshot `Other` is the largest sector bucket (16 of 65 names), so the 4-name
cap could in principle limit the book without an economic reason. Raising the
name cap to 100 neutralises it. A control run with the original `4` produced
byte-identical IS/OOS CAGR, Sharpe and drawdown, so the cap was **not binding**
in this measurement. The `max_sector_weight = 0.50` weight cap was left at the
M5R value; it was not tuned.

No other setting was changed after seeing the result. There was one
deterministic run plus the name-cap control, not a search.

---

## 3. Result

The momentum edge does **not** survive the point-in-time 2010 universe.

| Metric | In-sample 2010-2018 | Out-of-sample 2019-2026 |
|---|---:|---:|
| CAGR | 5.87% | **2.11%** |
| Sharpe | 0.42 | **0.21** |
| Max drawdown | 28.23% | **34.76%** |
| Volatility | 16.99% | 21.20% |
| Calmar | 0.21 | 0.06 |
| Total return | 66.96% | 17.95% |
| Final equity on $250k | $417,389.52 | $294,864.67 |
| Average / max gross | 0.67x / 1.00x | 0.65x / 1.00x |
| Average names held | 3.7 | 3.7 |
| Closed trades | 1,312 | 1,238 |
| Hit rate | 54.3% | 51.0% |
| Annualised turnover | 28.28x | 28.54x |
| Total cost | $54,604.60 (21.84% of initial) | $39,383.78 (15.75% of initial) |

The OOS book made only +$44,864.67 over 7.9 years, and the drawdown was worse
than the biased stock and ETF runs. It is rejected by every V11 gate. The
trend gate also leaves the book under-filled (3.7 names on average versus a
5-name target), so the weak result is not an artifact of the sector-name cap.

### 3.1 OOS per-year table

| Year | Return | Sharpe | Max DD | P&L | Share of OOS P&L |
|---|---:|---:|---:|---:|---:|
| 2019 | +6.24% | 0.48 | 12.57% | +$15,602 | 34.78% |
| 2020 | -8.74% | -0.27 | 27.42% | -$23,224 | -51.76% |
| 2021 | +18.27% | 0.75 | 14.30% | +$44,274 | 98.68% |
| 2022 | -3.61% | -0.17 | 11.80% | -$10,340 | -23.05% |
| 2023 | -4.43% | -0.16 | 22.34% | -$12,244 | -27.29% |
| 2024 | -12.30% | -0.66 | 22.87% | -$32,478 | -72.39% |
| 2025 | +24.52% | 1.05 | 18.64% | +$56,797 | 126.60% |
| 2026 | +2.25% | 0.22 | 28.16% | +$6,477 | 14.44% |

Only 2019, 2021, 2025 and 2026 were positive. 2020, 2022, 2023 and 2024 were
negative. The P&L share column is distorted because negative years make the
denominator unstable; it is shown for completeness, not as a stability pass.
Both halves of OOS P&L are positive (+$26,313 and +$18,552), but at a trivial
absolute level.

### 3.2 In-sample per-year table

| Year | Return | Sharpe | Max DD |
|---|---:|---:|---:|
| 2010 | 0.00% | 0.00 | 0.00% |
| 2011 | -1.56% | 0.01 | 20.59% |
| 2012 | +6.34% | 0.43 | 14.66% |
| 2013 | +41.06% | 1.78 | 9.42% |
| 2014 | -5.49% | -0.37 | 16.11% |
| 2015 | -10.78% | -0.73 | 22.91% |
| 2016 | +5.91% | 0.42 | 14.07% |
| 2017 | +12.17% | 0.76 | 11.17% |
| 2018 | +12.86% | 0.64 | 21.14% |

2010 is a warm-up year: `min_history = 252` means no name can enter until
2011, so the flat 2010 row is expected and carries no signal.

---

## 4. Side-by-side comparison

The biased stock reference is the documented `g84_a25_s4_vt45` result
(30.57% OOS CAGR). Re-running the same config on this branch produced 30.61%,
a 0.04-point difference from the pinned docs; both rows are shown so the
comparison is transparent rather than cherry-picked.

| Universe | Source | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD |
|---|---|---:|---:|---:|---:|---:|---:|
| 2010 point-in-time (65 names) | this run | 5.87% | 0.42 | 28.23% | **2.11%** | **0.21** | **34.76%** |
| Today's stocks (biased) | this branch re-run | 22.14% | 1.08 | 25.99% | 30.61% | 1.20 | 26.55% |
| Today's stocks (biased) | documented reference | 22.16% | 1.08 | 25.99% | 30.57% | 1.20 | 26.55% |
| 17 ETFs (unbiased) | this branch re-run | 2.84% | 0.33 | 18.06% | 5.64% | 0.49 | 16.73% |

The 30.57-30.61% stock number is more than 14 times the 2010-vintage result.
Even the much weaker 17-ETF cross-check (5.64%) beats the de-biased stock book
by 3.53 OOS CAGR points, with less than half the drawdown (16.73% vs 34.76%).

### 4.1 Overnight diagnostic

The OOS P&L split is consistent with the earlier finding that the edge is
overnight, but here the intraday drag wipes out most of it:

| Component | OOS P&L |
|---|---:|
| Overnight (prev close -> open) | +$237,716 |
| Intraday (open -> close) | -$153,468 |
| Costs | -$39,384 |
| Net | +$44,865 |

Overnight P&L is 282% of gross P&L (before costs). The book still ends
positive before costs and after costs, but not by an economically meaningful
amount relative to the risk taken.

### 4.2 Regime attribution (OOS)

| Regime | Sessions | P&L |
|---|---:|---:|
| RISK_ON | 1,210 | -$14,663 |
| HALTED | 603 | +$49,713 |
| DEFENSIVE | 151 | +$9,815 |
| EXTREME | 26 | $0 |

The point-in-time book actually lost money in RISK_ON and made its OOS P&L in
the halted/defensive states. That is the opposite of a healthy cross-sectional
momentum engine and is consistent with the weak headline.

---

## 5. Verdict

**No. The momentum edge does not survive a 2010-vintage universe.**

On the de-biased 2010 sample the best current config earns **2.11% OOS CAGR**
at 0.21 Sharpe with a 34.76% max drawdown. That is below the 5.64% unbiased ETF
cross-check and far below the 30.57% survivorship-biased stock result. The
survivorship-biased number was measuring today's known winners, not a
repeatable selection edge. The residual bias in this snapshot is already
generous — 65 of 100 names survived to have Yahoo history, and three of those
have only partial history — so the true point-in-time result is unlikely to be
better than what is reported here.

Research stops here for this turn. No parameter was tuned to improve the 2010
result, and no promotion claim is made.

---

## 6. Reproduction

```bash
python tools/v11_backtest_runner.py --universe 2010 --session-attribution \
  --config-json '{"cash_only":false,"max_gross":1.0,"margin_limit":0.25,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.45,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_blend":{"63":1.0},"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":100}' \
  --output /tmp/v11_2010_vt45.json
```

`--data-dir data/yahoo_2010` is the equivalent explicit path. The runner only
reads committed CSVs; it never downloads data and never trades.
