# T-V11SPRINT - systematic ETF-family audit

**Status:** research only. Date: 2026-12-05. Branch: `loop/v11-sprint`.
No commits, pushes, orders or credentials were touched. V10.1, the execution
path, broker adapters, settings and live risk limits are unchanged. The new
work is one research runner plus this report.

The stock-momentum family was rejected on point-in-time data (2.11% OOS in the
prior track). This sprint stops arguing about one family and tests ten
pre-declared families on the bias-free `data/yahoo` ETF snapshot with one
runner, one cost model and one date split.

## 1. Data, clock and costs

- **Universe:** the 17 real ETFs in `data/yahoo`: SPY, QQQ, IWM, EFA, TLT, GLD,
  XLE, XLF, XLK, XLV, XLI, XLP, XLU, XLB, XLRE, XLY, XLC. ETFs do not delist,
  so this universe has no survivorship bias. XLRE starts in 2015-10 and XLC in
  2018-06; a ticker is unavailable before its first real bar.
- **Dates:** in-sample 2010-01-04 through 2018-12-31, out-of-sample
  2019-01-01 through 2026-12-02.
- **Capital:** $250,000 fresh at the start of each period. Cash-only for every
  family except the labelled leverage frontier.
- **Clock:** a signal is computed on session N's close and filled at session
  N+1's open. No future bar, membership backfill or synthetic data is used.
- **Costs:** the shared `trading.services.execution_costs.CostModel` defaults:
  zero per-share commission, 5 bps half-spread rising to 35 bps for less liquid
  names, square-root impact, SEC/TAF fees on sales, 7.5% margin interest on a
  debit cash balance and 3% annual borrow on short notional. Volume is capped at
  5% of the prior session.
- **Portfolio:** target weights are rebuilt exactly when the rule's target
  changes, with a 20% relative drift band between target changes. An empty
  target liquidates. Stop rules are evaluated on the close and executed on the
  next open.
- **Turnover** is annualised traded notional divided by average equity. **Cost**
  is the OOS total in dollars and as a percentage of the $250,000 initial.

The runner is `tools/v11_sprint_runner.py`. It only reads the committed CSVs;
it never downloads data, never touches the live engine and never trades.

## 2. Gate

A promotable row must have all of the following:

- IS CAGR >= 7.90%
- OOS Sharpe > 1.0
- OOS MaxDD <= 30%
- no leverage above 1.25x
- every OOS calendar year positive where possible

The operator's desired 30-40%/yr is the objective, not a relaxed gate. The
real CAGR is reported even when it is far below 28%.

## 3. Family results

All rows use the same runner, costs and dates. `5a`/`5b` are the two required
risk-parity variants. Cost is the OOS total and the percentage of initial
capital. The verdict column applies the gate above.

| # | Family | IS CAGR | OOS CAGR | IS Sharpe | OOS Sharpe | IS MaxDD | OOS MaxDD | Worst OOS year | OOS turnover | OOS cost | Verdict |
|---:|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---|
| 1 | Cross-sectional 12-1 momentum | 7.62% | 14.98% | 0.64 | 0.95 | 21.05% | 24.76% | 2022 +1.92% | 6.20x | $11,768 (4.71%) | fail: IS CAGR 7.62%, OOS Sharpe 0.95 |
| 2 | Short-term reversal | 5.11% | 6.10% | 0.45 | 0.43 | 23.41% | 40.09% | 2022 -30.06% | 90.22x | $142,472 (56.99%) | fail: IS CAGR, Sharpe, DD, 2022 |
| 3 | Dual momentum | 5.99% | 15.46% | 0.47 | 0.84 | 23.13% | 31.40% | 2026 +4.76% | 6.54x | $12,814 (5.13%) | fail: IS CAGR, Sharpe, DD |
| 4 | Sector rotation | 7.11% | 10.61% | 0.62 | 0.80 | 20.58% | 17.93% | 2022 -10.15% | 9.37x | $14,736 (5.89%) | fail: IS CAGR, Sharpe, 2022 |
| 5a | Risk parity, no trend | 7.16% | 9.22% | 0.97 | 0.90 | 10.23% | 22.39% | 2022 -15.92% | 1.08x | $1,633 (0.65%) | fail: IS CAGR, Sharpe, 2022 |
| 5b | Risk parity + SMA200 trend | 4.80% | 9.87% | 0.54 | 0.84 | 24.22% | 19.42% | 2022 -17.80% | 5.43x | $8,717 (3.49%) | fail: IS CAGR, Sharpe, 2022 |
| 6 | Pairs / stat-arb | -1.77% | -3.56% | -0.40 | -0.44 | 18.39% | 31.58% | 2022 -16.12% | 14.58x | $32,517 (13.01%) | fail: negative IS and OOS |
| 7 | Fast/slow trend blend | 5.53% | 7.26% | 0.73 | 0.73 | 11.44% | 21.99% | 2022 -8.95% | 1.86x | $2,518 (1.01%) | fail: IS CAGR, Sharpe, 2022 |
| 8 | Turn-of-month | 1.06% | 4.79% | 0.18 | 0.57 | 15.17% | 15.24% | 2025 -6.14% | 24.14x | $31,302 (12.52%) | fail: IS CAGR, Sharpe, negative year |
| 9 | Crash-protected trend | 5.24% | 7.20% | 0.89 | 0.86 | 8.21% | 15.62% | 2022 -10.60% | 1.49x | $2,055 (0.82%) | fail: IS CAGR, Sharpe, 2022 |

