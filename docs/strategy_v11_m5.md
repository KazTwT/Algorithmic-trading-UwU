PLATEAU: STOP

> **Plateau summary (2026-12-05).** Three consecutive T-V11P turns (momentum
> acceleration, overnight/intraday decomposition, overnight-drift filter)
> produced no gate-passing improvement. The best passing row is
> `g84_a25_s4_vt45` (`vol_target=0.45`) at **30.57% OOS CAGR**, 1.20 Sharpe and
> 26.55% MaxDD; it is statistically indistinguishable from the selected
> 30.52-30.53% M5R row and is not a new investable claim. The unbiased 17-ETF
> cross-check of the same rules is **5.64% OOS CAGR**, so the stock edge is
> dominated by the survivorship-biased large-cap snapshot. The last passing
> rows sit within 0.5 CAGR points with no better drawdown, and the two new
> session ideas lost 10-16 CAGR points. Further search would be noise-fitting.
> Research only; not cleared for paper or live.

# Strategy V11S-M5 — Robustness Upgrade

**Status:** research only. The numeric gate below passes on the pinned
snapshots, but the stock snapshot is today's large-cap set, not a point-in-time
index. The result is **not** an investable index and is **not** cleared for
paper or live trading.

Date: 2026-12-04. Branch: `loop/v11-stocks`. No commits, pushes, orders or
credentials were touched. V10.1 and all execution/broker/risk/settings code
remain byte-identical.

> **Survivorship-bias caveat:** every stock/all row below uses
> `data/yahoo_stocks/`, which contains today's surviving large caps. The same
> rules applied to the unbiased 17-ETF snapshot produce only **5.64% OOS
> CAGR**. The stock-only 30.53% is therefore dominated by snapshot selection,
> not by a demonstrated investable cross-sectional edge.

---

## 1. Result

The selected variant is the baseline V11S-M5 with three changes, all
risk-tightening or explicitly allowed by the hypothesis list:

1. an **absolute trend gate** — a name may be held only while
   `close > SMA200` **and** its 84-session absolute return is positive;
   otherwise that slot stays in cash;
2. **ATR stop 2.5x** (tighter than the default 3.0x);
3. **max four names per sector** (the default had no per-sector name limit;
   the 0.50 sector-weight cap is unchanged).

Everything else remains the documented baseline: 5 names, pure 63-session
unclipped momentum, rank weighting, 21-session selection cadence,
correlation proxy 0.20, `cash_only=True`, `max_gross=1.0`,
`max_position_weight=0.50`, `min_positions=5`, default regime ladder,
default breaker scales and default 18% trailing stop.

The variant cuts the 2023 concentration (95.45% -> 55.61%) and repairs the
weak 2024 (2.54% -> 12.46%) without sacrificing CAGR:

| Gate | Requirement | V11S-M5 baseline | Selected variant | Verdict |
|---|---|---:|---:|---|
| IS CAGR | >= 7.90% | 20.56% | **22.03%** | PASS |
| OOS CAGR | >= 29.48% and >= 30.42% | 30.42% | **30.53%** | PASS |
| OOS Sharpe | >= 1.17 | 1.17 | **1.20** | PASS |
| OOS max drawdown | <= 30% | 29.61% | **26.47%** | PASS |
| OOS 2019-2022 P&L | positive | +$456,715 | **+$545,888** | PASS |
| OOS 2023-2026 P&L | positive | +$1,329,060 | **+$1,254,380** | PASS |
| 2023-2026 share of OOS P&L | <= 70% | 74.42% | **69.68%** | PASS |
| largest calendar-year share | <= 50% | 37.77% | **24.58%** | PASS |

The CAGR margin over the 30.42% baseline is only 0.11 points, so this is a
**robustness improvement, not a higher-return claim**. The material gains are
drawdown, half-period balance and year concentration.

### Baseline vs selected, full metrics

| Metric | Baseline | Selected |
|---|---:|---:|
| IS CAGR / Sharpe / MaxDD | 20.56% / 1.01 / 28.44% | 22.03% / 1.07 / 25.99% |
| OOS CAGR / Sharpe / MaxDD | 30.42% / 1.17 / 29.61% | 30.53% / 1.20 / 26.47% |
| OOS Calmar | 1.03 | 1.15 |
| OOS volatility | 25.33% | 24.84% |
| OOS final equity on $250k | $2,035,775 | $2,050,268 |
| OOS annualised turnover | 21.15x | 21.39x |
| OOS total turnover | 167.01x | 168.94x |
| OOS cost, total | $87,888.62 | $90,955.36 |
| OOS cost, % of initial | 35.16% | 36.38% |
| OOS average / max gross | 0.62x / 1.00x | 0.63x / 1.00x |
| OOS trades / hit rate | 1,083 / 54.9% | 1,095 / 55.8% |

The selected variant is stricter, so its slightly higher turnover and cost are
expected. No margin interest or borrow cost was charged; `cash_only=True`
means gross never exceeded 1.00x.

---

## 2. Selected config

```json
{
  "assumed_correlation": 0.2,
  "atr_stop_multiple": 2.5,
  "atr_window": 14,
  "breaker_derisk_gross": 0.5,
  "breaker_review_sessions": 63,
  "cash_only": true,
  "defensive_ticker": "",
  "derisk_drawdown": 0.12,
  "exclude_tickers": [
    "SPY",
    "QQQ",
    "TQQQ",
    "QLD",
    "BIL",
    "UPRO",
    "SSO",
    "SHY"
  ],
  "factor_weights": {
    "momentum": 1.0,
    "quality": 0.0,
    "trend": 0.0
  },
  "halt_drawdown": 0.2,
  "kelly_cap": 0.5,
  "kelly_fraction": 0.5,
  "margin_limit": 0.25,
  "max_entry_loss_pct": 0.15,
  "max_gross": 1.0,
  "max_names_per_sector": 4,
  "max_position_weight": 0.5,
  "max_positions": 8,
  "max_sector_weight": 0.5,
  "min_dollar_volume": 1000000.0,
  "min_history": 252,
  "min_position_vol": 0.08,
  "min_positions": 5,
  "min_price": 1.0,
  "min_weight": 0.005,
  "momentum_clip": false,
  "momentum_scale": 0.3,
  "momentum_weights": [
    0.0,
    1.0,
    0.0,
    0.0
  ],
  "momentum_windows": [
    21,
    63,
    126,
    252
  ],
  "pyramid_add_fraction": 0.25,
  "pyramid_thresholds": [
    0.1,
    0.2
  ],
  "rank_decay": 0.6,
  "rank_metric": "momentum",
  "rebalance_sessions": 21,
  "recovery_drawdown": 0.05,
  "regime_extreme_distance": -0.2,
  "regime_extreme_vol": 0.55,
  "regime_steps": [
    0.0,
    0.25,
    0.5,
    0.75,
    1.0
  ],
  "selection_rank_buffer": 0,
  "selection_rebalance_sessions": 21,
  "target_positions": 5,
  "trailing_stop_pct": 0.18,
  "trend_gate": true,
  "trend_gate_return": "84",
  "vol_cap": 0.6,
  "vol_target": 0.4,
  "weighting": "rank"
}
```

Hard-rule audit: `min_positions=5` (>=3), `max_position_weight=0.50`,
`cash_only=true`, `max_gross=1.0`, default `regime_steps`, default breaker,
default 18% trailing stop, and a **tighter** ATR stop than default. No
hypothesis won by loosening a risk control.

---

## 3. Out-of-sample per-year table

| Year | Baseline return | Selected return | Selected Sharpe | Selected Max DD | Selected P&L | Share of OOS P&L |
|---|---:|---:|---:|---:|---:|---:|
| 2019 | 14.67% | 21.46% | 1.27 | 11.79% | $53,658 | 2.98% |
| 2020 | 81.91% | 103.45% | 2.20 | 26.47% | $314,144 | 17.45% |
| 2021 | 31.50% | 27.41% | 1.07 | 14.49% | $169,346 | 9.41% |
| 2022 | 3.05% | 1.11% | 0.15 | 12.52% | $8,739 | 0.49% |
| 2023 | 95.45% | 55.61% | 1.88 | 12.06% | $442,580 | 24.58% |
| 2024 | 2.54% | 12.46% | 0.62 | 18.85% | $154,274 | 8.57% |
| 2025 | 19.24% | 20.33% | 0.95 | 14.09% | $283,109 | 15.73% |
| 2026 | 20.54% | 22.34% | 0.86 | 24.92% | $374,418 | 20.80% |

No year supplies more than 50% of OOS P&L; the largest is 2023 at 24.58%.
Both halves are comfortably positive and the second half is 69.68% of total
OOS P&L, under the 70% cap.

### Regime attribution (OOS)

| Regime | Sessions | P&L |
|---|---:|---:|
| DEFENSIVE | 232 | $-130,230.81 |
| EXTREME | 26 | $0.00 |
| HALTED | 577 | $154,554.80 |
| RISK_ON | 1,155 | $1,775,943.96 |

---

## 4. Stability and cost checks

### Half-period P&L

| Period | Baseline P&L | Baseline share | Selected P&L | Selected share |
|---|---:|---:|---:|---:|
| 2019-2022 | +$456,715.18 | 25.58% | +$545,887.58 | 30.32% |
| 2023-2026 | +$1,329,059.52 | 74.42% | +$1,254,380.37 | 69.68% |
| Total | +$1,785,774.70 | 100.00% | +$1,800,267.95 | 100.00% |

The baseline fails the 70% stability cap at 74.42%; the selected variant
passes at 69.68%. It achieves this by lifting 2019-2022 P&L by about $89k
while trimming 2023-2026 P&L by about $75k.

### Cost drag and turnover, kept candidates

| Variant | OOS CAGR | OOS Sharpe | MaxDD | Annualised turnover | OOS total cost | Cost / initial |
|---|---:|---:|---:|---:|---:|---:|
| Baseline V11S-M5 | 30.42% | 1.17 | 29.61% | 21.15x | $87,888.62 | 35.16% |
| `tg_atr25_gate84` | 30.45% | 1.19 | 26.47% | 20.92x | $88,903.38 | 35.56% |
| `g84_a25_s4_c18` | 30.51% | 1.20 | 26.48% | 21.40x | $90,919.62 | 36.37% |
| `g84_a25_s4_c19` | 30.52% | 1.20 | 26.47% | 21.40x | $90,932.58 | 36.37% |
| `g84_a25_s4_vt45` | 30.64% | 1.20 | 26.55% | 21.39x | $91,143.97 | 36.46% |
| **Selected `g84_atr25_sector4`** | **30.53%** | **1.20** | **26.47%** | **21.39x** | **$90,955.36** | **36.38%** |

Cost drag is roughly 4.0% of initial capital per year over the 7.9-year OOS
window (selected 4.01%, baseline 3.89%). The selected variant spends about
$3.1k more OOS cost than baseline to buy materially lower drawdown and better
half-period balance.

### Determinism and no-lookahead

- The selected configuration was run twice; the complete JSON payloads were
  byte-identical (`cmp` returned identical).
- Decisions use session-N close and fills use session-N+1 open.
- No synthetic data, no future bars, no membership backfill.
- No margin, borrow, options or leveraged ETF holdings. No trading code was
  invoked.

---

## 5. Hypotheses tested

| # | Hypothesis | Best / representative run | IS CAGR | OOS CAGR | OOS Sharpe | MaxDD | H2 share | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---|
| 1 | Momentum lookback grid / blends (42, 84, 105, 126, 63+126, 12-1) | `mom84` | 20.67% | 30.35% | 1.19 | 26.99% | 79.3% | fail stability |
| 2 | Rank-weight shape (equal, linear, exponential, score-squared) | `eq` | 20.60% | 28.58% | 1.22 | 23.45% | 79.5% | fail CAGR/stability |
| 3 | Breadth 4/5/6/7/8 | `n8` | 23.40% | 21.62% | 0.94 | 30.07% | 62.0% | fail CAGR |
| 4a | Absolute trend gate, 126-session return | `tg126_n5` | 20.75% | 28.59% | 1.14 | 28.55% | 65.5% | fail CAGR |
| 4b | Gate 126 + ATR 2.5 stop | `tg_atr25` | 21.57% | 32.78% | 1.27 | 26.46% | 71.2% | fail stability by 1.2 pts |
| 4c | Gate 84 + ATR 2.5 stop | `tg_atr25_gate84` | 21.60% | 30.45% | 1.19 | 26.47% | 69.5% | PASS |
| 5a | Max 2 names/sector, 0.40 sector cap | `sector2_cap40` | 20.44% | 21.64% | 0.93 | 30.96% | 65.2% | fail CAGR/DD |
| 5b | Max 4 names/sector (selected compromise) | `g84_atr25_sector4` | 22.03% | 30.53% | 1.20 | 26.47% | 69.7% | PASS |
| 6 | Volatility-aware rank `momentum / vol_63` | `volrank` | 11.05% | 10.04% | 0.60 | 28.35% | 46.8% | fail badly |
| 7 | Cadence 10/21/30 + rank-change buffer | `cad30` / `buf1` | 21.22% / 19.53% | 19.10% / 26.60% | 0.87 / 1.06 | 27.30% / 26.11% | 59.9% / 83.0% | fail |
| 8 | Defensive TLT sleeve when fewer than 5 pass | `tg_tlt` | 21.08% | 29.48% | 1.16 | 29.28% | 69.5% | fail Sharpe (1.16 < 1.17) |
| 9 | Stops: trailing 15/18/22, ATR 2.5/3/4 | `atr25` | 20.72% | 26.79% | 1.07 | 30.46% | 66.2% | fail alone; ATR 2.5 is part of the pass |
| 10 | Correlation proxy 0.15-0.30 | `corr15` | 20.58% | 30.08% | 1.16 | 29.64% | 73.8% | fail Sharpe/stability |

