# V19 strategy handoff — external model brief

## What we are doing

We are trying to build a $100k account into a strategy that earns as much as
possible **after tax**, at **1.0x exposure** (no margin), on **free data**, with
drawdown that a normal person can survive. The original target was ~40% after
tax; that has proven unrealistic at 1x, so the operative target is: **the highest
after-tax CAGR that survives a 30% drawdown and a frozen holdout.**

## Hard constraints

- US equities / ETFs only. No crypto, no paid data, no live orders.
- No leverage above 1.0x (no margin calls). Leveraged ETFs are allowed only if
  the drawdown is survivable.
- Taxes matter: short-term 37%, long-term 20%. High turnover is penalized.
- Capacity: $100k, so small caps are usable, but not nano-caps.
- Evidence rules: development folds + a locked holdout. A candidate must win
  at least 3 of 5 folds and not degrade the holdout.

## Data we actually have (free, cached)

1. **SEC FSDS as-filed annual fundamentals**, 2011–2024, ~26,600 company-years,
   3,345 tickers. Fields: nopat, invested_capital, shares, buyback, cfo,
   net_income, total_assets, net_debt, ebitda, sector, filed/accepted dates.
   Point-in-time (earliest accepted 10-K, prevrpt=0).
2. **SEC Form 3/4/5 insider purchases** (code P only), 2011–2024, ~5,000 per
   quarter, with filing date, owner, role, shares, price, value.
3. **FINRA consolidated short interest**, 2020–2024, bi-monthly, with
   days-to-cover.
4. **Yahoo daily OHLCV** for ~1,500 current S&P 1500 names (survivorship-biased)
   and a 69-name snapshot.
5. **FRED macro series** (yields, credit spreads, VIX) cached.
6. **S&P 500 historical membership intervals** (1,262 ticker start/end dates),
   point-in-time, no survivorship.

## What we have already measured

- Insider open-market clusters (>=2 insiders in 60 days):
  **+5.85% excess at 12 months, t = 4.89** over the equal-weight universe.
  Portfolio version: 29% dev / **17.3% holdout**, -26% drawdown.
- The sub-$1B pocket showed +32% event excess but **failed the 2022-2024
  holdout** (-4.5%).
- 12-month momentum printed 70% in this survivor universe — a survivorship
  artifact, not an edge.
- Stress-regime macro timing printed 45% in-sample, 3x levered, -60% DD —
  rejected as leverage.
- Tax-loss harvesting ceiling: harvestable pool 1.9-5.1% of NAV/yr vs 19.1%
  needed to add 3pp.

## What failed and why

Factor searches (quality, buyback, momentum, low-vol), squeeze screens, and
small-cap concentration all failed out-of-sample or were banned relabels. The
loop that searched *parameters* of one edge plateaued; the loop that searched
*mechanisms* is the new design.

## What we want from the proposing model

Exactly **three original mechanisms**, ranked, each with:

1. Causal story: who is forced to trade, or who knows something the market does
   not, and why the effect persists.
2. Precise rules: universe, signal, entry, exit, holding period, position count.
3. Exact data: which of the datasets above, which fields, and how to avoid
   look-ahead.
4. Expected size: annualized excess, hit rate, drawdown, turnover.
5. Falsifier: the single measurement that kills it.
6. Why it survives costs, taxes, and the survivorship-biased price universe.

No named public factors or books (momentum, value, quality, low-vol, PEAD,
carry, etc.) as the primary engine. Prefer event-driven / forced-flow
mechanisms. Be concrete enough to implement in a deterministic Python backtest
with no internet.