**No family passes the gate.** The closest is family 1, which misses only by
0.28 IS CAGR points and 0.05 OOS Sharpe points; family 3 has the highest OOS
CAGR but a 31.40% drawdown and a 0.84 Sharpe. The best real OOS CAGR among
families 1-9 is **15.46%**, far below the 28-40% objective.

### 3.1 Family definitions and one-line diagnosis

1. **Cross-sectional 12-1 momentum:** rank all 17 ETFs by 12-minus-1 return,
   hold the top five with positive absolute momentum, monthly, inverse-vol
   weights. Best all-year record (every OOS year positive) but IS CAGR is just
   under the floor and Sharpe is just under 1. This is the most credible
   family and the only one that is close on every risk line.
2. **Short-term reversal:** buy the three worst five-day performers above their
   SMA200, equal weight, four-session hold, 5% close-triggered stop. The signal
   is real but the 90x turnover costs 57% of capital; 2022 loses 30% and the
   drawdown is 40%. Dead at this cost model.
3. **Dual momentum:** absolute 12-minus-1 > 0 and relative top three, monthly,
   equal weight. Highest OOS CAGR at 15.46% with every OOS year positive, but
   the IS return is only 5.99% and the 2020 drawdown is 31.40%. Worth further
   work only as a research family, not as a promotable row.
4. **Sector rotation:** top three of the eleven sector ETFs by 63-session
   momentum, monthly, cash when SPY is below its SMA200. Good drawdown control
   (17.93%) but the market filter cuts the IS return to 7.11% and 2022 is
   negative. Not dead, but not enough return.
5. **Risk parity:** inverse-vol across SPY, TLT and GLD, monthly. The no-trend
   version has the best IS Sharpe in the sprint (0.97) and the lowest costs,
   but OOS CAGR is 9.22% and 2022 loses 15.92%. The SMA200 filter lowers the
   drawdown slightly but also lowers the IS return and makes 2022 worse.
   Useful as a defensive sleeve, not as the return engine.
6. **Pairs / stat-arb:** z-score of the log spread for SPY/QQQ and XLE/XLB,
   enter at |z| >= 2, exit at z = 0, dollar-neutral. GLD/SLV cannot be formed
   because SLV is not in the pinned universe, so the two available pairs are
   used. It loses money in-sample and out-of-sample. Dead.
7. **Fast/slow trend blend:** 6-month and 12-month votes per ETF, full size
   when both are positive, half size when split, monthly. Very low cost and a
   21.99% drawdown, but 7.26% OOS CAGR is not close to the objective. A useful
   risk-control component, not a standalone strategy.
8. **Turn-of-month:** long SPY in the last two and first three sessions of each
   month, flat otherwise. On this 2010-2026 snapshot the effect is weak
   (1.06% IS CAGR, 4.79% OOS) and 2025 is negative. It is not credible enough
   to pursue. Dead.
9. **Crash-protected trend:** family 7 at 70% plus a 30% inverse-vol TLT/GLD
   sleeve. It cuts MaxDD from 21.99% to 15.62% and IS MaxDD from 11.44% to
   8.21%, but the return falls from 7.26% to 7.20% and 2022 gets worse
   (-10.60% versus -8.95%). Protection works; the underlying trend return is
   too small to protect into a 30-40% target.

## 4. Best family: dual momentum (family 3)

Family 3 is selected as the "best family" for the leverage frontier because it
has the highest OOS CAGR of families 1-9. It is **not** a gate pass.

