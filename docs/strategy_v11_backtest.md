# Strategy V11 — Real-Data Walk-Forward Backtest Report

**Status:** research only. V11 is **not** paper-eligible: the real-market
out-of-sample CAGR is far below V10.1's. No real orders were placed and the
promotion gate is **closed**.

## 1. Run definition

| Item | Value |
|---|---|
| Data source | Yahoo Finance chart API, daily bars, downloaded 2026-12-03 |
| V11 snapshot | `data/yahoo/*.csv`, last complete session 2026-12-03 |
| V11 universe | 17 US-listed ETFs (table below) |
| V10.1 comparison | native ETF universe: QQQ, TQQQ, QLD, BIL, SPY |
| Sessions | 4,256 |
| In-sample | 2010-01-04 → 2018-12-31 (2,264 sessions) |
| Out-of-sample | 2019-01-02 → 2026-12-03 (1,992 sessions) |
| Capital | $250,000 each strategy, same dates |
| Costs | $0 commission, SEC/TAF, 5–35 bps half-spread, sqrt market impact, 7.5% margin interest, borrow accrual |
| Fill tick | $0.000001 (micro-cent, required for split/dividend-adjusted quotes) |
| Execution | session-N close decision → session-N+1 open fill, structurally enforced by `pending` |
| Split | fixed before the out-of-sample run |

The V11 book cannot trade during 2010 because the snapshot starts on 2010-01-04
and the strategy needs 252 sessions of history; its first decisions are in
January 2011. V10.1 also spends its own warm-up period and starts trading after
its 200-session history plus TQQQ's 2010-02-11 inception. The 2010 row is
therefore flat for V11 and partial for V10.1, not a missing-data fill.

## 2. Data provenance

The V11 universe is exactly:

`SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC`

| Ticker | Rows | First bar | Last bar |
|---|---:|---|---|
| SPY | 4,256 | 2010-01-04 | 2026-12-03 |
| QQQ | 4,256 | 2010-01-04 | 2026-12-03 |
| IWM | 4,256 | 2010-01-04 | 2026-12-03 |
| EFA | 4,256 | 2010-01-04 | 2026-12-03 |
| TLT | 4,256 | 2010-01-04 | 2026-12-03 |
| GLD | 4,256 | 2010-01-04 | 2026-12-03 |
| XLE | 4,256 | 2010-01-04 | 2026-12-03 |
| XLF | 4,256 | 2010-01-04 | 2026-12-03 |
| XLK | 4,256 | 2010-01-04 | 2026-12-03 |
| XLV | 4,256 | 2010-01-04 | 2026-12-03 |
| XLI | 4,256 | 2010-01-04 | 2026-12-03 |
| XLP | 4,256 | 2010-01-04 | 2026-12-03 |
| XLU | 4,256 | 2010-01-04 | 2026-12-03 |
| XLB | 4,256 | 2010-01-04 | 2026-12-03 |
| XLRE | 2,805 | 2015-10-08 | 2026-12-03 |
| XLY | 4,256 | 2010-01-04 | 2026-12-03 |
| XLC | 2,127 | 2018-06-19 | 2026-12-03 |

Total: 68,772 daily bars. XLRE (2015-10-08) and XLC (2018-06-19) begin on
their real inception dates. The loader gives each ticker a point-in-time
`Membership(start=first row, end=last row)`; it never backfills before the
first row and never carries a name past its final row. This universe has no
delistings, so there is no survivorship bias.

Data handling:

- **Adjusted total return.** `adjclose/close` is applied to open, high and low,
  and the adjusted close is used directly. Splits and dividends therefore do
  not create fake price cliffs. Volume is kept as reported share volume.
- **Header repair.** The repository CSVs were written with the trailing
  `volume,adjclose` values but the header labels in the opposite order. The
  loader identifies which trailing column behaves like a price relative to
  `close` instead of trusting that label, so both layouts parse correctly.
- **No lookahead.** Indicators read only bars at or before the decision
  session; the fill uses the next session's open and the prior session's volume
  for the participation cap.