Key observations:

- The 126-session trend gate fixes stability and drawdown but gives up too
  much CAGR on its own. Adding the tighter ATR 2.5 stop restores CAGR
  (32.78%) but leaves the second-half share at 71.2%, just over the cap.
- Extending the gate grid to the existing 84-session return is the change
  that closes the gap: 30.45% CAGR with the second-half share at 69.49%.
  Adding a four-name sector limit lifts CAGR to 30.53% with a 69.68% share.
- Rank weighting and 5 names remain the best core. Equal weighting has the
  lowest drawdown (23.45%) but loses too much CAGR. Every other rank shape,
  every breadth other than 5, and the volatility-aware rank were worse.
- Long cadences and rank-change buffers reduce churn but also remove the
  return; the 21-session cadence remains the best balance.
- The TLT defensive sleeve helped drawdown but cost about 1.3 CAGR points and
  missed the 1.17 Sharpe floor by 0.01. It was not selected.
- Correlation proxies from 0.15 to 0.30 all cluster around 30.0-30.1% OOS and
  do not improve stability; 0.20 remains the best documented setting.

A few grid labels (`ret_70`, `ret_75`, `ret_80`, `ret_90`, `ret_96`,
`ret_100`, `ret_110`, `ret_120`) are not computed lookbacks in the snapshot
engine and produced no trades. They are excluded from the run log rather than
being reported as variants.

---

## 6. Survivorship bias — how much of the edge is real?

The stock snapshot is a **current** large-cap list, so every stock/all result
is upward-biased by construction. Three diagnostics bound the problem:

| Run | Universe | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD |
|---|---|---:|---:|---:|---:|
| Selected rules | 17 ETFs (unbiased) | 2.84% | **5.64%** | 0.49 | 16.73% |
| Selected rules | 17 ETFs + 69 stocks (biased) | 22.02% | 31.89% | 1.24 | 31.76% (fail) |
| Selected rules | 69 stocks (biased) | 22.03% | **30.53%** | 1.20 | 26.47% |

The only bias-free cross-check, the same rules on the 17-ETF snapshot,
produces **5.64% OOS CAGR**, about 25 points below the stock result. This is
not a formal decomposition — the universes differ — but it is strong evidence
that roughly **80% of the reported 30.53% stock CAGR is tied to the
survivorship-biased snapshot and mega-cap selection**, not to a repeatable
cross-sectional effect. A point-in-time membership file would be required to
measure the bias exactly; without it, the honest claim is that the stock
result is a research diagnostic and the unbiased expectation is much closer
to single digits before any live frictions.

Accordingly, the selected variant is a **gate-qualified research candidate on
a biased snapshot**, not an investable index and not a live-trading claim.

---

## 7. Reproduction

```bash
# Selected variant (stock snapshot; survivorship-biased, research only)
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":true,"max_gross":1.0,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_weights":[0.0,1.0,0.0,0.0],"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":4}' \
  --output /tmp/v11s_m5_selected.json

# Unbiased cross-check with the same rules on 17 ETFs
python tools/v11_backtest_runner.py --universe etf \
  --config-json '...same JSON...' \
  --output /tmp/v11s_m5_etf.json
```

The runner only reads the committed CSVs; it never downloads data and never
trades. The full JSON payload includes `stability`, `costs`, `yearly`,
`regimes` and the selected `strategy_config`.

---

## 8. Tests

Targeted V11 suite grew from 37 to 42 tests to pin the new research
behaviour (momentum blends, skip-month lookback, trend gate, sector-name
limit, volatility-aware rank, defensive sleeve):

```bash
python manage.py test trading.tests.test_strategy_v11 -v 1
```