| Metric | IS | OOS |
|---|---:|---:|
| CAGR | 5.99% | 15.46% |
| Sharpe | 0.47 | 0.84 |
| MaxDD | 23.13% | 31.40% |
| Worst year | 2011 -6.15% | 2026 +4.76% |
| Annualised turnover | 7.10x | 6.54x |
| Cost | $11,517 (4.61%) | $12,814 (5.13%) |
| Average / max gross | 0.88x / 1.00x | 1.00x / 1.00x |
| Final equity on $250k | $421,466 | $778,149 |

### 4.1 OOS year table

| Year | Return | Sharpe | MaxDD |
|---|---:|---:|---:|
| 2019 | +23.41% | 2.01 | 5.47% |
| 2020 | +10.96% | 0.48 | 31.40% |
| 2021 | +18.79% | 0.99 | 9.30% |
| 2022 | +8.74% | 0.50 | 14.76% |
| 2023 | +6.24% | 0.47 | 12.30% |
| 2024 | +25.23% | 1.59 | 9.16% |
| 2025 | +26.25% | 1.70 | 11.48% |
| 2026 | +4.76% | 0.36 | 15.13% |

Every OOS year is positive, but four of the eight years earn less than 11% and
the book still draws down 31.40% in 2020. That is a real return series, not a
30-40% engine.

### 4.2 IS year table

| Year | Return | Sharpe | MaxDD |
|---|---:|---:|---:|
| 2010 | 0.00% | 0.00 | 0.00% |
| 2011 | -6.15% | -0.16 | 23.13% |
| 2012 | +3.22% | 0.39 | 8.52% |
| 2013 | +33.12% | 2.38 | 6.41% |
| 2014 | +15.23% | 1.15 | 7.78% |
| 2015 | +3.78% | 0.32 | 12.04% |
| 2016 | -2.95% | -0.15 | 14.00% |
| 2017 | +18.72% | 1.70 | 6.16% |
| 2018 | -5.12% | -0.14 | 22.44% |

2010 is flat because the 12-month warm-up is not available at the start of the
snapshot; no synthetic history is backfilled.

## 5. Family 9 versus its pure trend book

Family 9 is the family-7 trend book with a fixed 30% TLT/GLD sleeve, split by
inverse volatility. This is the required crash-protection comparison:

| Book | IS CAGR | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year |
|---|---:|---:|---:|---:|---:|---:|
| Pure fast/slow trend (family 7) | 5.53% | 11.44% | 7.26% | 0.73 | 21.99% | 2022 -8.95% |
| Trend + TLT/GLD sleeve (family 9) | 5.24% | 8.21% | 7.20% | 0.86 | 15.62% | 2022 -10.60% |

The sleeve does what it is supposed to do on drawdown: OOS MaxDD falls by 6.37
points and IS MaxDD by 3.23 points. It does not improve the worst year, because
the sleeve itself lost in 2022, and it gives up 0.06 OOS CAGR points. A
drawdown tool, not a return fix.

## 6. Family 10: leverage frontier on dual momentum

The frontier wraps family 3 in an ex-ante volatility target. The scale is
`target_vol / trailing-63-session portfolio volatility`, using only returns
through the decision close. The scale is refreshed monthly. A cap of 1.25x is
the promotable ceiling; the 2.00x grid is a labelled diagnostic only.

No row reaches the 28-40% objective. The only row that stays inside the 1.25x
ceiling and under 40% drawdown is the 10% target with the 1.25x cap: 9.62% OOS
CAGR, 0.81 Sharpe, 22.48% MaxDD. It is acceptable on leverage and drawdown but
still fails the IS return and OOS Sharpe gate, so it is not a promotion. Higher targets buy return with drawdown and,
above the 1.25x cap, with leverage that is not promotable.