- **V10.1 comparison data.** QQQ and SPY come from `data/yahoo`; TQQQ, QLD and
  BIL were downloaded from the same Yahoo endpoint and stored in the separate
  `data/yahoo_v10` working cache so they do not enter the V11 universe. TQQQ
  begins 2010-02-11. Both engines use the same cost model and capital.

## 3. Headline results

| Window | Engine | CAGR | Sharpe | Sortino | Max DD | Worst day | Worst month | Turnover/yr | Hit rate | Avg hold | Avg names | Max gross |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| In-sample 2010–2018 | V11 | 7.86% | 0.83 | 0.72 | 11.16% | -3.90% | -6.69% | 1.44x | 54.3% | 292.5 | 10.1 | 1.00x |
| In-sample 2010–2018 | V10.1 | 27.28% | 0.84 | 0.72 | 47.74% | -13.52% | -26.23% | 8.59x | 41.9% | 53.0 | 1.0 | 1.00x |
| Out-of-sample 2019–2026 | V11 | 8.58% | 0.86 | 0.78 | 17.44% | -4.73% | -7.05% | 3.02x | 58.4% | 199.3 | 13.5 | 1.00x |
| Out-of-sample 2019–2026 | V10.1 | 29.47% | 0.82 | 0.68 | 39.56% | -15.27% | -23.86% | 18.06x | 58.4% | 25.7 | 1.0 | 1.00x |
| Full 2010–2026 | V11 | 8.32% | 0.85 | 0.76 | 17.48% | -4.52% | -7.21% | 2.36x | 57.0% | 267.8 | 11.6 | 1.00x |
| Full 2010–2026 | V10.1 | 28.21% | 0.82 | 0.70 | 47.74% | -15.27% | -26.23% | 16.92x | 55.9% | 34.6 | 1.0 | 1.00x |

$250,000 becomes $963,902.97 for V11 over the full run and $16,611,479.62 for
V10.1. V11's total return is 285.56%; V10.1's is 6,544.59%. V11 runs a
roughly 12-name book, turns over about 2.4× a year and never exceeds 1.00×
gross; the 16% volatility budget binds before the 1.25× hard cap. V10.1 runs
one fund at a time and stays at 1.00× gross by construction.

## 4. Per-year breakdown (full run)

| Year | V11 return | V11 Sharpe | V11 Sortino | V11 max DD | V10.1 return | V10.1 Sharpe | V10.1 Sortino | V10.1 max DD | Sessions |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2010 | +0.00% | 0.00 | 0.00 | 0.00% | +16.64% | 1.03 | 0.81 | 12.30% | 252 |
| 2011 | +0.52% | 0.10 | 0.09 | 9.12% | -18.51% | -0.26 | -0.21 | 37.51% | 252 |
| 2012 | +10.19% | 1.01 | 1.05 | 7.45% | +25.95% | 0.78 | 0.75 | 31.80% | 250 |
| 2013 | +29.01% | 2.48 | 2.38 | 6.20% | +114.48% | 2.37 | 2.25 | 17.22% | 252 |
| 2014 | +13.42% | 1.22 | 1.10 | 6.35% | +44.38% | 1.12 | 1.02 | 23.27% | 252 |
| 2015 | -1.97% | -0.10 | -0.09 | 9.88% | -1.31% | 0.19 | 0.17 | 35.77% | 252 |
| 2016 | +6.92% | 0.83 | 0.78 | 5.05% | -1.25% | 0.12 | 0.10 | 30.87% | 252 |
| 2017 | +20.23% | 3.31 | 3.29 | 1.85% | +117.33% | 2.73 | 2.52 | 14.61% | 251 |
| 2018 | -3.40% | -0.22 | -0.19 | 11.16% | +11.14% | 0.46 | 0.40 | 28.50% | 251 |
| 2019 | +19.16% | 2.54 | 2.42 | 2.94% | +38.63% | 1.07 | 0.85 | 29.04% | 252 |
| 2020 | +5.70% | 0.50 | 0.35 | 13.99% | +54.30% | 1.09 | 0.87 | 39.58% | 253 |
| 2021 | +21.02% | 1.84 | 1.77 | 5.41% | +66.78% | 1.33 | 1.27 | 25.96% | 252 |
| 2022 | -14.79% | -1.69 | -1.56 | 15.96% | -22.11% | -1.76 | -0.91 | 26.59% | 251 |
| 2023 | +10.98% | 1.05 | 1.07 | 11.09% | +100.18% | 1.87 | 1.73 | 33.01% | 250 |
| 2024 | +14.07% | 1.39 | 1.29 | 5.60% | +56.90% | 1.17 | 1.06 | 32.53% | 252 |
| 2025 | +11.19% | 1.14 | 1.05 | 9.99% | +1.47% | 0.24 | 0.17 | 32.11% | 250 |
| 2026 | +6.90% | 0.69 | 0.66 | 8.83% | -14.03% | -0.06 | -0.06 | 35.11% | 232 |