The guarded gate is:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test trading portfolio -v 1 --shuffle=1729
```

Results on 2026-12-04 in this worktree: `check` reported no issues,
migrations reported no changes, the targeted V11 suite passed **42 tests**,
and the full guarded suite passed. The selected variant was rerun twice with
byte-identical output.

---

## 9. Complete run log

Every recorded 2026-12-04 run on the pinned real snapshots is below. `PASS`
means the full gate in section 1 (including both stability rules); `PASS-V10`
means it clears the V10.1 floors and stability but is below the 30.42%
baseline; `fail` lists the failing checks. All stock/all rows carry the
survivorship-bias caveat. Rows use the stock universe unless the run name says
otherwise. The selected row is `g84_atr25_sector4`.

| Date | Run | Hyp | IS CAGR | IS Sharpe | OOS CAGR | OOS Sharpe | OOS MaxDD | H1 share | H2 share | Max year | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 2026-12-04 | atr25 | H9 | 20.72% | 1.02 | 26.79% | 1.07 | 30.46% | 33.8% | 66.2% | 31.7% | fail: cagr 26.79, sh 1.07, dd 30.5 |
| 2026-12-04 | atr25_equal | H2,H9 | 20.13% | 1.07 | 21.00% | 0.97 | 24.46% | 38.2% | 61.8% | 32.6% | fail: cagr 21.00, sh 0.97 |
| 2026-12-04 | atr25_tg_atr4 | H9 | 20.72% | 1.02 | 26.79% | 1.07 | 30.46% | 33.8% | 66.2% | 31.7% | fail: cagr 26.79, sh 1.07, dd 30.5 |
| 2026-12-04 | atr4 | H9 | 22.02% | 1.06 | 27.86% | 1.10 | 29.62% | 21.2% | 78.8% | 40.2% | fail: cagr 27.86, sh 1.10, h2 78.8 |
| 2026-12-04 | atr4_equal | H2,H9 | 20.73% | 1.10 | 25.98% | 1.14 | 26.15% | 24.3% | 75.7% | 28.5% | fail: cagr 25.98, sh 1.14, h2 75.7 |
| 2026-12-04 | blend42_126 | H1 | 20.25% | 0.98 | 21.35% | 0.90 | 33.55% | 25.7% | 74.3% | 35.1% | fail: cagr 21.35, sh 0.90, dd 33.5, h2 74.3 |
| 2026-12-04 | blend63126 | H1 | 22.67% | 1.04 | 21.46% | 0.91 | 28.80% | 25.7% | 74.3% | 48.1% | fail: cagr 21.46, sh 0.91, h2 74.3 |
| 2026-12-04 | blend63_105 | H1 | 21.00% | 0.97 | 16.09% | 0.73 | 32.69% | 31.2% | 68.8% | 50.9% | fail: cagr 16.09, sh 0.73, dd 32.7, yr 50.9 |
| 2026-12-04 | blend63_84_tg | H1,H4 | 21.57% | 1.01 | 14.74% | 0.70 | 33.00% | 56.4% | 43.6% | 52.9% | fail: cagr 14.74, sh 0.70, dd 33.0, yr 52.9 |
| 2026-12-04 | blend84_105_tg | H1,H4 | 20.06% | 0.95 | 25.07% | 1.02 | 33.26% | 35.6% | 64.4% | 33.1% | fail: cagr 25.07, sh 1.02, dd 33.3 |
| 2026-12-04 | blend84_126_tg | H1,H4 | 25.43% | 1.15 | 24.37% | 0.99 | 30.04% | 26.2% | 73.8% | 29.3% | fail: cagr 24.37, sh 0.99, dd 30.0, h2 73.8 |
| 2026-12-04 | buf1 | H7 | 19.53% | 0.96 | 26.60% | 1.06 | 26.11% | 17.0% | 83.0% | 37.3% | fail: cagr 26.60, sh 1.06, h2 83.0 |
| 2026-12-04 | buf2 | H7 | 24.47% | 1.14 | 19.60% | 0.84 | 31.77% | 17.9% | 82.1% | 35.4% | fail: cagr 19.60, sh 0.84, dd 31.8, h2 82.1 |
| 2026-12-04 | cad10 | H7 | 23.49% | 1.10 | 18.65% | 0.82 | 31.05% | 24.6% | 75.4% | 37.3% | fail: cagr 18.65, sh 0.82, dd 31.1, h2 75.4 |
| 2026-12-04 | cad30 | H7 | 21.22% | 1.03 | 19.10% | 0.87 | 27.30% | 40.1% | 59.9% | 36.5% | fail: cagr 19.10, sh 0.87 |
| 2026-12-04 | cad30_buf1 | H7 | 21.96% | 1.05 | 21.51% | 0.93 | 31.68% | 28.9% | 71.1% | 30.5% | fail: cagr 21.51, sh 0.93, dd 31.7, h2 71.1 |
| 2026-12-04 | corr15 | H10 | 20.58% | 1.01 | 30.08% | 1.16 | 29.64% | 26.2% | 73.8% | 38.7% | fail: cagr 30.08, sh 1.16, h2 73.8 |
| 2026-12-04 | corr25 | H10 | 20.55% | 1.01 | 30.11% | 1.16 | 29.60% | 26.1% | 73.9% | 38.6% | fail: cagr 30.11, sh 1.16, h2 73.9 |
| 2026-12-04 | corr30 | H10 | 20.56% | 1.01 | 30.07% | 1.16 | 29.58% | 26.2% | 73.8% | 38.7% | fail: cagr 30.07, sh 1.16, h2 73.8 |
| 2026-12-04 | d105_126_atr3 | H4 | 19.63% | 0.97 | 26.02% | 1.06 | 29.86% | 40.0% | 60.0% | 25.9% | fail: cagr 26.02, sh 1.06 |
| 2026-12-04 | d105_126_c19 | H4,H9,H10 | 21.46% | 1.03 | 31.06% | 1.23 | 26.47% | 29.5% | 70.5% | 23.2% | fail: h2 70.5 |
| 2026-12-04 | d105_126_c21 | H4,H9,H10 | 21.46% | 1.03 | 31.06% | 1.23 | 26.46% | 29.5% | 70.5% | 23.2% | fail: h2 70.5 |
| 2026-12-04 | d105_126_k45 | H4,H9 | 22.07% | 1.06 | 26.14% | 1.06 | 26.39% | 25.6% | 74.4% | 28.8% | fail: cagr 26.14, sh 1.06, h2 74.4 |
| 2026-12-04 | d105_126_mp45 | H4,H9 | 22.46% | 1.09 | 26.57% | 1.08 | 28.42% | 32.7% | 67.3% | 25.1% | fail: cagr 26.57, sh 1.08 |
| 2026-12-04 | d105_126_s3_mp45 | H4,H5,H9 | 20.29% | 1.00 | 23.34% | 0.99 | 27.76% | 26.4% | 73.5% | 30.9% | fail: cagr 23.34, sh 0.99, h2 73.5 |
| 2026-12-04 | d105_126_s3_s40 | H4,H5,H9 | 21.55% | 1.07 | 22.72% | 0.99 | 30.17% | 28.6% | 71.4% | 31.0% | fail: cagr 22.72, sh 0.99, dd 30.2, h2 71.4 |
| 2026-12-04 | d105_126_s3_s45 | H4,H5,H9 | 19.94% | 0.99 | 26.22% | 1.07 | 30.96% | 26.5% | 73.5% | 35.5% | fail: cagr 26.22, sh 1.07, dd 31.0, h2 73.5 |
| 2026-12-04 | d105_126_s3_stop20 | H4,H5,H9 | 24.28% | 1.11 | 29.01% | 1.14 | 26.46% | 27.6% | 72.4% | 23.3% | fail: cagr 29.01, sh 1.14, h2 72.4 |
| 2026-12-04 | d105_126_s3_vt45 | H4,H5,H9 | 22.13% | 1.06 | 31.12% | 1.24 | 26.55% | 29.5% | 70.5% | 23.2% | fail: h2 70.5 |
| 2026-12-04 | d105_126_sector3 | H4,H5,H9 | 23.60% | 1.10 | 31.03% | 1.24 | 26.46% | 29.7% | 70.3% | 23.3% | fail: h2 70.3 |
| 2026-12-04 | d105_126_sector4 | H4,H5,H9 | 21.49% | 1.03 | 31.92% | 1.25 | 26.47% | 27.8% | 72.2% | 21.9% | fail: h2 72.2 |
| 2026-12-04 | d105_126_stop19 | H4,H9 | 23.74% | 1.09 | 31.33% | 1.20 | 26.47% | 26.7% | 73.3% | 34.1% | fail: h2 73.3 |
| 2026-12-04 | d105_126_stop22 | H4,H9 | 25.55% | 1.16 | 28.42% | 1.13 | 28.69% | 33.2% | 66.8% | 42.3% | fail: cagr 28.42, sh 1.13 |
| 2026-12-04 | d105_126_tlt | H4,H8,H9 | 22.66% | 1.07 | 27.30% | 1.10 | 29.16% | 37.8% | 62.2% | 25.5% | fail: cagr 27.30, sh 1.10 |
| 2026-12-04 | d63_105_126 | H4,H9 | 21.49% | 1.02 | 30.18% | 1.19 | 26.47% | 31.9% | 68.1% | 28.8% | PASS-V10 |
| 2026-12-04 | d63_105_126_s4_mp45 | H4,H5,H9 | 21.17% | 1.03 | 26.66% | 1.09 | 27.60% | 31.5% | 68.5% | 26.1% | fail: cagr 26.66, sh 1.09 |
| 2026-12-04 | d63_105_126_s4_s45 | H4,H5,H9 | 19.55% | 0.98 | 25.08% | 1.05 | 32.15% | 29.1% | 70.9% | 33.0% | fail: cagr 25.08, sh 1.05, dd 32.1, h2 70.9 |
| 2026-12-04 | d63_105_126_sector3 | H4,H5,H9 | 21.97% | 1.04 | 29.67% | 1.18 | 26.47% | 32.9% | 67.1% | 30.0% | PASS-V10 |
| 2026-12-04 | d63_105_126_sector4 | H4,H5,H9 | 21.52% | 1.02 | 30.13% | 1.19 | 26.47% | 32.0% | 68.0% | 28.9% | PASS-V10 |
| 2026-12-04 | d63_105_126_vt45 | H4,H9 | 19.75% | 0.96 | 30.08% | 1.19 | 26.55% | 32.0% | 68.0% | 28.9% | PASS-V10 |
| 2026-12-04 | d63_126_c19 | H4,H9,H10 | 21.23% | 1.01 | 31.54% | 1.23 | 26.47% | 28.6% | 71.4% | 32.2% | fail: h2 71.4 |
| 2026-12-04 | d63_126_c21 | H4,H9,H10 | 21.05% | 1.01 | 31.58% | 1.24 | 26.46% | 28.6% | 71.4% | 32.2% | fail: h2 71.4 |
| 2026-12-04 | d63_126_mp45 | H4,H9 | 19.65% | 0.98 | 24.41% | 1.02 | 28.17% | 37.9% | 62.1% | 34.2% | fail: cagr 24.41, sh 1.02 |
| 2026-12-04 | d63_126_s3 | H4,H5,H9 | 21.49% | 1.03 | 29.61% | 1.18 | 28.48% | 32.8% | 67.2% | 36.9% | PASS-V10 |
| 2026-12-04 | d63_126_s4 | H4,H5,H9 | 21.25% | 1.02 | 31.64% | 1.24 | 26.47% | 28.4% | 71.6% | 32.0% | fail: h2 71.6 |
| 2026-12-04 | d63_126_s4_c19 | H4,H5,H9,H10 | 21.25% | 1.02 | 31.64% | 1.24 | 26.47% | 28.4% | 71.6% | 32.0% | fail: h2 71.6 |
| 2026-12-04 | d63_126_s4_vt45 | H4,H5,H9 | 19.74% | 0.96 | 32.61% | 1.26 | 26.55% | 27.1% | 72.9% | 33.4% | fail: h2 72.9 |
| 2026-12-04 | d63_126_stop22 | H4,H9 | 26.23% | 1.18 | 27.90% | 1.12 | 26.47% | 32.5% | 67.5% | 27.0% | fail: cagr 27.90, sh 1.12 |
| 2026-12-04 | d63_126_tlt | H4,H8,H9 | 19.55% | 0.95 | 27.29% | 1.10 | 27.92% | 25.5% | 74.5% | 25.7% | fail: cagr 27.29, sh 1.10, h2 74.5 |
| 2026-12-04 | d63_126_vt45 | H4,H9 | 19.59% | 0.96 | 32.52% | 1.26 | 26.55% | 27.3% | 72.7% | 33.6% | fail: h2 72.7 |
| 2026-12-04 | d63_84_105_126 | H4,H9 | 20.77% | 1.00 | 26.68% | 1.09 | 26.47% | 41.1% | 58.9% | 25.1% | fail: cagr 26.68, sh 1.09 |
| 2026-12-04 | d84_105_126 | H4,H9 | 20.82% | 1.01 | 28.83% | 1.14 | 30.28% | 35.0% | 65.0% | 32.1% | fail: cagr 28.83, sh 1.14, dd 30.3 |
| 2026-12-04 | eq | H2 | 20.60% | 1.09 | 28.58% | 1.22 | 23.45% | 20.5% | 79.5% | 27.8% | fail: cagr 28.58, h2 79.5 |
| 2026-12-04 | equal_tg_atr25 | H2,H4,H9 | 17.55% | 0.96 | 15.00% | 0.75 | 32.72% | 70.1% | 29.9% | 45.9% | fail: cagr 15.00, sh 0.75, dd 32.7 |
| 2026-12-04 | g84_a25_s4_atr26 | H4,H5,H9 | 21.94% | 1.07 | 30.05% | 1.18 | 36.95% | 33.2% | 66.8% | 41.9% | fail: cagr 30.05, dd 37.0 |
| 2026-12-04 | g84_a25_s4_atr27 | H4,H5,H9 | 22.45% | 1.09 | 26.08% | 1.05 | 35.70% | 40.0% | 60.0% | 26.8% | fail: cagr 26.08, sh 1.05, dd 35.7 |
| 2026-12-04 | g84_a25_s4_atr28 | H4,H5,H9 | 22.57% | 1.09 | 25.87% | 1.05 | 35.82% | 40.6% | 59.4% | 27.4% | fail: cagr 25.87, sh 1.05, dd 35.8 |
| 2026-12-04 | g84_a25_s4_c15 | H4,H5,H9,H10 | 21.90% | 1.07 | 30.54% | 1.20 | 26.49% | 30.3% | 69.7% | 24.6% | PASS |
| 2026-12-04 | g84_a25_s4_c18 | H4,H5,H9,H10 | 21.92% | 1.07 | 30.51% | 1.20 | 26.48% | 30.4% | 69.6% | 24.6% | PASS |
| 2026-12-04 | g84_a25_s4_c19 | H4,H5,H9,H10 | 21.78% | 1.06 | 30.52% | 1.20 | 26.47% | 30.4% | 69.7% | 24.6% | PASS |
| 2026-12-04 | g84_a25_s4_m63_126 | H1,H4,H5,H9 | 18.44% | 0.89 | 24.70% | 1.00 | 31.39% | 28.4% | 71.6% | 42.0% | fail: cagr 24.70, sh 1.00, dd 31.4, h2 71.6 |
| 2026-12-04 | g84_a25_s4_m84_126 | H1,H4,H5,H9 | 22.99% | 1.04 | 20.52% | 0.87 | 32.96% | 28.7% | 71.3% | 32.5% | fail: cagr 20.52, sh 0.87, dd 33.0, h2 71.3 |
| 2026-12-04 | g84_a25_s4_ms35 | H4,H5,H9 | 20.63% | 1.03 | 26.39% | 1.10 | 27.42% | 37.2% | 62.8% | 38.2% | fail: cagr 26.39, sh 1.10 |
| 2026-12-04 | g84_a25_s4_stop16 | H4,H5,H9 | 22.62% | 1.09 | 25.61% | 1.07 | 31.08% | 31.1% | 68.8% | 32.7% | fail: cagr 25.61, sh 1.07, dd 31.1 |
| 2026-12-04 | g84_a25_s4_stop17 | H4,H5,H9 | 22.27% | 1.08 | 27.81% | 1.12 | 31.82% | 30.6% | 69.4% | 30.3% | fail: cagr 27.81, sh 1.12, dd 31.8 |
| 2026-12-04 | g84_a25_s4_stop19 | H4,H5,H9 | 24.47% | 1.14 | 30.47% | 1.17 | 26.47% | 27.9% | 72.1% | 26.8% | fail: h2 72.1 |
| 2026-12-04 | g84_a25_s4_stop22 | H4,H5,H9 | 26.55% | 1.22 | 29.48% | 1.15 | 26.47% | 30.4% | 69.6% | 29.1% | fail: cagr 29.48, sh 1.15 |
| 2026-12-04 | g84_a25_s4_tlt | H4,H5,H8,H9 | 22.33% | 1.08 | 27.52% | 1.10 | 27.92% | 24.3% | 75.7% | 30.1% | fail: cagr 27.52, sh 1.10, h2 75.7 |
| 2026-12-04 | g84_a25_s4_vt45 | H4,H5,H9 | 22.16% | 1.08 | 30.64% | 1.20 | 26.55% | 30.1% | 69.9% | 24.4% | PASS |
| 2026-12-04 | g84_a25_s5 | H4,H5,H9 | 21.60% | 1.06 | 30.45% | 1.19 | 26.47% | 30.5% | 69.5% | 24.7% | PASS |
| 2026-12-04 | g84_atr25_buf1 | H4,H7,H9 | 24.97% | 1.14 | 21.37% | 0.92 | 32.31% | 27.4% | 72.6% | 35.0% | fail: cagr 21.37, sh 0.92, dd 32.3, h2 72.6 |
| 2026-12-04 | g84_atr25_cad30 | H4,H7,H9 | 24.17% | 1.13 | 22.31% | 0.95 | 34.50% | 39.6% | 60.4% | 31.6% | fail: cagr 22.31, sh 0.95, dd 34.5 |
| 2026-12-04 | g84_atr25_k45 | H4,H9 | 21.36% | 1.06 | 25.91% | 1.05 | 29.24% | 25.1% | 74.9% | 32.2% | fail: cagr 25.91, sh 1.05, h2 74.9 |
| 2026-12-04 | g84_atr25_m105 | H1,H4,H9 | 16.23% | 0.81 | 19.87% | 0.86 | 27.10% | 12.1% | 87.9% | 33.3% | fail: cagr 19.87, sh 0.86, h2 87.9 |
| 2026-12-04 | g84_atr25_m84 | H1,H4,H9 | 19.13% | 0.91 | 27.50% | 1.10 | 28.32% | 23.2% | 76.8% | 34.7% | fail: cagr 27.50, sh 1.10, h2 76.8 |
| 2026-12-04 | g84_atr25_mp45 | H4,H9 | 22.07% | 1.08 | 30.23% | 1.19 | 25.83% | 25.2% | 74.8% | 30.5% | fail: cagr 30.23, h2 74.8 |
| 2026-12-04 | g84_atr25_n4 | H3,H4,H9 | 19.55% | 0.96 | 21.54% | 0.91 | 30.29% | 22.0% | 78.0% | 34.6% | fail: cagr 21.54, sh 0.91, dd 30.3, h2 78.0 |
| 2026-12-04 | g84_atr25_n6 | H3,H4,H9 | 21.43% | 1.04 | 18.22% | 0.82 | 34.77% | 39.9% | 60.1% | 43.4% | fail: cagr 18.22, sh 0.82, dd 34.8 |
| 2026-12-04 | g84_atr25_sector3 | H4,H5,H9 | 24.06% | 1.14 | 27.44% | 1.11 | 29.20% | 31.5% | 68.5% | 27.1% | fail: cagr 27.44, sh 1.11 |
| 2026-12-04 | g84_atr25_sector4 | H4,H5,H9 | 22.03% | 1.07 | 30.53% | 1.20 | 26.47% | 30.3% | 69.7% | 24.6% | PASS |
| 2026-12-04 | g84_atr25_tlt | H4,H8,H9 | 21.88% | 1.07 | 27.75% | 1.11 | 27.92% | 23.9% | 76.1% | 29.6% | fail: cagr 27.75, sh 1.11, h2 76.1 |
| 2026-12-04 | g84_atr25_vt45 | H4,H9 | 21.73% | 1.06 | 30.53% | 1.20 | 26.55% | 30.4% | 69.7% | 24.6% | PASS |
| 2026-12-04 | g84_atr3 | H4 | 21.84% | 1.07 | 28.60% | 1.15 | 28.55% | 33.4% | 66.6% | 25.4% | fail: cagr 28.60, sh 1.15 |
| 2026-12-04 | g84_atr4 | H4,H9 | 25.93% | 1.21 | 24.42% | 0.99 | 34.61% | 33.8% | 66.2% | 39.4% | fail: cagr 24.42, sh 0.99, dd 34.6 |
| 2026-12-04 | m84_atr25 | H1,H9 | 19.58% | 0.92 | 29.33% | 1.14 | 26.87% | 22.8% | 77.2% | 32.3% | fail: cagr 29.33, sh 1.14, h2 77.2 |
| 2026-12-04 | m84_atr4 | H1,H9 | 20.89% | 0.97 | 29.09% | 1.15 | 26.24% | 14.6% | 85.4% | 44.6% | fail: cagr 29.09, sh 1.15, h2 85.4 |
| 2026-12-04 | m84_cad30 | H1,H7 | 15.94% | 0.81 | 20.13% | 0.89 | 33.94% | 26.6% | 73.4% | 33.2% | fail: cagr 20.13, sh 0.89, dd 33.9, h2 73.4 |
| 2026-12-04 | m84_corr15 | H1,H10 | 20.23% | 0.95 | 30.30% | 1.18 | 27.02% | 20.9% | 79.1% | 30.8% | fail: cagr 30.30, h2 79.1 |
| 2026-12-04 | m84_equal | H1,H2 | 17.87% | 0.95 | 22.94% | 1.02 | 31.73% | 45.0% | 55.0% | 34.9% | fail: cagr 22.94, sh 1.02, dd 31.7 |
| 2026-12-04 | m84_tg_atr25 | H1,H4,H9 | 13.09% | 0.69 | 28.83% | 1.14 | 29.03% | 23.2% | 76.8% | 34.4% | fail: cagr 28.83, sh 1.14, h2 76.8 |
| 2026-12-04 | m84_tg_atr4 | H1,H4,H9 | 17.28% | 0.86 | 34.99% | 1.31 | 28.32% | 17.2% | 82.8% | 42.3% | fail: h2 82.8 |
| 2026-12-04 | mom105 | H1 | 14.48% | 0.75 | 27.72% | 1.09 | 25.57% | 23.4% | 76.7% | 29.8% | fail: cagr 27.72, sh 1.09, h2 76.7 |
| 2026-12-04 | mom126b | H1 | 23.52% | 1.08 | 18.63% | 0.81 | 30.20% | 37.2% | 62.8% | 43.0% | fail: cagr 18.63, sh 0.81, dd 30.2 |
| 2026-12-04 | mom12_1 | H1 | 22.13% | 1.04 | 25.99% | 1.03 | 35.16% | 28.1% | 71.8% | 28.9% | fail: cagr 25.99, sh 1.03, dd 35.2, h2 71.8 |
| 2026-12-04 | mom42 | H1 | 8.95% | 0.56 | 19.75% | 0.90 | 33.86% | 18.7% | 81.3% | 26.9% | fail: cagr 19.75, sh 0.90, dd 33.9, h2 81.3 |
| 2026-12-04 | mom84 | H1 | 20.67% | 0.97 | 30.35% | 1.19 | 26.99% | 20.7% | 79.3% | 30.8% | fail: cagr 30.35, h2 79.3 |
| 2026-12-04 | n4 | H3 | 21.58% | 1.03 | 20.77% | 0.89 | 29.49% | 23.5% | 76.5% | 36.5% | fail: cagr 20.77, sh 0.89, h2 76.5 |
| 2026-12-04 | n6 | H3 | 20.40% | 0.98 | 19.66% | 0.86 | 29.26% | 36.7% | 63.3% | 44.0% | fail: cagr 19.66, sh 0.86 |
| 2026-12-04 | n7 | H3 | 19.52% | 0.98 | 18.52% | 0.82 | 31.35% | 46.6% | 53.4% | 41.3% | fail: cagr 18.52, sh 0.82, dd 31.4 |
| 2026-12-04 | n8 | H3 | 23.40% | 1.14 | 21.62% | 0.94 | 30.07% | 38.0% | 62.0% | 33.2% | fail: cagr 21.62, sh 0.94, dd 30.1 |
| 2026-12-04 | rexp | H2 | 19.30% | 0.98 | 17.54% | 0.79 | 28.75% | 39.0% | 61.0% | 34.6% | fail: cagr 17.54, sh 0.79 |
| 2026-12-04 | rsq | H2 | 18.09% | 0.90 | 19.17% | 0.83 | 30.33% | 33.2% | 66.8% | 47.3% | fail: cagr 19.17, sh 0.83, dd 30.3 |
| 2026-12-04 | sector2 | H5 | 27.42% | 1.20 | 22.99% | 0.95 | 31.19% | 36.9% | 63.1% | 33.5% | fail: cagr 22.99, sh 0.95, dd 31.2 |
| 2026-12-04 | sector2_cap40 | H5 | 20.44% | 1.01 | 21.64% | 0.93 | 30.96% | 34.8% | 65.2% | 29.9% | fail: cagr 21.64, sh 0.93, dd 31.0 |
| 2026-12-04 | sector2_cap40_tg | H4,H5 | 21.57% | 1.07 | 23.32% | 0.99 | 34.37% | 27.4% | 72.6% | 36.6% | fail: cagr 23.32, sh 0.99, dd 34.4, h2 72.6 |
| 2026-12-04 | sector2_tg | H4,H5 | 22.93% | 1.07 | 21.94% | 0.92 | 31.19% | 38.6% | 61.4% | 37.5% | fail: cagr 21.94, sh 0.92, dd 31.2 |
| 2026-12-04 | ssq | H2 | 21.16% | 1.01 | 18.40% | 0.82 | 30.82% | 38.7% | 61.3% | 47.7% | fail: cagr 18.40, sh 0.82, dd 30.8 |
| 2026-12-04 | stop15 | H9 | 16.86% | 0.87 | 18.26% | 0.84 | 29.14% | 60.9% | 39.1% | 54.1% | fail: cagr 18.26, sh 0.84, yr 54.1 |
| 2026-12-04 | stop22 | H9 | 23.46% | 1.11 | 26.02% | 1.02 | 30.29% | 22.0% | 78.0% | 43.5% | fail: cagr 26.02, sh 1.02, dd 30.3, h2 78.0 |
| 2026-12-04 | tg126_n4 | H3,H4 | 15.77% | 0.82 | 17.14% | 0.78 | 29.49% | 33.9% | 66.2% | 41.2% | fail: cagr 17.14, sh 0.78 |
| 2026-12-04 | tg126_n5 | H4 | 20.75% | 1.00 | 28.59% | 1.14 | 28.55% | 34.5% | 65.5% | 29.0% | fail: cagr 28.59, sh 1.14 |
| 2026-12-04 | tg126_n6 | H3,H4 | 21.15% | 1.02 | 22.86% | 0.97 | 29.26% | 34.4% | 65.6% | 43.2% | fail: cagr 22.86, sh 0.97 |
| 2026-12-04 | tg126_n7 | H3,H4 | 24.01% | 1.14 | 25.05% | 1.05 | 29.41% | 30.7% | 69.3% | 21.8% | fail: cagr 25.05, sh 1.05 |
| 2026-12-04 | tg126_n8 | H3,H4 | 22.67% | 1.10 | 18.21% | 0.84 | 29.17% | 46.3% | 53.7% | 34.8% | fail: cagr 18.21, sh 0.84 |
| 2026-12-04 | tg252_n5 | H4 | 19.05% | 0.95 | 24.46% | 1.02 | 28.46% | 38.3% | 61.7% | 31.8% | fail: cagr 24.46, sh 1.02 |
| 2026-12-04 | tg63_n5 | H4 | 16.02% | 0.84 | 26.39% | 1.08 | 28.55% | 41.3% | 58.7% | 27.9% | fail: cagr 26.39, sh 1.08 |
| 2026-12-04 | tg_atr25 | H4,H9 | 21.57% | 1.03 | 32.78% | 1.27 | 26.46% | 28.8% | 71.2% | 34.5% | fail: h2 71.2 |
| 2026-12-04 | tg_atr25_blend84_105 | H1,H4,H9 | 17.33% | 0.84 | 24.43% | 1.00 | 34.55% | 37.9% | 62.1% | 33.1% | fail: cagr 24.43, sh 1.00, dd 34.5 |
| 2026-12-04 | tg_atr25_blend84_126 | H1,H4,H9 | 25.01% | 1.13 | 20.07% | 0.87 | 29.19% | 31.1% | 68.9% | 30.8% | fail: cagr 20.07, sh 0.87 |
| 2026-12-04 | tg_atr25_buf1 | H4,H7,H9 | 18.62% | 0.91 | 26.71% | 1.09 | 27.21% | 17.8% | 82.2% | 37.2% | fail: cagr 26.71, sh 1.09, h2 82.2 |
| 2026-12-04 | tg_atr25_c18 | H4,H9,H10 | 21.57% | 1.03 | 32.80% | 1.27 | 26.47% | 28.8% | 71.2% | 34.5% | fail: h2 71.2 |
| 2026-12-04 | tg_atr25_c19 | H4,H9,H10 | 21.58% | 1.03 | 32.94% | 1.27 | 26.47% | 28.5% | 71.5% | 34.8% | fail: h2 71.5 |
| 2026-12-04 | tg_atr25_c21 | H4,H9,H10 | 21.58% | 1.03 | 28.88% | 1.14 | 30.71% | 35.6% | 64.4% | 32.9% | fail: cagr 28.88, sh 1.14, dd 30.7 |
| 2026-12-04 | tg_atr25_c21_s45 | H4,H5,H9,H10 | 20.05% | 0.99 | 23.01% | 0.99 | 28.45% | 35.5% | 64.5% | 38.2% | fail: cagr 23.01, sh 0.99 |
| 2026-12-04 | tg_atr25_c22 | H4,H9,H10 | 21.19% | 1.02 | 28.91% | 1.14 | 30.60% | 35.5% | 64.5% | 32.8% | fail: cagr 28.91, sh 1.14, dd 30.6 |
| 2026-12-04 | tg_atr25_c22_s45 | H4,H5,H9,H10 | 19.98% | 0.99 | 22.96% | 0.99 | 28.47% | 35.6% | 64.4% | 38.3% | fail: cagr 22.96, sh 0.99 |
| 2026-12-04 | tg_atr25_c22_stop20 | H4,H9,H10 | 25.58% | 1.16 | 29.61% | 1.13 | 26.99% | 27.4% | 72.6% | 23.5% | fail: cagr 29.61, sh 1.13, h2 72.6 |
| 2026-12-04 | tg_atr25_c22_stop22 | H4,H9,H10 | 26.37% | 1.19 | 27.41% | 1.09 | 27.46% | 35.7% | 64.3% | 28.7% | fail: cagr 27.41, sh 1.09 |
| 2026-12-04 | tg_atr25_c23 | H4,H9,H10 | 21.29% | 1.02 | 28.94% | 1.14 | 30.60% | 35.4% | 64.6% | 32.9% | fail: cagr 28.94, sh 1.14, dd 30.6 |
| 2026-12-04 | tg_atr25_c24 | H4,H9,H10 | 21.58% | 1.03 | 28.92% | 1.14 | 30.60% | 35.5% | 64.5% | 32.8% | fail: cagr 28.92, sh 1.14, dd 30.6 |
| 2026-12-04 | tg_atr25_cad30 | H4,H7,H9 | 20.41% | 0.99 | 22.22% | 0.95 | 35.10% | 39.2% | 60.8% | 30.7% | fail: cagr 22.22, sh 0.95, dd 35.1 |
| 2026-12-04 | tg_atr25_corr15 | H4,H9,H10 | 21.47% | 1.03 | 33.06% | 1.27 | 26.49% | 28.6% | 71.4% | 34.7% | fail: h2 71.4 |
| 2026-12-04 | tg_atr25_corr25 | H4,H9,H10 | 21.54% | 1.03 | 28.92% | 1.14 | 30.60% | 35.5% | 64.5% | 32.8% | fail: cagr 28.92, sh 1.14, dd 30.6 |
| 2026-12-04 | tg_atr25_dual105_126 | H4,H9 | 21.46% | 1.03 | 31.06% | 1.23 | 26.47% | 29.5% | 70.5% | 23.2% | fail: h2 70.5 |
| 2026-12-04 | tg_atr25_dual42_126 | H4,H9 | 22.67% | 1.09 | 18.92% | 0.84 | 27.69% | 35.5% | 64.5% | 42.5% | fail: cagr 18.92, sh 0.84 |
| 2026-12-04 | tg_atr25_dual63_126 | H4,H9 | 21.22% | 1.01 | 31.54% | 1.23 | 26.47% | 28.6% | 71.4% | 32.2% | fail: h2 71.4 |
| 2026-12-04 | tg_atr25_dual63_84_126 | H4,H9 | 21.48% | 1.03 | 25.83% | 1.06 | 27.85% | 44.3% | 55.7% | 24.9% | fail: cagr 25.83, sh 1.06 |
| 2026-12-04 | tg_atr25_dual84_126 | H4,H9 | 21.88% | 1.05 | 25.79% | 1.06 | 30.07% | 43.2% | 56.8% | 24.9% | fail: cagr 25.79, sh 1.06, dd 30.1 |
| 2026-12-04 | tg_atr25_dual84_126_sector3 | H4,H5,H9 | 23.84% | 1.11 | 25.83% | 1.07 | 29.04% | 43.6% | 56.4% | 25.1% | fail: cagr 25.83, sh 1.07 |
| 2026-12-04 | tg_atr25_dual84_126_sector4 | H4,H5,H9 | 21.84% | 1.05 | 25.85% | 1.06 | 30.07% | 43.0% | 57.0% | 24.8% | fail: cagr 25.85, sh 1.06, dd 30.1 |
| 2026-12-04 | tg_atr25_dual84_126_tlt | H4,H8,H9 | 19.42% | 0.94 | 27.25% | 1.10 | 27.91% | 26.6% | 73.3% | 25.1% | fail: cagr 27.25, sh 1.10, h2 73.3 |
| 2026-12-04 | tg_atr25_equal | H2,H4,H9 | 17.55% | 0.96 | 15.00% | 0.75 | 32.72% | 70.1% | 29.9% | 45.9% | fail: cagr 15.00, sh 0.75, dd 32.7 |
| 2026-12-04 | tg_atr25_g84_c19 | H4,H9,H10 | 21.51% | 1.06 | 30.43% | 1.19 | 26.47% | 30.5% | 69.5% | 24.8% | PASS |
| 2026-12-04 | tg_atr25_g84_c21 | H4,H9,H10 | 21.60% | 1.06 | 30.44% | 1.19 | 26.46% | 30.5% | 69.5% | 24.8% | PASS |
| 2026-12-04 | tg_atr25_g84_stop19 | H4,H9 | 23.99% | 1.13 | 30.65% | 1.17 | 26.47% | 27.6% | 72.4% | 26.5% | fail: h2 72.4 |
| 2026-12-04 | tg_atr25_g84_stop22 | H4,H9 | 26.56% | 1.22 | 29.34% | 1.15 | 26.47% | 30.7% | 69.3% | 29.3% | fail: cagr 29.34, sh 1.15 |
| 2026-12-04 | tg_atr25_gate105 | H4,H9 | 22.70% | 1.09 | 28.45% | 1.14 | 27.68% | 33.6% | 66.4% | 28.9% | fail: cagr 28.45, sh 1.14 |
| 2026-12-04 | tg_atr25_gate252 | H4,H9 | 20.31% | 1.00 | 24.92% | 1.05 | 25.30% | 38.1% | 61.9% | 31.4% | fail: cagr 24.92, sh 1.05 |
| 2026-12-04 | tg_atr25_gate63 | H4,H9 | 18.10% | 0.92 | 28.66% | 1.14 | 29.19% | 36.1% | 63.9% | 30.8% | fail: cagr 28.66, sh 1.14 |
| 2026-12-04 | tg_atr25_gate84 | H4,H9 | 21.60% | 1.06 | 30.45% | 1.19 | 26.47% | 30.5% | 69.5% | 24.7% | PASS |
| 2026-12-04 | tg_atr25_k40 | H4,H9 | 21.16% | 1.02 | 25.92% | 1.05 | 29.29% | 34.6% | 65.4% | 31.3% | fail: cagr 25.92, sh 1.05 |
| 2026-12-04 | tg_atr25_k45 | H4,H9 | 22.26% | 1.06 | 23.15% | 0.96 | 29.37% | 31.3% | 68.7% | 33.2% | fail: cagr 23.15, sh 0.96 |
| 2026-12-04 | tg_atr25_m105 | H1,H4,H9 | 14.76% | 0.76 | 22.80% | 0.95 | 29.61% | 29.9% | 70.2% | 31.2% | fail: cagr 22.80, sh 0.95, h2 70.2 |
| 2026-12-04 | tg_atr25_m126 | H1,H4,H9 | 21.77% | 1.03 | 24.39% | 0.98 | 26.65% | 27.9% | 72.0% | 26.7% | fail: cagr 24.39, sh 0.98, h2 72.0 |
| 2026-12-04 | tg_atr25_m63 | H1,H4,H9 | 21.57% | 1.03 | 32.78% | 1.27 | 26.46% | 28.8% | 71.2% | 34.5% | fail: h2 71.2 |
| 2026-12-04 | tg_atr25_mp40 | H4,H9 | 20.87% | 1.02 | 23.92% | 1.03 | 31.58% | 35.5% | 64.5% | 36.6% | fail: cagr 23.92, sh 1.03, dd 31.6 |
| 2026-12-04 | tg_atr25_mp45 | H4,H9 | 19.87% | 0.99 | 26.70% | 1.08 | 30.62% | 33.4% | 66.6% | 33.9% | fail: cagr 26.70, sh 1.08, dd 30.6 |
| 2026-12-04 | tg_atr25_ms40 | H4,H9 | 18.26% | 0.94 | 18.95% | 0.86 | 38.00% | 72.0% | 28.0% | 53.2% | fail: cagr 18.95, sh 0.86, dd 38.0, yr 53.2 |
| 2026-12-04 | tg_atr25_ms50 | H4,H9 | 16.78% | 0.90 | 19.59% | 0.89 | 28.96% | 48.5% | 51.5% | 45.0% | fail: cagr 19.59, sh 0.89 |
| 2026-12-04 | tg_atr25_n4 | H3,H4,H9 | 18.51% | 0.92 | 21.52% | 0.91 | 30.17% | 21.8% | 78.2% | 32.0% | fail: cagr 21.52, sh 0.91, dd 30.2, h2 78.2 |
| 2026-12-04 | tg_atr25_n6 | H3,H4,H9 | 21.07% | 1.02 | 17.96% | 0.83 | 33.15% | 62.4% | 37.6% | 42.2% | fail: cagr 17.96, sh 0.83, dd 33.1 |
| 2026-12-04 | tg_atr25_n7 | H3,H4,H9 | 21.88% | 1.06 | 18.96% | 0.86 | 31.43% | 54.3% | 45.7% | 37.7% | fail: cagr 18.96, sh 0.86, dd 31.4 |
| 2026-12-04 | tg_atr25_n7_sector3 | H3,H4,H5,H9 | 20.24% | 0.99 | 21.45% | 0.93 | 35.14% | 42.3% | 57.7% | 39.5% | fail: cagr 21.45, sh 0.93, dd 35.1 |
| 2026-12-04 | tg_atr25_n7_sector4 | H3,H4,H5,H9 | 22.48% | 1.09 | 24.03% | 1.00 | 27.90% | 35.5% | 64.5% | 23.9% | fail: cagr 24.03, sh 1.00 |
| 2026-12-04 | tg_atr25_n8 | H3,H4,H9 | 23.33% | 1.13 | 18.27% | 0.84 | 31.59% | 47.6% | 52.4% | 39.0% | fail: cagr 18.27, sh 0.84, dd 31.6 |
| 2026-12-04 | tg_atr25_n8_sector4 | H3,H4,H5,H9 | 21.37% | 1.07 | 14.83% | 0.72 | 36.71% | 67.6% | 32.4% | 49.3% | fail: cagr 14.83, sh 0.72, dd 36.7 |
| 2026-12-04 | tg_atr25_rexp | H2,H4,H9 | 16.24% | 0.86 | 14.25% | 0.68 | 27.83% | 40.2% | 59.8% | 45.0% | fail: cagr 14.25, sh 0.68 |
| 2026-12-04 | tg_atr25_rsq | H2,H4,H9 | 18.45% | 0.93 | 21.66% | 0.92 | 28.03% | 24.0% | 76.0% | 37.6% | fail: cagr 21.66, sh 0.92, h2 76.0 |
| 2026-12-04 | tg_atr25_s40 | H4,H5,H9 | 21.46% | 1.08 | 24.10% | 1.05 | 27.96% | 26.9% | 73.1% | 29.4% | fail: cagr 24.10, sh 1.05, h2 73.1 |
| 2026-12-04 | tg_atr25_s45 | H4,H5,H9 | 20.05% | 0.99 | 23.07% | 1.00 | 28.46% | 35.4% | 64.6% | 38.0% | fail: cagr 23.07, sh 1.00 |
| 2026-12-04 | tg_atr25_s48 | H4,H5,H9 | 22.03% | 1.06 | 24.05% | 1.01 | 28.52% | 39.7% | 60.3% | 35.6% | fail: cagr 24.05, sh 1.01 |
| 2026-12-04 | tg_atr25_s49 | H4,H5,H9 | 21.54% | 1.03 | 28.71% | 1.14 | 29.97% | 36.1% | 63.9% | 33.0% | fail: cagr 28.71, sh 1.14 |
| 2026-12-04 | tg_atr25_sector2 | H4,H5,H9 | 23.60% | 1.09 | 24.50% | 1.00 | 29.16% | 34.1% | 65.9% | 39.3% | fail: cagr 24.50, sh 1.00 |
| 2026-12-04 | tg_atr25_sector3 | H4,H5,H9 | 24.20% | 1.12 | 26.46% | 1.08 | 29.40% | 41.8% | 58.2% | 25.4% | fail: cagr 26.46, sh 1.08 |
| 2026-12-04 | tg_atr25_sector4 | H4,H5,H9 | 21.60% | 1.03 | 33.64% | 1.29 | 26.46% | 27.2% | 72.8% | 32.6% | fail: h2 72.8 |
| 2026-12-04 | tg_atr25_stop15 | H4,H9 | 19.30% | 0.94 | 19.58% | 0.88 | 33.50% | 58.8% | 41.2% | 59.0% | fail: cagr 19.58, sh 0.88, dd 33.5, yr 59.0 |
| 2026-12-04 | tg_atr25_stop19 | H4,H9 | 23.92% | 1.10 | 29.40% | 1.15 | 26.46% | 28.8% | 71.2% | 23.7% | fail: cagr 29.40, sh 1.15, h2 71.2 |
| 2026-12-04 | tg_atr25_stop20 | H4,H9 | 25.58% | 1.16 | 29.00% | 1.12 | 26.99% | 26.9% | 73.1% | 23.6% | fail: cagr 29.00, sh 1.12, h2 73.1 |
| 2026-12-04 | tg_atr25_stop21 | H4,H9 | 26.81% | 1.21 | 26.59% | 1.08 | 26.46% | 32.0% | 68.0% | 27.3% | fail: cagr 26.59, sh 1.08 |
| 2026-12-04 | tg_atr25_stop22 | H4,H9 | 26.68% | 1.20 | 28.47% | 1.14 | 26.46% | 33.7% | 66.3% | 27.0% | fail: cagr 28.47, sh 1.14 |
| 2026-12-04 | tg_atr25_tlt | H4,H8,H9 | 19.58% | 0.95 | 24.48% | 1.00 | 27.92% | 30.6% | 69.4% | 31.4% | fail: cagr 24.48, sh 1.00 |
| 2026-12-04 | tg_atr25_vc50 | H4,H9 | 21.57% | 1.03 | 32.78% | 1.27 | 26.46% | 28.8% | 71.2% | 34.5% | fail: h2 71.2 |
| 2026-12-04 | tg_atr25_vc70 | H4,H9 | 21.57% | 1.03 | 32.78% | 1.27 | 26.46% | 28.8% | 71.2% | 34.5% | fail: h2 71.2 |
| 2026-12-04 | tg_atr25_vt35 | H4,H9 | 19.67% | 0.95 | 23.58% | 0.98 | 29.35% | 31.1% | 68.9% | 32.6% | fail: cagr 23.58, sh 0.98 |
| 2026-12-04 | tg_atr25_vt45 | H4,H9 | 21.89% | 1.04 | 28.81% | 1.14 | 31.05% | 35.7% | 64.3% | 33.1% | fail: cagr 28.81, sh 1.14, dd 31.1 |
| 2026-12-04 | tg_atr3_dual84_126 | H4 | 20.52% | 0.99 | 27.72% | 1.11 | 30.65% | 34.7% | 65.3% | 35.3% | fail: cagr 27.72, sh 1.11, dd 30.6 |
| 2026-12-04 | tg_atr4 | H4,H9 | 20.40% | 0.98 | 24.78% | 1.01 | 29.95% | 32.4% | 67.6% | 36.0% | fail: cagr 24.78, sh 1.01 |
| 2026-12-04 | tg_cad30 | H4,H7 | 16.98% | 0.85 | 21.82% | 0.96 | 27.18% | 37.7% | 62.3% | 31.4% | fail: cagr 21.82, sh 0.96 |
| 2026-12-04 | tg_corr15 | H4,H10 | 20.70% | 1.00 | 23.12% | 0.96 | 31.19% | 46.5% | 53.5% | 26.2% | fail: cagr 23.12, sh 0.96, dd 31.2 |
| 2026-12-04 | tg_equal | H2,H4 | 17.58% | 0.98 | 23.53% | 1.06 | 31.42% | 32.6% | 67.4% | 26.4% | fail: cagr 23.53, sh 1.06, dd 31.4 |
| 2026-12-04 | tg_sector2 | H4,H5 | 22.93% | 1.07 | 21.94% | 0.92 | 31.19% | 38.6% | 61.4% | 37.5% | fail: cagr 21.94, sh 0.92, dd 31.2 |
| 2026-12-04 | tg_stop22 | H4,H9 | 25.73% | 1.16 | 25.83% | 1.02 | 29.59% | 28.8% | 71.2% | 31.5% | fail: cagr 25.83, sh 1.02, h2 71.2 |
| 2026-12-04 | tg_tlt | H4,H8 | 21.08% | 1.01 | 29.48% | 1.16 | 29.28% | 30.4% | 69.5% | 27.3% | fail: cagr 29.48, sh 1.16 |
| 2026-12-04 | tg_tlt_atr4 | H4,H8,H9 | 19.80% | 0.96 | 25.46% | 1.03 | 29.28% | 31.7% | 68.3% | 34.6% | fail: cagr 25.46, sh 1.03 |
| 2026-12-04 | tg_tlt_c21 | H4,H8,H10 | 21.08% | 1.01 | 27.17% | 1.09 | 29.28% | 37.1% | 62.9% | 22.1% | fail: cagr 27.17, sh 1.09 |
| 2026-12-04 | tg_tlt_cad30 | H4,H7,H8 | 17.24% | 0.86 | 22.19% | 0.95 | 33.62% | 35.2% | 64.8% | 36.2% | fail: cagr 22.19, sh 0.95, dd 33.6 |
| 2026-12-04 | tg_tlt_sector2 | H4,H5,H8 | 23.16% | 1.08 | 22.63% | 0.95 | 31.89% | 35.4% | 64.6% | 31.7% | fail: cagr 22.63, sh 0.95, dd 31.9 |
| 2026-12-04 | tg_tlt_stop22 | H4,H8,H9 | 23.57% | 1.09 | 26.29% | 1.04 | 30.31% | 28.8% | 71.2% | 31.1% | fail: cagr 26.29, sh 1.04, dd 30.3, h2 71.2 |
| 2026-12-04 | volrank | H6 | 11.05% | 0.77 | 10.04% | 0.60 | 28.35% | 53.2% | 46.8% | 27.4% | fail: cagr 10.04, sh 0.60 |
| 2026-12-04 | volrank_tg | H4,H6 | 8.17% | 0.61 | 11.59% | 0.68 | 24.23% | 45.9% | 54.1% | 28.9% | fail: cagr 11.59, sh 0.68 |
| 2026-12-04 | w_105_tg | H1,H4 | 15.57% | 0.79 | 27.80% | 1.09 | 26.47% | 23.6% | 76.4% | 30.4% | fail: cagr 27.80, sh 1.09, h2 76.4 |
| 2026-12-04 | w_126_tg | H1,H4 | 22.41% | 1.05 | 22.07% | 0.93 | 30.02% | 28.1% | 71.9% | 31.8% | fail: cagr 22.07, sh 0.93, dd 30.0, h2 71.9 |
| 2026-12-04 | w_12_1_tg | H1,H4 | 19.26% | 0.95 | 19.37% | 0.83 | 32.87% | 38.1% | 61.9% | 35.1% | fail: cagr 19.37, sh 0.83, dd 32.9 |
| 2026-12-04 | w_42_tg | H1,H4 | 9.96% | 0.61 | 18.01% | 0.86 | 28.86% | 34.9% | 65.1% | 25.0% | fail: cagr 18.01, sh 0.86 |
| 2026-12-04 | w_84_tg | H1,H4 | 13.90% | 0.74 | 30.54% | 1.20 | 28.32% | 21.5% | 78.5% | 32.1% | fail: h2 78.5 |
| 2026-12-04 | w_blend63126_tg | H1,H4 | 21.31% | 0.99 | 21.01% | 0.90 | 29.34% | 23.6% | 76.3% | 44.7% | fail: cagr 21.01, sh 0.90, h2 76.3 |

---

## 10. Barbell (core + tactical)

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-stocks`.
No commits, pushes, orders or credentials were touched. V10.1 and all
execution/broker/risk/settings code remain unchanged.

