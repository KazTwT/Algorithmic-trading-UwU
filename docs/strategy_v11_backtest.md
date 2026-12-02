# Strategy V11 — Walk-Forward Backtest Report

**Status:** research only. V11 is **not** paper-eligible: it loses the
out-of-sample CAGR leg against V10.1. No real orders were placed.

## 1. Run definition

| Item | Value |
|---|---|
| Data snapshot | seeded synthetic OHLCV, `seed=11` |
| Tickers | 39 (34 equities across 12 sectors, 2 delisted, 5 ETFs) |
| Sessions | 4368 |
| In-sample | 2010-01-04 → 2018-12-31 |
| Out-of-sample | 2019-01-01 → 2026-09-30 |
| Capital | $250,000 each strategy, same dates |
| Costs | commissions, SEC/TAF, 5–35 bps spread, sqrt impact, 7.5% margin interest, borrow accrual |
| Execution | session-N close decision → session-N+1 open fill |
| Split | fixed before the out-of-sample run |

> **Data honesty.** The repository does not ship a licensed 2010–2026
> point-in-time S&P 500 constituent history. This run uses the deterministic
> synthetic snapshot in `build_synthetic_snapshot(seed=11)`, which includes
> delistings, a 2:1 split and a dividend. It validates the harness, the
> survivorship logic, the costs and the risk envelope; it is **not** a
> real-market alpha claim. The promotion gate is therefore closed regardless
> of the synthetic ranking, and must be re-run on a licensed snapshot before
> any paper A/B.

## 2. Headline results

| Window | Engine | CAGR | Sharpe | Sortino | Max DD | Worst day | Worst month | Turnover/yr | Hit rate | Avg hold | Avg names | Max gross |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V11 In-sample 2010–2018 | 12.31% | 1.00 | 0.99 | 18.74% | -2.84% | -7.12% | 15.39x | 43.5% | 48.7 | 12.7 | 1.00x |
| V11 Out-of-sample 2019–2026 | 9.15% | 0.82 | 0.81 | 18.74% | -2.64% | -8.12% | 16.05x | 44.3% | 46.7 | 12.0 | 1.00x |
| V10.1 In-sample 2010–2018 | 10.52% | 0.46 | 0.38 | 44.88% | n/a | n/a | 4.59x | n/a | 95.7 | 1.0 | 1.00x |
| V10.1 Out-of-sample 2019–2026 | 20.09% | 0.70 | 0.58 | 48.34% | n/a | n/a | 3.52x | n/a | 106.5 | 1.0 | 1.00x |
| V11 Full 2010–2026 | 10.81% | 0.92 | 0.92 | 18.74% | -2.84% | -7.70% | 14.90x | 44.4% | 50.3 | 12.9 | 1.00x |
| V10.1 Full 2010–2026 | 14.00% | 0.55 | 0.45 | 48.41% | n/a | n/a | 3.72x | n/a | 104.0 | 1.0 | 1.00x |

V11 keeps a 13-name book on average, turns over about 15× a year, and
never exceeds 1.00× gross in this run because the 16 % volatility budget binds
before the 1.25× hard cap. The 1.25× cap is enforced and tested; it is simply
not the binding constraint on this sample.

## 3. Per-year V11

| Year | Return | Sharpe | Sortino | Max DD | Sessions |
|---|---:|---:|---:|---:|---:|
| 2010 | 25.98% | 1.70 | 1.73 | 5.31% | 260 |
| 2011 | -10.23% | -0.90 | -0.86 | 13.89% | 260 |
| 2012 | 31.84% | 2.14 | 2.06 | 9.43% | 261 |
| 2013 | -2.05% | -0.12 | -0.11 | 15.93% | 261 |
| 2014 | 13.25% | 1.12 | 1.11 | 6.01% | 261 |
| 2015 | -4.77% | -0.45 | -0.45 | 13.29% | 261 |
| 2016 | 31.18% | 1.89 | 1.87 | 10.01% | 261 |
| 2017 | 26.73% | 1.69 | 1.83 | 8.53% | 260 |
| 2018 | 12.53% | 0.97 | 0.90 | 8.04% | 261 |
| 2019 | 30.76% | 2.05 | 2.16 | 12.81% | 261 |
| 2020 | 10.74% | 0.90 | 0.91 | 12.39% | 262 |
| 2021 | 11.32% | 0.92 | 0.86 | 8.78% | 261 |
| 2022 | -12.86% | -1.68 | -1.57 | 14.46% | 260 |
| 2023 | 17.29% | 1.55 | 1.57 | 13.21% | 260 |
| 2024 | 14.66% | 1.09 | 1.16 | 10.44% | 262 |
| 2025 | -6.46% | -0.57 | -0.52 | 14.36% | 261 |
| 2026 | 13.77% | 1.60 | 1.58 | 5.81% | 195 |