Full-run 2019 differs slightly from the standalone out-of-sample 2019 row
because the out-of-sample run restarts at $250,000 on 2019-01-02 while the full
run carries 2018 capital into the year.

## 5. Per-regime attribution (full run)

V11:

| Regime | Sessions | Share of attributed sessions | P&L |
|---|---:|---:|---:|
| RISK_ON | 3,383 | 79.5% | $650,765.84 |
| DEFENSIVE | 497 | 11.7% | $61,627.65 |
| HALTED | 98 | 2.3% | -$3,873.20 |
| EXTREME | 26 | 0.6% | $5,382.68 |
| CASH | 251 | 5.9% | $0.00 |

V10.1:

| Regime | Sessions | Share of attributed sessions | P&L |
|---|---:|---:|---:|
| CALM | 2,683 | 63.1% | $10,002,974.36 |
| ELEVATED | 512 | 12.0% | $8,406,121.15 |
| CHOPPY | 60 | 1.4% | -$1,737,707.25 |
| RISK_OFF | 1,000 | 23.5% | -$309,908.64 |

The first session has no prior equity point, so 4,255 of 4,256 sessions are
attributed. For V11, `RISK_ON` is the full-exposure rung, `DEFENSIVE` is the
stepped-down 75/50/25% brake, `HALTED` is the drawdown breaker with entries
blocked at 50% of the brake target, `EXTREME` is the zero-exposure panic/crash
branch, and `CASH` is the 2010 warm-up before V11 has 252 sessions of history.
For V10.1, `CALM` is the full 3× TQQQ sleeve, `ELEVATED` is 2× QLD, `CHOPPY`
is 1× QQQ and `RISK_OFF` is the cash proxy.

## 6. Costs and turnover

| Cost line | V11 USD | V11 % of initial | V10.1 USD | V10.1 % of initial |
|---|---:|---:|---:|---:|
| Commission | $0.00 | 0.00% | $0.00 | 0.00% |
| Regulatory (SEC/TAF) | $324.60 | 0.13% | $21,056.98 | 8.42% |
| Margin interest | $0.00 | 0.00% | $0.00 | 0.00% |
| Borrow | $0.00 | 0.00% | $0.00 | 0.00% |
| Spread + impact | $10,579.73 | 4.23% | $887,693.75 | 355.08% |
| **Total** | **$10,904.33** | **4.36%** | **$908,750.73** | **363.50%** |

Annualised turnover is **2.36×** for V11 and **16.92×** for V10.1. V11's cost
drag is 4.36% of initial capital over the full window; V10.1's is 3.64× initial
capital because the leveraged ETF book trades far more notional. Margin interest
and borrow are exactly zero for both engines: V11 is long-only and stays at or
below 1.0× gross, and V10.1 is cash-only by construction.

## 7. Head-to-head vs V10.1

Gate: `V11 CAGR > V10.1 CAGR`, `V11 Sharpe > V10.1 Sharpe`, `V11 max DD ≤ 30%`.