> **Survivorship-bias caveat:** every stock row below uses
> `data/yahoo_stocks/`, i.e. today's surviving large-cap set. The tactical
> sleeve is evaluated on the same biased snapshot as the core, so its absolute
> return is not an investable expectation. The earlier unbiased ETF
> cross-check of the same core rules produced only 5.64% OOS CAGR.

### 10.1 What was implemented

The single 5-name book is split into two fixed sleeves inside one simulator
and one shared cost model:

- **Core sleeve:** the V11S-M5R rules unchanged — 5 names, 63-session
  momentum, 21-session selection cadence, rank weighting, absolute trend gate
  (`close > SMA200` and 84-session return > 0), ATR 2.5x, max 4 names/sector,
  18% trailing stop.
- **Tactical sleeve:** equal-weight 3-5 names, re-ranked daily (`c1`) or every
  two sessions (`c2`), 7-session hold, 5% tactical stop, 20-session-high
  breakout / 5-day reversal / 10-session momentum / 10-session drift after a
  20-session high.

The split is a fixed fraction of gross: a 60/40 variant gives the core 60% of
the total gross budget and the tactical sleeve 40%; 50/50 is the same at half
each. `cash_only=True`, `max_gross=1.0`, `max_position_weight=0.50`, default
breacher and `regime_steps` are preserved. Core `min_positions` remains 5 and
the tactical palette is 3-5 names. The simulator still uses session-N close
decisions and session-N+1 open fills; the tactical hold and stop countdown are
evaluated on the close and executed on the next open, like every other exit.