| Leverage cap | Target vol | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year | Actual max gross | OOS turnover | OOS cost | Label |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| 1.25x | 10% | 6.63% | 9.62% | 0.81 | 22.48% | 2026 +0.21% | 1.25x | 5.75x | $12,770 (5.11%) | DD/leverage eligible; not a gate pass |
| 1.25x | 15% | 6.82% | 13.18% | 0.81 | 28.31% | 2026 +0.10% | 1.27x | 7.47x | $33,730 (13.49%) | diagnostic: gross > 1.25x |
| 1.25x | 20% | 6.27% | 15.06% | 0.77 | 33.18% | 2026 +1.55% | 1.27x | 8.15x | $59,680 (23.87%) | diagnostic: gross > 1.25x |
| 1.25x | 25% | 5.54% | 15.89% | 0.74 | 37.97% | 2026 +2.95% | 1.27x | 8.21x | $77,132 (30.85%) | diagnostic: gross > 1.25x |
| 1.25x | 30% | 5.44% | 16.96% | 0.77 | 37.97% | 2026 +3.64% | 1.27x | 8.24x | $89,295 (35.72%) | diagnostic: gross > 1.25x |
| 1.25x | 35% | 5.42% | 16.96% | 0.77 | 37.97% | 2026 +3.74% | 1.27x | 8.28x | $90,659 (36.26%) | diagnostic: gross > 1.25x |
| 2.00x | 10% | 6.73% | 9.61% | 0.81 | 22.48% | 2026 +0.21% | 1.29x | 5.76x | $12,822 (5.13%) | diagnostic: 2.00x cap |
| 2.00x | 15% | 7.78% | 13.14% | 0.76 | 32.64% | 2026 -0.88% | 1.94x | 8.77x | $56,471 (22.59%) | diagnostic: 2.00x cap |
| 2.00x | 20% | 7.07% | 15.26% | 0.71 | 39.50% | 2026 -2.85% | 2.07x | 11.00x | $125,841 (50.34%) | diagnostic: 2.00x cap |
| 2.00x | 25% | 5.84% | 16.96% | 0.69 | 44.14% | 2026 -3.99% | 2.06x | 12.42x | $201,271 (80.51%) | diagnostic: 2.00x cap |
| 2.00x | 30% | 4.92% | 17.50% | 0.65 | 48.90% | 2026 -2.91% | 2.06x | 13.19x | $259,500 (103.80%) | diagnostic: 2.00x cap |
| 2.00x | 35% | 3.70% | 17.21% | 0.62 | 51.85% | 2026 -2.80% | 2.07x | 13.46x | $285,241 (114.10%) | diagnostic: 2.00x cap |

The highest diagnostic OOS CAGR is 17.50% at a 30% target with a 2.00x cap,
48.90% MaxDD and over 100% of initial capital spent on costs. It is not a
candidate. Leverage moves the frontier along the same low-return curve; it does
not create the missing 28-40%.

## 7. What is worth pursuing and what is dead

**Worth further research (not promotable):**

- **Cross-sectional 12-1 momentum (family 1).** Closest to the gate, every OOS
  year positive, 24.76% drawdown and only 6.20x turnover. It deserves a
  different data set or a different execution horizon, not more parameter
  tuning on this eight-year window.
- **Dual momentum (family 3).** Best OOS CAGR at 15.46% with no losing OOS year,
  but the 31.40% drawdown and 0.84 Sharpe keep it out. It is the right base for
  the leverage study and a reasonable candidate for a future multi-asset test.
- **Sector rotation (family 4).** 17.93% drawdown shows the market filter works;
  the return is too low because it sits in cash too often.
- **Risk parity without trend (family 5a) and crash-protected trend (family 9).**
  Both are defensive sleeves, not return engines. They are useful as risk
  overlays on a return engine that does not yet exist.

**Dead on this evidence:**

- **Short-term reversal (family 2).** The 57% cost drag and 40% drawdown kill
  it. Do not tune it.
- **Pairs / stat-arb (family 6).** Negative in both periods and expensive. Dead.
- **Turn-of-month (family 8).** Weak in-sample and out-of-sample, negative in
  2025, and not robust. Dead.
- **Fast/slow trend alone (family 7).** Too little return. Keep only as an
  input to a defensive or crash-protected book.
- **Risk parity plus trend (family 5b).** The trend filter lowers the IS return
  and makes 2022 worse; it is dominated by 5a on this sample.

**Plain answer to the operator:** on unbiased ETF data, none of the ten
pre-declared families produces 30-40%/yr. The best real OOS CAGR across the
standalone families is 15.46%, and
the best drawdown-adjusted defensive book is about 7-10% with a 15-22%
drawdown. Reaching the objective would require a different return source (for
example, a broader point-in-time equity universe or a faster signal with a
genuinely lower cost structure), not more leverage on these ETF rules.

## 8. Reproduction and guard

```bash
python tools/v11_sprint_runner.py \
  --output /tmp/v11_sprint.json
```

The run is deterministic: two identical invocations produced byte-identical
JSON. The runner reads only the pinned CSVs, decides on N's close and fills on
N+1's open, and never imports the live execution path.

On 2026-12-05 in this worktree the guarded gate passed: `manage.py check`,
`makemigrations --check --dry-run --noinput`, and the full
`trading portfolio` test run. No existing test was changed or weakened.
