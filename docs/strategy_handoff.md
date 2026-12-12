# V19 strategy handoff — external model brief (v2)

## Mission

Turn $100k into the highest after-tax CAGR achievable **at 1.0x exposure, on
free data, with a drawdown a normal person can survive.** The original 40%
after-tax target proved unrealistic at 1x; the operative target is the highest
number that survives 5 development folds + a locked holdout, with <=30% DD.
"Whatever it takes" is allowed **inside** these hard limits: US equities/ETFs,
no crypto, no paid data, no margin, no live orders.

## Hard constraints

- US equities / ETFs. No crypto. No paid data or subscriptions.
- 1.0x exposure. No margin, no margin calls.
- Taxes: 37% short-term, 20% long-term. Turnover is penalized.
- Capacity: $100k (small caps usable, nano-caps not).
- Evidence: 5 development folds + locked holdout; must win >=3/5 folds and not
  degrade the holdout.

## Free data already available (cached)

1. SEC FSDS as-filed annual fundamentals 2011-2024 (~26,600 company-years,
   3,345 tickers): nopat, invested_capital, shares, buyback, cfo, net_income,
   total_assets, net_debt, ebitda, sector, filed/accepted, prevrpt.
2. SEC Form 3/4/5 insider open-market purchases (code P), ~5,000/quarter, with
   filing date, owner, role, shares, price, value.
3. FINRA consolidated short interest, 2020-2024, bi-monthly, days-to-cover.
4. Yahoo daily OHLCV for ~1,500 current S&P 1500 names (survivorship-biased)
   plus a 69-name snapshot.
5. FRED macro (yields, credit spreads, VIX).
6. S&P 500 historical membership intervals (1,262 ticker start/end dates),
   point-in-time, no survivorship.

## Measured so far

- Insider clusters (>=2/60d): +5.85% excess at 12 months, t=4.89; portfolio
  29% dev / 17.3% holdout, -26% DD.
- Sub-$1B insider pocket: +32% event excess, FAILED 2022-2024 holdout (-4.5%).
- Momentum: 70% in the survivor universe = artifact.
- Macro stress timing: 45% in-sample, 3x levered, -60% DD = rejected.
- Tax-loss harvesting: 1.9-5.1% NAV/yr pool vs 19.1% needed for +3pp.

Failed: quality/buyback/momentum/low-vol parameter searches, squeeze screens,
small-cap concentration. The parameter loop plateaued; mechanism search is next.

## What we want

Exactly **three original mechanisms**, ranked, each with:

1. Causal story: who is forced to trade, or who knows something the market does
   not, and why it persists.
2. Precise rules: universe, signal, entry, exit, holding, position count.
3. Exact data: which dataset, which fields, how to avoid look-ahead.
4. Expected size: annualized excess, hit rate, drawdown, turnover, after-tax fit.
5. Falsifier: the one measurement that kills it.
6. Why it survives costs, taxes, and the survivorship-biased price universe.

Additionally: propose **additional free data sources** worth ingesting, ranked by
expected value, with: source name, public URL/API, license/terms summary,
fields, history depth, update cadence, how to backtest without look-ahead, and
which of your three mechanisms it enables. Examples of the kind of thing we
mean (verify before recommending): SEC 8-K/Form 10/13F/Form D, CBOE and options
chain data, FINRA/NYSE short interest and halts, index-provider announcements,
court/patent/trademark filings, government contract awards, FDA/clinical trial
calendars, EIA/USDA/NOAA data, Treasury/auction data, exchange order-flow
statistics, ETF holdings/creations, mutual-fund flows, buyback tender offers,
spin-off distributions.

Do NOT use a named public factor (momentum, value, quality, low-vol, PEAD,
carry) as the primary engine. Prefer event-driven / forced-flow mechanisms.
Output must be concrete enough to implement in deterministic Python with no
internet, and honest about probability: if nothing can clear 20% after tax at
<=30% DD, say so and explain why.