Two control runs isolate the sleeve. They keep the same 60/40 or 50/50 split
but park the tactical slice in cash (`tactical_rule="none"`), so the difference
between a barbell row and its control is the tactical sleeve itself.

### 10.2 Variant table

All rows are the stock snapshot, 2019-2026 OOS, $250,000 initial capital,
shared cost model. `c1` = daily re-rank, `c2` = every two sessions. Cost is
the OOS total in dollars and as a percentage of initial capital. Gate lines are
OOS CAGR >= 29.48%, OOS Sharpe >= 1.00, OOS MaxDD <= 30%, IS CAGR >= 7.90%,
both OOS halves positive and no year worse than -15%.

| Split | Tactical rule | Rank | IS CAGR | OOS CAGR | Sharpe | MaxDD | Turnover | OOS cost | Cost/init | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 60/40 | 20-session breakout | c1 | 17.38% | 12.65% | 0.69 | 28.49% | 40.82x | $86,497 | 34.60% | fail: CAGR, Sharpe, year |
| 50/50 | 20-session breakout | c1 | 17.38% | 11.90% | 0.67 | 33.48% | 44.55x | $96,754 | 38.70% | fail: CAGR, Sharpe, DD, year |
| 60/40 | 20-session breakout | c2 | 18.06% | 14.60% | 0.77 | 29.58% | 38.96x | $86,462 | 34.58% | fail: CAGR, Sharpe, year |
| 50/50 | 20-session breakout | c2 | 15.58% | 9.92% | 0.59 | 33.94% | 44.49x | $79,803 | 31.92% | fail: CAGR, Sharpe, DD, year |
| 60/40 | 5-day reversal | c1 | 18.75% | 21.59% | 1.00 | 26.00% | 38.66x | $119,769 | 47.91% | fail: CAGR, year |
| 50/50 | 5-day reversal | c1 | 19.87% | 17.88% | 0.91 | 24.20% | 43.57x | $115,305 | 46.12% | fail: CAGR, Sharpe, year |
| **60/40** | **5-day reversal** | **c2** | **18.73%** | **21.73%** | **1.01** | **23.73%** | **41.71x** | **$117,030** | **46.81%** | **fail: CAGR only** |
| 50/50 | 5-day reversal | c2 | 17.14% | 19.52% | 0.96 | 29.08% | 45.88x | $134,332 | 53.73% | fail: CAGR, Sharpe, year |
| 60/40 | 10-session momentum | c1 | 19.75% | 14.56% | 0.74 | 34.19% | 36.64x | $84,006 | 33.60% | fail: CAGR, Sharpe, DD, year |
| 50/50 | 10-session momentum | c1 | 19.80% | 17.44% | 0.89 | 22.89% | 39.97x | $92,068 | 36.83% | fail: CAGR, Sharpe |
| 60/40 | 10-session momentum | c2 | 22.66% | 15.96% | 0.80 | 31.87% | 37.99x | $94,874 | 37.95% | fail: CAGR, Sharpe, DD |
| 50/50 | 10-session momentum | c2 | 20.21% | 20.87% | 0.99 | 22.37% | 47.19x | $125,951 | 50.38% | fail: CAGR, Sharpe |
| 60/40 | drift after 20-day high | c1 | 19.52% | 17.32% | 0.87 | 29.93% | 40.16x | $109,223 | 43.69% | fail: CAGR, Sharpe, year |
| 50/50 | drift after 20-day high | c1 | 16.13% | 15.04% | 0.82 | 24.20% | 42.73x | $95,404 | 38.16% | fail: CAGR, Sharpe |
| 60/40 | drift after 20-day high | c2 | 18.65% | 13.69% | 0.73 | 31.57% | 38.93x | $81,905 | 32.76% | fail: CAGR, Sharpe, DD, year |
| 50/50 | drift after 20-day high | c2 | 15.73% | 13.86% | 0.78 | 34.09% | 43.40x | $96,327 | 38.53% | fail: CAGR, Sharpe, DD, year |
| 60/40 | control: core + cash | - | 15.91% | 15.21% | 0.84 | 23.86% | 17.11x | $35,700 | 14.28% | control |
| 50/50 | control: core + cash | - | 14.86% | 15.07% | 0.93 | 19.60% | 16.21x | $31,687 | 12.67% | control |