| Window | V11 CAGR | V10.1 CAGR | V11 Sharpe | V10.1 Sharpe | V11 MaxDD | V10.1 MaxDD | Eligible? | Reasons |
|---|---:|---:|---:|---:|---:|---:|---|---|
| In-sample | 7.86% | 27.28% | 0.83 | 0.84 | 11.16% | 47.74% | NO | cagr_below_v10_1, sharpe_below_v10_1 |
| Out-of-sample | 8.58% | 29.47% | 0.86 | 0.82 | 17.44% | 39.56% | NO | cagr_below_v10_1 |
| Full | 8.32% | 28.21% | 0.85 | 0.82 | 17.48% | 47.74% | NO | cagr_below_v10_1 |

**Verdict: No. V11 does not beat V10.1 on CAGR and Sharpe while keeping max
drawdown inside the documented limit.** The drawdown requirement is met in every
window (17.44% out-of-sample and 17.48% full, both below 30%), and V11 wins
Sharpe by 0.04 out-of-sample and 0.03 full. But it loses CAGR by 20.89 percentage
points out-of-sample and 19.89 percentage points full, and it also loses both
CAGR and Sharpe (0.83 vs 0.84) in-sample. Because the promotion gate requires
**both** return legs, the gate stays **closed**. V11 remains a research engine
and does not enter the 20-session paper A/B.

The result is not a cost failure: V11's 4.36% total cost drag is small. It is an
exposure failure relative to V10.1's leveraged trend engine. V11's diversified
ETF book captures much less of the long bull run, and its defensive brake
protects capital but does not replace the missing upside.

## 8. Robustness and tests

`trading/tests/test_strategy_v11.py` proves the following bind:

- ranking determinism and alphabetical tie-break;
- inverse-vol sizing, half-Kelly cap, 25% sector cap and 1.25× hard cap
  rejection (`RiskLimitError`, not a silent clamp);
- breaker missing-baseline initialisation, trip, entry block, recovery and
  stuck-halt review reset;
- stepped regime brake (75 / 50 / 25%) and the separate extreme zero branch;
- split and dividend adjustment, point-in-time delisting;
- the Yahoo CSV loader applies the adjusted factor, respects real inception
  dates and repairs the swapped trailing column labels;
- future bars do not change the decision-session frame (no-lookahead boundary);
- walk-forward in-sample and out-of-sample reporting;
- simulator commissions, slippage, margin and borrow accounting.

The V10.1 gate remains `trading.tests.test_strategy_v10`; V11's gate remains
`trading.tests.test_strategy_v11`. Both suites pass with this report.

## 9. Reproduce

```bash
python manage.py test trading.tests.test_strategy_v10 trading.tests.test_strategy_v11 -v 1
python - <<'PY'
from datetime import date
from decimal import Decimal
from trading.services.historical_simulator import (
    V11SimConfig, V11_REAL_TICKERS, feed_from_snapshot,
    load_yahoo_snapshot, run_walk_forward,
)
start, split, end = date(2010, 1, 4), date(2019, 1, 1), date(2026, 12, 3)
snapshot = load_yahoo_snapshot("data/yahoo", tickers=V11_REAL_TICKERS)
feed = feed_from_snapshot(snapshot)
result = run_walk_forward(
    feed,
    split,
    V11SimConfig(
        initial_capital=Decimal("250000"),
        start=start,
        end=end,
        strategy_config=feed.config,
    ),
    start=start,
    end=end,
)
print(result.to_dict())
PY
```

The V10.1 comparison uses `trading.services.v10_simulator.V10Feed` with QQQ and
SPY from `data/yahoo` plus TQQQ, QLD and BIL from the separate
`data/yahoo_v10` working cache (same Yahoo chart endpoint; re-fetch it if
absent). `build_synthetic_snapshot(seed=11)` is retained for the mechanical
unit tests. The report figures above come only from the real Yahoo snapshots
and the V10.1 comparison cache.