## 4. Per-regime attribution (full run)

| Regime | Sessions | P&L | Share of sessions |
|---|---:|---:|---:|
| DEFENSIVE | 850 | $198,139.31 | 19.5% |
| HALTED | 558 | $139,866.68 | 12.8% |
| RISK_ON | 2959 | $892,905.81 | 67.8% |

`RISK_ON` is the full-exposure rung. `DEFENSIVE` is the stepped-down
regime brake (75/50/25 %). `HALTED` is the drawdown breaker with entries
blocked and the book at 50 % of the brake target. `EXTREME` would be the only
zero-exposure branch; it does not appear in this snapshot because the volatility
never reached the 55 % panic threshold while the trend was still usable.

## 5. Costs and turnover

| Cost line | USD | % of initial capital |
|---|---:|---:|
| Commission | $0.00 | 0.00% |
| Regulatory (SEC/TAF) | $2,769.51 | 1.11% |
| Margin interest | $0.00 | 0.00% |
| Borrow | $0.00 | 0.00% |
| Spread + impact | $99,008.10 | 39.60% |
| **Total** | $101,777.61 | 40.71% |

Annualised turnover is **14.90×**. The
headline cost drag is 40.71 % of initial capital over the
full window. Margin interest and borrow are exactly zero because V11 is
long-only and gross stayed at or below 1.0×.

## 6. Head-to-head vs V10.1

Gate: `V11 CAGR > V10.1 CAGR`, `V11 Sharpe > V10.1 Sharpe`, `V11 max DD ≤ 30 %`.

| Window | V11 CAGR | V10.1 CAGR | V11 Sharpe | V10.1 Sharpe | V11 MaxDD | V10.1 MaxDD | Eligible? | Reasons |
|---|---:|---:|---:|---:|---:|---:|---|---|
| In Sample | 12.31% | 10.52% | 1.00 | 0.46 | 18.74% | 44.88% | YES | — |
| Out Of Sample | 9.15% | 20.09% | 0.82 | 0.70 | 18.74% | 48.34% | NO | cagr_below_v10_1 |
| Full | 10.81% | 14.00% | 0.92 | 0.55 | 18.74% | 48.41% | NO | cagr_below_v10_1 |

**Decision:** V11 wins the risk side — higher Sharpe and roughly one-third
of V10.1's drawdown in every window — but loses the out-of-sample return side
(9.15 % vs 20.09 % CAGR) and loses full-sample CAGR (10.81 % vs 14.00 %).
The promotion gate therefore stays **closed**. V11 remains a research engine
and does not enter the 20-session paper A/B yet.

## 7. Robustness and required tests

`trading/tests/test_strategy_v11.py` proves the following bind:

- ranking determinism and alphabetical tie-break;
- inverse-vol sizing, half-Kelly cap, 25 % sector cap and 1.25× hard cap
  rejection (`RiskLimitError`, not a silent clamp);
- breaker missing-baseline initialisation, trip, entry block, recovery and
  stuck-halt review reset;
- stepped regime brake (75 / 50 / 25 %) and the separate extreme zero branch;
- split and dividend adjustment, point-in-time delisting;
- walk-forward in-sample and out-of-sample reporting;
- simulator commissions, slippage, margin and borrow accounting.

## 8. Reproduce

```bash
python manage.py test trading.tests.test_strategy_v11 -v 1
```

The data generator is `build_synthetic_snapshot(seed=11)`; there are no
random calls outside the seeded generator, so the report is reproducible.