The best barbell is **60/40, 5-day reversal, every two sessions**. It is the
only variant that clears every non-CAGR line: IS 18.73%, OOS Sharpe 1.01,
OOS MaxDD 23.73%, both halves positive, worst year -13.81%, largest year share
23.30%. It still misses the OOS CAGR floor by 7.75 points (21.73% vs 29.48%)
and is 8.84 points below the measured M5R single-book (30.57%).

### 10.3 Year-by-year, best barbell vs V10.1 vs M5R

V10.1 yearly returns are the full-run reference in
`docs/strategy_v11_backtest.md` (2019-2026); V10.1's OOS CAGR is 29.48%. The
M5R column is the measured single-book baseline on the current stock snapshot
(30.57% OOS). Beat/lose is barbell versus V10.1 for that year.

| Year | Barbell 60/40 reversal c2 | M5R single book | V10.1 | Beat/lose vs V10.1 | Barbell Sharpe | Barbell MaxDD |
|---|---:|---:|---:|---|---:|---:|
| 2019 | 26.91% | 21.46% | +38.63% | lose | 1.60 | 11.52% |
| 2020 | 68.42% | 103.46% | +54.30% | beat | 1.81 | 23.73% |
| 2021 | 19.40% | 27.64% | +66.78% | lose | 0.90 | 12.07% |
| 2022 | -13.81% | 1.17% | -22.11% | beat | -1.55 | 15.04% |
| 2023 | 25.47% | 55.58% | +100.18% | lose | 1.36 | 12.33% |
| 2024 | 24.77% | 12.47% | +56.90% | lose | 1.15 | 14.11% |
| 2025 | 24.54% | 20.32% | +1.47% | beat | 1.18 | 12.82% |
| 2026 | 10.20% | 22.32% | -14.05% | beat | 0.51 | 23.53% |

The barbell beats V10.1 in four years and loses in four, but it is far less
concentrated than either the M5R book or V10.1. Its first half (2019-2022)
contributes +$299,907 (32.2%) and the second half +$631,624 (67.8%), both
positive. The 2022 loss is -13.81%, inside the -15% line; every other year is
positive.

### 10.4 Turnover and cost drag

The tactical sleeve is expensive and the result must be read net of that cost:

| Variant | OOS turnover | OOS cost | Cost/initial | Cost/year |
|---|---:|---:|---:|---:|
| M5R single book | 21.42x | $91,271 | 36.51% | 4.61% |
| Best barbell 60/40 reversal c2 | 41.71x | $117,030 | 46.81% | 5.90% |
| Control core+cash 60/40 | 17.11x | $35,700 | 14.28% | 1.80% |

The barbell roughly doubles turnover versus the single book and spends about
$25.8k more OOS cost than M5R, almost all of it the tactical sleeve's extra
slippage. Versus its own core+cash control it spends $81,330 more over the
7.9-year OOS window. Short-term trading is not free: the raw tactical sleeve
must overcome ~4 points of extra annual cost before it contributes anything.

### 10.5 Verdict

**Does the tactical sleeve add net return after costs?** Yes at the sleeve
level, but not enough to make the barbell competitive.

- The best barbell's core+cash control at the same 60/40 split earns 15.21%
  OOS CAGR with a 0.84 Sharpe and 23.86% MaxDD. Adding the 5-day-reversal
  tactical sleeve lifts that to 21.73% CAGR, 1.01 Sharpe and 23.73% MaxDD.
  That is **+6.52 CAGR points and +0.17 Sharpe after the shared cost model**,
  so the tactical rule pays for its own spreads and impact and adds net return
  over the cash alternative.
- The tactical sleeve alone earns only 13.59% OOS CAGR (Sharpe 0.80, 30.51%
  MaxDD) versus 30.57% for the core. Moving 40% of capital from the core to a
  13.6% sleeve necessarily dilutes the book: the 60/40 barbell lands at 21.73%
  and the 50/50 variants are lower still. No split can reach the 29.48% floor
  unless the tactical rule itself approaches the core's return.
- **No barbell variant passes the promotion gate.** The best one fails only
  OOS CAGR (21.73% vs 29.48%), and it also does not beat the M5R single-book
  baseline (30.57%). The single 5-name 63-session momentum book remains better
  than every core+tactical split tested.

**Recommendation:** keep the M5R single book for this track; do not implement
the tactical sleeve for paper or live trading. The sleeve is a genuine net
contributor against cash, but the barbell is a return-dilutive way to own it.
A future test would need a tactical rule whose standalone OOS CAGR is close to
the core's before a capital split can clear the gate. All results remain
research-only on a survivorship-biased snapshot.

### 10.6 Reproduction

```bash
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":true,"max_gross":1.0,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_weights":[0.0,1.0,0.0,0.0],"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":4,"tactical_enabled":true,"tactical_weight":0.40,"tactical_rule":"reversal","tactical_positions":5,"tactical_rebalance_sessions":2,"tactical_hold_sessions":7,"tactical_stop_pct":0.05}' \
  --output /tmp/barbell_best.json
```

Replace `tactical_rule` with `breakout`, `momentum10`, `earnings_drift` or
`none` (control), and `tactical_weight` with 0.40 or 0.50. The runner only
reads the committed CSVs; it never downloads data and never trades.

The targeted V11 suite grew from 42 to 47 tests to pin tactical rule ranking,
fixed-sleeve sizing, hold/stop/cadence state and the cash-only gross split. On
2026-12-05 in this worktree the targeted suite passed 47 tests and the guarded
gate passed (`check`, `makemigrations --check`, full `trading portfolio`).

---

## 11. Return frontier

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-stocks`.
No commits, pushes, orders or credentials were touched. V10.1, the broker
adapter, settings and the live execution path are unchanged. The only engine
change is to the V11 **research** simulator's gross reconciliation: a
configured `max_gross` above 1.0 is now actually reachable, the debit cash
balance is charged the pinned margin rate, and an open gap that pushes the
book over the hard cap triggers a small open-mark trim.

> **Survivorship-bias caveat:** every stock row in this section uses
> `data/yahoo_stocks/`, i.e. today's surviving large-cap set. The absolute
> stock returns are upward-biased by construction and are not an investable
> expectation. The unbiased 17-ETF cross-check of the same winning rules is
> reported in section 11.4 and is far lower.

### 11.1 Method

Fixed grid, each cell run once deterministically on the pinned snapshots:

- `max_gross` in {1.00, 1.25, 1.50, 2.00}
- breadth (`target_positions` = `min_positions`) in {3, 5, 8}
- momentum lookback in {63, 105, 126} sessions
- default `regime_steps` retained: RISK_ON uses the full regime-scaled gross,
  the brake steps through 0.75x / 0.50x / 0.25x as SPY moves below its SMA200,
  and the extreme branch forces 0. The DEFENSIVE label coincides with the
  0.50x rung and EXTREME with 0.
- M5R absolute trend gate (`close > SMA200` and 84-session return > 0),
  ATR 2.5x stop, 18% trailing stop, max 4 names per sector, 50% sector cap,
  50% per-name cap, 21-session selection and rebalance cadence, rank
  weighting, 40% vol target, 60% vol cap, default 12% breaker / 5% recovery.

Promotable rows use `max_gross <= 1.25` and `margin_limit <= 0.25`. The
1.50x and 2.00x rows are diagnostics and raise `margin_limit` to 0.50 and
1.00 respectively so the requested gross is reachable; they are labelled
non-promotable regardless of their metrics. No leveraged ETFs are held.

Cost drag is the OOS cost model total as a percentage of initial capital,
with the annualised figure in parentheses. Turnover is the OOS annualised
figure. "Years > V10.1" counts the OOS calendar years whose return exceeds
the locked V10.1 yearly reference (2019 +38.63%, 2020 +54.30%, 2021 +66.78%,
2022 -22.11%, 2023 +100.18%, 2024 +56.90%, 2025 +1.47%, 2026 -14.05%).

### 11.2 Full grid (all 36 rows)

| max_gross | breadth | lookback | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Calmar | Ann. turnover | Cost drag % init (per yr) | Years > V10.1 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.00 | 3 | 63 | 18.30% | 26.36% | 1.07 | 30.16% | -10.98% (2022) | 0.87 | 18.99x | 25.21 (3.19) | 5 |
| 1.00 | 3 | 105 | 13.25% | 22.82% | 0.96 | 28.08% | -8.42% (2022) | 0.81 | 14.78x | 16.33 (2.07) | 4 |
| 1.00 | 3 | 126 | 17.43% | 17.04% | 0.78 | 35.04% | -15.10% (2026) | 0.49 | 14.94x | 15.67 (1.98) | 3 |
| 1.00 | 5 | 63 | 22.03% | 30.53% | 1.20 | 26.47% | 1.11% (2022) | 1.15 | 21.39x | 36.38 (4.61) | 4 |
| 1.00 | 5 | 105 | 16.22% | 22.31% | 0.93 | 26.84% | -12.33% (2022) | 0.83 | 19.63x | 18.99 (2.40) | 4 |
| 1.00 | 5 | 126 | 22.10% | 22.59% | 0.94 | 26.82% | -10.72% (2022) | 0.84 | 19.24x | 22.42 (2.84) | 4 |
| 1.00 | 8 | 63 | 22.03% | 18.06% | 0.82 | 36.37% | -16.64% (2026) | 0.50 | 24.38x | 28.27 (3.58) | 3 |
| 1.00 | 8 | 105 | 16.72% | 20.98% | 0.91 | 27.51% | -12.92% (2022) | 0.76 | 21.87x | 24.40 (3.09) | 4 |
| 1.00 | 8 | 126 | 20.00% | 20.85% | 0.89 | 28.20% | -10.58% (2022) | 0.74 | 20.31x | 23.29 (2.95) | 4 |
| 1.25 | 3 | 63 | 17.45% | 25.30% | 1.02 | 31.34% | -18.24% (2022) | 0.81 | 16.51x | 22.68 (2.87) | 4 |
| 1.25 | 3 | 105 | 17.41% | 21.22% | 0.88 | 29.65% | -17.72% (2022) | 0.72 | 14.91x | 16.54 (2.09) | 4 |
| 1.25 | 3 | 126 | 19.60% | 19.76% | 0.85 | 35.33% | -15.86% (2026) | 0.56 | 15.57x | 20.19 (2.56) | 3 |
| 1.25 | 5 | 63 | 27.88% | 26.83% | 1.07 | 30.61% | -10.34% (2022) | 0.88 | 23.64x | 42.15 (5.34) | 4 |
| 1.25 | 5 | 105 | 17.67% | 22.17% | 0.90 | 28.19% | -12.53% (2022) | 0.79 | 21.43x | 27.66 (3.50) | 4 |
| 1.25 | 5 | 126 | 27.24% | 23.47% | 0.92 | 27.99% | -9.11% (2022) | 0.84 | 20.24x | 30.37 (3.84) | 4 |
| 1.25 | 8 | 63 | 25.94% | 21.50% | 0.89 | 37.44% | -18.55% (2026) | 0.57 | 25.76x | 44.68 (5.66) | 3 |
| 1.25 | 8 | 105 | 17.62% | 19.18% | 0.81 | 30.69% | -16.17% (2022) | 0.62 | 25.37x | 35.44 (4.49) | 4 |
| 1.25 | 8 | 126 | 20.35% | 21.34% | 0.86 | 30.70% | -5.52% (2022) | 0.70 | 22.89x | 34.27 (4.34) | 4 |
| 1.50 | 3 | 63 | 19.36% | 23.70% | 0.97 | 34.60% | -21.58% (2022) | 0.68 | 17.03x | 24.37 (3.09) | 4 |
| 1.50 | 3 | 105 | 18.26% | 21.54% | 0.87 | 29.54% | -15.34% (2022) | 0.73 | 14.59x | 17.54 (2.22) | 4 |
| 1.50 | 3 | 126 | 21.85% | 22.98% | 0.92 | 27.22% | -12.33% (2022) | 0.84 | 15.61x | 24.02 (3.04) | 4 |
| 1.50 | 5 | 63 | 27.61% | 27.38% | 1.03 | 30.06% | -12.83% (2022) | 0.91 | 25.65x | 50.56 (6.40) | 4 |
| 1.50 | 5 | 105 | 18.20% | 19.22% | 0.79 | 30.71% | -15.70% (2022) | 0.63 | 21.17x | 27.64 (3.50) | 4 |
| 1.50 | 5 | 126 | 26.14% | 20.55% | 0.84 | 29.42% | -8.82% (2022) | 0.70 | 21.47x | 30.60 (3.87) | 4 |
| 1.50 | 8 | 63 | 24.49% | 24.17% | 0.93 | 38.29% | -18.79% (2026) | 0.63 | 29.55x | 69.15 (8.75) | 3 |
| 1.50 | 8 | 105 | 19.50% | 20.86% | 0.81 | 34.92% | -24.96% (2022) | 0.60 | 28.08x | 48.31 (6.12) | 3 |
| 1.50 | 8 | 126 | 19.10% | 25.28% | 0.93 | 32.54% | -13.59% (2022) | 0.78 | 24.97x | 47.20 (5.98) | 4 |
| 2.00 | 3 | 63 | 20.57% | 16.09% | 0.73 | 35.34% | -21.95% (2022) | 0.46 | 19.73x | 28.35 (3.59) | 3 |
| 2.00 | 3 | 105 | 15.65% | 22.10% | 0.89 | 29.56% | -14.58% (2022) | 0.75 | 14.75x | 18.88 (2.39) | 4 |
| 2.00 | 3 | 126 | 20.95% | 22.13% | 0.91 | 36.00% | -16.42% (2026) | 0.61 | 14.98x | 25.43 (3.22) | 3 |
| 2.00 | 5 | 63 | 25.49% | 28.34% | 1.05 | 34.19% | -4.01% (2024) | 0.83 | 25.24x | 56.87 (7.20) | 4 |
| 2.00 | 5 | 105 | 24.66% | 21.35% | 0.84 | 30.72% | -17.59% (2022) | 0.70 | 22.06x | 32.82 (4.16) | 4 |
| 2.00 | 5 | 126 | 23.74% | 20.25% | 0.81 | 29.42% | -9.39% (2022) | 0.69 | 21.29x | 33.27 (4.21) | 3 |
| 2.00 | 8 | 63 | 26.79% | 25.59% | 0.93 | 39.37% | -21.01% (2026) | 0.65 | 32.91x | 93.53 (11.84) | 4 |
| 2.00 | 8 | 105 | 22.64% | 22.92% | 0.84 | 33.37% | -19.87% (2022) | 0.69 | 26.86x | 57.31 (7.25) | 4 |
| 2.00 | 8 | 126 | 23.81% | 22.23% | 0.82 | 35.15% | -10.32% (2022) | 0.63 | 26.78x | 54.56 (6.91) | 4 |

Every row has OOS MaxDD <= 40% and no calendar year worse than -30%; the
survival constraint therefore never binds, even at 2.00x. The frontier is
still clear: the best OOS CAGR is at **1.00x**, breadth **5**, lookback
**63**. Leverage raises average gross and cost but lowers net CAGR because
the drawdowns and margin interest compound against it. Breadth 5 beats 3 and
8; 63-session momentum is the best lookback in 10 of the 12 leverage /
breadth cells. The two exceptions are 2.00x breadth 3, where 105 and 126 are
marginally ahead of 63 (22.10% / 22.13% vs 16.09%).

### 11.3 Selection

**Promotable winner: `g1.00_b5_m63`.** It is the existing V11S-M5R book and
the highest OOS CAGR of all promotable rows, with all survival constraints
satisfied.

| Metric | Winner |
|---|---:|
| IS CAGR / Sharpe / MaxDD | 22.03% / 1.07 / 25.99% |
| OOS CAGR / Sharpe / MaxDD | **30.53%** / **1.20** / **26.47%** |
| OOS Calmar | 1.15 |
| Worst OOS calendar year | +1.11% (2022) |
| OOS annualised turnover | 21.39x |
| OOS cost drag | $90,955.47 = 36.38% of initial (4.61%/yr) |
| OOS average / max gross | 0.63x / 1.00x |
| OOS margin interest | $0.00 |
| Years beaten vs V10.1 | 4 of 8 |

The winner beats V10.1's 29.48% OOS CAGR by 1.05 points with a lower max
drawdown (26.47% vs 39.56%) and a higher Sharpe (1.20 vs 0.82). Its first
half (2019-2022) supplies 30.32% of OOS P&L and the second half 69.68%; the
largest calendar-year share is 24.58%.

| Year | Winner return | Winner Sharpe | Winner MaxDD | V10.1 return | Beat/lose vs V10.1 |
|---|---:|---:|---:|---:|---|
| 2019 | 21.46% | 1.27 | 11.79% | +38.63% | lose |
| 2020 | 103.45% | 2.20 | 26.47% | +54.30% | beat |
| 2021 | 27.41% | 1.07 | 14.49% | +66.78% | lose |
| 2022 | 1.11% | 0.15 | 12.52% | -22.11% | beat |
| 2023 | 55.61% | 1.88 | 12.06% | +100.18% | lose |
| 2024 | 12.46% | 0.62 | 18.85% | +56.90% | lose |
| 2025 | 20.33% | 0.95 | 14.09% | +1.47% | beat |
| 2026 | 22.34% | 0.86 | 24.92% | -14.05% | beat |

**Aggressive diagnostic: `g2.00_b5_m63` - AGGRESSIVE - NOT PROMOTABLE.**
The highest OOS CAGR overall is the 1.00x winner above; leverage did not
produce a higher return. The highest OOS CAGR among the above-1.25x rows is
the 2.00x, breadth-5, 63-session book, reported here so the aggressive end of
the frontier is visible:

| Metric | Aggressive diagnostic |
|---|---:|
| Label | **AGGRESSIVE - NOT PROMOTABLE** |
| IS CAGR / Sharpe / MaxDD | 25.49% / 1.04 / 30.77% |
| OOS CAGR / Sharpe / MaxDD | 28.34% / 1.05 / 34.19% |
| OOS Calmar | 0.83 |
| Worst OOS calendar year | -4.01% (2024) |
| OOS annualised turnover | 25.24x |
| OOS cost drag | $142,171.39 = 56.87% of initial (7.20%/yr) |
| OOS margin interest | $35,834.07 |
| OOS average / max gross | 0.78x / 1.89x |
| Years beaten vs V10.1 | 4 of 8 |

It is not promotable because it uses `max_gross=2.00` and
`margin_limit=1.00`, above the 1.25x / 0.25 hard ceiling. Even if that rule
were ignored it would lose to the winner: 2.19 points less OOS CAGR, 7.72
points more max drawdown and almost double the cost drag.

### 11.4 Unbiased 17-ETF cross-check

The same winning rules on the separate 17-ETF snapshot (bias-free by
construction) are the honesty check:

| Universe | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Cost % init |
|---|---:|---:|---:|---:|---:|---:|
| Stocks (biased) | 22.03% | **30.53%** | 1.20 | 26.47% | +1.11% | 36.38% |
| 17 ETFs (unbiased) | 2.84% | **5.64%** | 0.49 | 16.73% | -7.05% | 16.66% |
| Stocks, 2.00x aggressive (biased) | 25.49% | 28.34% | 1.05 | 34.19% | -4.01% | 56.87% |
| 17 ETFs, 2.00x aggressive (unbiased) | 1.95% | 7.30% | 0.46 | 25.06% | -5.36% | 56.59% |

The unbiased ETF result is **5.64% OOS CAGR**, about 25 points below the
biased stock number. The stock edge is therefore overwhelmingly tied to the
survivorship-biased large-cap snapshot, not to a bias-free cross-sectional
effect. The unbiased ETF result does not clear V10.1 or the V11 gate, so the
promotable winner remains a **research candidate on a biased snapshot**, not
an investable index and not a live-trading claim.

### 11.5 Determinism and reproduction

The winning stock run was repeated and the complete JSON payload was
byte-identical (`cmp` returned equal). Decisions use session-N close and
fills use session-N+1 open; no synthetic data, future bars or membership
backfill were used.

```bash
# Promotable winner: 1.00x, breadth 5, 63-session momentum (stock, biased)
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":false,"max_gross":1.0,"margin_limit":0.25,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_blend":{"63":1.0},"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":4}' \
  --output /tmp/v11_frontier_winner.json

# Unbiased cross-check: same rules on the 17-ETF snapshot
python tools/v11_backtest_runner.py --universe etf \
  --config-json '...same JSON...' \
  --output /tmp/v11_frontier_winner_etf.json
```

Change `max_gross` to 1.25/1.5/2.0 for the other rows; for 1.5 and 2.0 also
set `margin_limit` to 0.5 and 1.0 so the gross target is reachable. Change
`momentum_blend` to `{"105":1.0}` or `{"126":1.0}` for the other lookbacks.
The runner only reads the committed CSVs; it never downloads data and never
trades. On 2026-12-05 the targeted V11 suite passed 47 tests and the guarded
gate passed: `check`, `makemigrations --check`, and the full
`trading portfolio` run (1,180 tests, shuffle seed 1729).

---

## 12. T-V11P turn 1 — momentum acceleration

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-stocks`.
No commits, pushes, orders or credentials were touched. V10.1, the broker
adapter, settings and the live execution path are byte-identical. The only
engine change is an optional, default-off ranking overlay in the V11 research
strategy.

> **Survivorship-bias caveat:** every stock row below uses
> `data/yahoo_stocks/`, i.e. today's surviving large-cap set. The absolute
> stock returns are upward-biased and are not an investable expectation. The
> unbiased 17-ETF cross-check is reported in 12.3 and remains far lower.

### 12.1 Hypothesis

M5R already satisfies the all-positive-year gate, but its shortfall is the
strong-bull years: a 5-name rank-weighted book at 1.0x cannot outrun 3x QQQ in
2019, 2021, 2023 and 2024. If the book rotates into names whose 63-session
momentum is still *accelerating* rather than into names whose gain is already
in the past, the melt-up years should improve without adding leverage.

The acceleration measure is built only from fields that already exist at the
decision close:

```
ret_63_prior = (1 + ret_84) / (1 + ret_21) - 1
acceleration = ret_63 - ret_63_prior
score        = (ret_63 + w * acceleration) / 0.30
```

The overlay is `momentum_acceleration_weight`, default `0.0`, so every earlier
run and test is unchanged. This turn tests one a-priori value, `w = 1.0`
(equal weight to the acceleration term). It was not tuned after the result.

### 12.2 One deterministic run

The configuration is the current V11S-M5R winner plus
`momentum_acceleration_weight = 1.0`; every risk control, sleeve, stop,
breaker and regime rule is unchanged.

| Metric | M5R winner | Momentum acceleration `w=1.0` |
|---|---:|---:|
| IS CAGR / Sharpe / MaxDD | 22.04% / 1.07 / 25.99% | 15.47% / 0.88 / 28.85% |
| OOS CAGR | **30.52%** | **14.10%** |
| OOS Sharpe | **1.20** | **0.73** |
| OOS MaxDD | 26.47% | 28.82% |
| OOS Calmar | 1.15 | 0.49 |
| Worst OOS calendar year | +1.11% (2022) | -20.64% (2022) |
| 2022 return | +1.11% | -20.64% |
| 2026 return | +22.34% | -2.55% |
| OOS annualised turnover | 21.39x | 31.02x |
| OOS cost / initial | 36.37% | 27.08% |
| Final equity on $250k | $2,048,949 | $708,344 |

OOS per-year table for the acceleration variant:

| Year | Return | Sharpe | MaxDD |
|---|---:|---:|---:|
| 2019 | 16.27% | 1.12 | 13.93% |
| 2020 | 76.35% | 1.83 | 25.38% |
| 2021 | 4.79% | 0.33 | 15.48% |
| 2022 | -20.64% | -2.83 | 21.39% |
| 2023 | 48.13% | 1.92 | 13.78% |
| 2024 | 7.20% | 0.42 | 19.08% |
| 2025 | 7.37% | 0.49 | 12.89% |
| 2026 | -2.55% | -0.03 | 18.17% |

The acceleration book is not merely worse in the melt-up years; it is worse in
2021 (4.79% vs 27.42%), turns the protected 2022 into a -20.64% loss and makes
2026 negative. It fails the every-year-positive rule, the 28% CAGR floor, the
1.10 Sharpe floor and the 30% drawdown cap. **Not kept.** The current best row
remains the V11S-M5R single book at 30.52% OOS CAGR.

### 12.3 Unbiased 17-ETF cross-check

| Rules | Universe | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year |
|---|---|---:|---:|---:|---:|---:|
| M5R | 17 ETFs (unbiased) | 2.84% | 5.64% | 0.49 | 16.73% | -7.05% (2022) |
| M5R + acceleration `w=1.0` | 17 ETFs (unbiased) | 0.71% | 7.22% | 0.62 | 22.51% | -14.88% (2022) |

Acceleration raises the unbiased ETF CAGR by 1.58 points but still loses in
2022 and is nowhere near the gate. Combined with the stock result, the honest
reading is that acceleration is not a reliable fix for the bull-year gap; it
was a hypothesis that failed out of sample.

### 12.4 Why this is not noise-fitting

One value was chosen before the run and not adjusted afterwards. The failure is
large and in the direction the hypothesis predicted could go wrong (chasing
recent strength), so a smaller-weight sweep would be parameter fitting on the
same eight years. The overlay stays in the engine as a default-off research
knob, and the previous winner is untouched.

### 12.5 Reproduction and test

```bash
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":false,"max_gross":1.0,"margin_limit":0.25,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_blend":{"63":1.0},"momentum_clip":false,"momentum_acceleration_weight":1.0,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":4}' \
  --output /tmp/v11_accel1.json

python tools/v11_backtest_runner.py --universe etf --config-json '...same JSON...' \
  --output /tmp/v11_accel1_etf.json
```

The targeted V11 ranking tests grew by one case for the acceleration term
(`test_momentum_acceleration_prefers_the_accelerating_name`). The runner only
reads the committed CSVs; it never downloads data and never trades.

---

## 13. T-V11P turn 2 — overnight vs intraday P&L decomposition

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-stocks`.
No commits, pushes, orders or credentials were touched. V10.1 and all
execution/broker/risk/settings code are unchanged. The only change is an
optional `--session-attribution` diagnostic in the research runner.

> **Survivorship-bias caveat:** the decomposition uses the same biased stock
> snapshot as every other stock row. It describes the P&L of that snapshot,
> not an investable index.

### 13.1 Method

The current V11S-M5R winner was rerun once on the pinned snapshot with the new
runner diagnostic. For every OOS session the diagnostic separates the
mark-to-market change into:

- **overnight** = prior session close -> today's open, on the shares held at
  the prior close;
- **intraday** = today's open -> today's close, on the shares held after the
  open fills;
- **costs** = fees + modelled slippage on that session's trades, charged to the
  intraday leg.

This is arithmetic over the simulator's own trade and equity records; it does
not change a fill or invent a bar. `overnight + intraday - costs` reconciles to
the recorded equity change with a maximum absolute error of **$0.03** over the
whole OOS window.

### 13.2 Result

| Component | OOS 2019-2026 |
|---|---:|
| Overnight P&L | **+$2,382,965.39** |
| Intraday P&L, gross | -$493,086.00 |
| Trading costs | -$90,929.93 |
| Intraday P&L, net of costs | -$584,015.93 |
| Net OOS P&L | **+$1,798,949.46** |
| Overnight share of gross P&L | **126.09%** |

Per year:

| Year | Overnight P&L | Intraday P&L | Costs | Net P&L | Overnight share of net |
|---|---:|---:|---:|---:|---:|
| 2019 | +$39,365 | +$19,637 | $5,346 | +$53,656 | 73.4% |
| 2020 | +$247,543 | +$71,513 | $4,895 | +$314,161 | 78.8% |
| 2021 | +$266,991 | -$86,952 | $10,650 | +$169,389 | 157.6% |
| 2022 | -$56,093 | +$73,187 | $8,359 | +$8,734 | -642.2% |
| 2023 | +$351,255 | +$100,181 | $8,889 | +$442,547 | 79.4% |
| 2024 | +$480,831 | -$311,418 | $15,969 | +$153,444 | 313.4% |
| 2025 | +$497,577 | -$197,237 | $17,510 | +$282,830 | 176.0% |
| 2026 | +$555,497 | -$161,996 | $19,312 | +$374,189 | 148.5% |

### 13.3 What this means for the 23/5 schedule

The M5R edge is **overwhelmingly overnight**. The regular session is a drag:
intraday gross P&L is negative in 2021 and 2024-2026, and even after adding
the positive 2019/2020/2022/2023 intraday years, the RTH leg loses $493k
before costs. That is the structural case for moving execution into the
overnight session: the close-to-open gap is where the return is earned, so a
23/5 schedule is a potential tailwind rather than an extra cost.

It is not a validated edge yet, for three reasons:

1. **2022 is the exception.** The current winner's protected 2022 (+$8.7k) is
   entirely intraday; the overnight leg lost -$56.1k that year. A naive
   overnight-only sleeve would have made 2022 worse, not better. Any overnight
   variant must be tested on the full year table, not just the average.
2. **Overnight sessions are thinner.** The structural overnight session has no
   continuous history here. A realistic overnight-only implementation pays an
   extra +10 to +25 bps spread on each leg and daily round-trip costs, which
   this diagnostic does not charge.
3. **The decomposition is conditional on holding the same names.** It says
   where the existing book's P&L comes from, not that a rule which buys at the
   close and sells at the open would select the same names or capture the same
   gap.

No strategy row is kept from this turn; the current best remains V11S-M5R at
30.52% OOS CAGR, 1.20 Sharpe and 26.47% MaxDD. The next turn can test an
overnight filter or sleeve against this measured split, with the extra spread
charged explicitly.

### 13.4 Reproduction

```bash
python tools/v11_backtest_runner.py --universe stock --session-attribution \
  --config-json '{"cash_only":false,"max_gross":1.0,"margin_limit":0.25,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_blend":{"63":1.0},"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","max_names_per_sector":4}' \
  --output /tmp/v11_baseline_sessions.json
```

The JSON now carries `session_attribution.totals` and
`session_attribution.by_year`; the runner still only reads the committed CSVs
and never trades.

---

## 14. T-V11P turn 3 — overnight-drift filter

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-stocks`.
No commits, pushes, orders or credentials were touched. V10.1 and all
execution/broker/risk/settings code are unchanged. The only engine change is
an optional, default-off overnight-drift gate in the V11 research strategy.

> **Survivorship-bias caveat:** every stock row below uses the biased
> large-cap snapshot. The unbiased 17-ETF cross-check is 5.64% OOS CAGR for the
> same core rules, so the stock result is not an investable expectation.

### 14.1 Best-row re-verification

Before testing the session filter, the highest gate-passing row already in the
research log was rerun on the current engine: `g84_a25_s4_vt45`
(`vol_target=0.45`, everything else the M5R book).

| Metric | `g84_a25_s4_vt45` |
|---|---:|
| IS CAGR / Sharpe / MaxDD | 22.16% / 1.08 / 25.99% |
| OOS CAGR / Sharpe / MaxDD | **30.57% / 1.20 / 26.55%** |
| OOS Calmar | 1.15 |
| Worst OOS year | +1.11% (2022) |
| OOS turnover | 21.41x |
| OOS cost / initial | 36.42% |
| H2 share / max year share | 69.77% / 24.51% |
| Unbiased 17-ETF OOS CAGR | 5.64% |

The yearly returns are 2019 +21.46%, 2020 +103.38%, 2021 +27.43%, 2022
+1.11%, 2023 +55.59%, 2024 +12.44%, 2025 +20.53%, 2026 +22.47%. The 0.05-point
gain over the selected 30.52% row is noise, not a new finding; it is recorded
so the benchmark is the highest passing row rather than a selected preference.

### 14.2 Hypothesis

The turn-2 decomposition showed that the book's net P&L is overnight. If
overnight drift is persistent at the name level, requiring a positive trailing
21-session close-to-open mean should keep the overnight winners and avoid the
names whose gap is negative.

Implementation: for every candidate, compute the mean of
`open[t] / close[t-1] - 1` over the last 21 sessions using daily bars that are
already in the snapshot. The new `overnight_drift_gate` requires that mean to
be positive in addition to the existing 84-session trend gate. It is default
off; no new data, no future bar and no synthetic series.

### 14.3 One deterministic run

Base: the re-verified `g84_a25_s4_vt45` book. Change: `overnight_drift_gate =
true`, `overnight_drift_window = 21`.

| Metric | Best row | Overnight-drift filter |
|---|---:|---:|
| IS CAGR / Sharpe / MaxDD | 22.16% / 1.08 / 25.99% | 13.98% / 0.77 / 28.74% |
| OOS CAGR | **30.57%** | **20.62%** |
| OOS Sharpe | **1.20** | **0.96** |
| OOS MaxDD | 26.55% | **24.51%** |
| OOS turnover | 21.41x | 32.25x |
| OOS cost / initial | 36.42% | 38.52% |

| Year | Filter return |
|---|---:|
| 2019 | 34.85% |
| 2020 | 86.11% |
| 2021 | -3.14% |
| 2022 | -9.70% |
| 2023 | 48.95% |
| 2024 | 18.01% |
| 2025 | 20.73% |
| 2026 | -5.67% |

The filter lowers drawdown by 2.04 points but loses 9.95 CAGR points, turns
2021, 2022 and 2026 negative and fails the every-year-positive, 28% CAGR and
1.10 Sharpe rules. **Not kept.** The overnight edge is real at the book level
but not stable enough per name to filter on: the names with the strongest
recent overnight drift are not the same names that carry the next period's
trend. This is consistent with the turn-2 finding that 2022's positive return
was intraday, not overnight.

### 14.4 Why the program stops here

This is the third consecutive T-V11P turn with no gate-passing improvement:

1. momentum acceleration (`w=1.0`): OOS CAGR 14.10%, failed;
2. overnight/intraday decomposition: diagnostic, no variant;
3. overnight-drift filter: OOS CAGR 20.62%, failed.

The last passing rows sit within 0.5 CAGR points of each other with no better
drawdown (30.52% selected, 30.57% `vt45`), and the two new session ideas lost
10-16 points of CAGR. The unbiased 17-ETF cross-check remains 5.64% OOS CAGR.
Further search over this eight-year window would be fitting the survivorship-
biased snapshot, not finding a repeatable edge.

### 14.5 Reproduction

```bash
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":false,"max_gross":1.0,"margin_limit":0.25,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.45,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_blend":{"63":1.0},"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":2.5,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21,"trend_gate":true,"trend_gate_return":"84","overnight_drift_gate":true,"overnight_drift_window":21,"max_names_per_sector":4}' \
  --output /tmp/v11_vt45_ondrift21.json
```

Drop `overnight_drift_gate` to reproduce the re-verified best row. The runner
only reads the committed CSVs; it never downloads data and never trades.
