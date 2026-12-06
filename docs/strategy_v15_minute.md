# T-V15 — Free minute-bar test (Alpaca IEX)

**Question:** does any intraday edge in SPY/QQQ survive realistic costs using only free IEX minute data?

**Verdict:** **No.** All three tests fail the gate of net Sharpe ≥ 1.0 at 10 bps per side.
Two of the three have no gross edge either. The only positive gross result — unconditional
overnight long exposure — has a gross Sharpe of about 1.0, but a daily round trip at even
5 bps per side turns its ~+12.7% gross CAGR into roughly −12.4% net. No parameter search was
run after the gate failed.

Data and code are read-only research artifacts. No V10.1, execution, settings, or order code
was changed. No orders were placed.

## Data, window, and honesty constraints

| Item | Result |
|---|---|
| Requested window | 2020-01-01 → 2026-12-04 |
| Actual IEX window | **2020-07-27 → 2026-12-04** |
| Symbols / timeframe | SPY, QQQ / 1-minute bars |
| Feed / adjustment | `iex` / `all` |
| Common RTH sessions | 1,585 |
| Test 1 usable days | 1,566 (both symbols had a first-30m window) |
| Test 2 usable days | 1,584 (865 invested, 719 flat; ends 2026-12-03 because it needs the next open) |
| Test 3 usable days | 1,565 (ends 2026-12-03 because it needs the next open) |

- **IEX history does not reach 2020-01-01.** The first 1-minute bar returned for both symbols
  is 2020-07-27. Nothing before that exists on this feed, so the study uses what exists and
  does not back-fill or synthesise bars.
- Only regular-session bars (09:30–16:00 ET) were used. Extended-hours bars returned by the
  API were discarded.
- Missing minutes were **never interpolated or filled**. A session is dropped if the first
  30-minute or final 30-minute window does not contain enough actual bars; QQQ loses 19
  common sessions from Test 1 for that reason. A session's open is the first actual IEX print
  between 09:30 and 09:35; closes are the last actual RTH print.
- **IEX is one venue, not the consolidated tape.** Comparing IEX minute volume with the
  consolidated daily volume already in the repo gives a median IEX share of **1.62% for SPY**
  (p10 1.10%, p90 2.57%) and **1.22% for QQQ** (p10 0.79%, p90 1.71%). The bars therefore
  cover a small fraction of volume. Treating their prints as executable fills assumes we can
  trade inside the IEX book only; it is optimistic about available size, and the prints can be
  stale or wider than the consolidated market.
- **Minute bars do not contain auction prints.** There is no official closing-auction print or
  opening-auction print in Alpaca 1-minute IEX bars. Test 3 therefore uses the last RTH minute
  close and the next session's first RTH minute open as **proxies** for the auctions. Those are
  not the auctions, so the close-to-open capture is an approximation, not an auction measurement.
- Cost is charged as a fixed bps per side on traded notional; no borrow, financing, or auction-fee model is added.

## Cost and accounting conventions

- Capital = $1. Returns are portfolio returns on that capital.
- Costs are charged on **each side actually traded**. A complete round trip is two sides, so
  “5 bps per side” = 10 bps per daily round trip and “10 bps per side” = 20 bps per daily round trip.
- Turnover is **one-way traded notional / capital per day**. A fully invested entry + exit day
  is 2.0. Annualised, that is 504× for Tests 1 and 3, and about 275× for Test 2 (it is flat on
  719 days).
- CAGR is geometric from daily net returns (252 trading days/year). Sharpe is
  `mean(daily)/std(daily) × √252` with no risk-free adjustment. MaxDD is the worst peak-to-trough
  drawdown of the daily equity curve. “Worst day” is the worst single daily net return.

## Test 1 — Opening reversal

At 10:00 ET, rank SPY and QQQ by their first-30-minute return (session open → 10:00).
Buy the weakest and short the strongest, equal dollar legs (gross 1×, net 0), and exit both
at the RTH close. The table also shows the long-only-weakest fallback in case shorting is not
available.

| Variant | Cost | CAGR | Sharpe | MaxDD | Worst day | Turnover/day |
|---|---|---:|---:|---:|---:|---:|
| Long weakest / short strongest | gross | −1.78% | −0.61 | −12.93% | −0.84% | 2.0 |
|  | 5 bps/side | −23.67% | −9.30 | −81.30% | −0.94% | 2.0 |
|  | 10 bps/side | −40.70% | −17.99 | −96.10% | −1.04% | 2.0 |
| Long only weakest | gross | −1.65% | −0.04 | −21.86% | −4.98% | 2.0 |
|  | 5 bps/side | −23.57% | −1.76 | −81.82% | −5.08% | 2.0 |
|  | 10 bps/side | −40.62% | −3.48 | −96.16% | −5.18% | 2.0 |

**Result:** there is no gross opening-reversal edge in this sample. The long/short spread loses
money before costs, and the long-only fallback is essentially flat gross. Net Sharpe after 10 bps
is far below 1.0, so this test is stopped.

## Test 2 — Last-30-minute momentum

For each symbol, measure the final-30-minute return (15:30 → close). Buy every symbol that is
up on that window at the close, equal-weight the selected names, hold overnight, and exit at the
next session's open. If neither symbol is up, stay in cash.

| Cost | CAGR | Sharpe | MaxDD | Worst day | Turnover/day |
|---|---:|---:|---:|---:|---:|
| gross | +1.40% | 0.21 | −23.55% | −4.02% | 1.09 |
| 5 bps/side | −11.64% | −1.40 | −57.47% | −4.12% | 1.09 |
| 10 bps/side | −23.02% | −2.98 | −81.38% | −4.22% | 1.09 |

**Result:** there is a tiny positive gross drift (1.4% CAGR, Sharpe 0.21, gross hit rate 29.9%),
but it is not economically meaningful and 5 bps per side already makes it clearly negative.
Net Sharpe after 10 bps is far below 1.0, so this test is stopped.

## Test 3 — Auction proxy vs continuous VWAP

Unconditional overnight exposure: equal-weight long SPY and QQQ, re-entered each close and exited
each next open. Two execution proxies are compared on exactly the same dates:

- **Auction proxy:** enter at the last RTH minute close; exit at the next session's first RTH
  minute open. This is the closest available proxy for close-auction → open-auction capture.
- **Continuous VWAP:** enter at the volume-weighted price of the final 30 minutes (15:30 → close);
  exit at the volume-weighted price of the next session's first 30 minutes (09:30 → 10:00).

Both use actual bars only; the VWAPs are volume-weighted over the bars that exist. Neither leg
contains an actual auction print.

| Fill model | Cost | CAGR | Sharpe | MaxDD | Worst day | Turnover/day |
|---|---|---:|---:|---:|---:|---:|
| Auction proxy | gross | +12.71% | 1.05 | −22.64% | −4.69% | 2.0 |
|  | 5 bps/side | −12.40% | −1.03 | −61.96% | −4.79% | 2.0 |
|  | 10 bps/side | −31.93% | −3.11 | −91.04% | −4.89% | 2.0 |
| Continuous VWAP | gross | +11.88% | 0.97 | −20.28% | −4.09% | 2.0 |
|  | 5 bps/side | −13.04% | −1.07 | −61.26% | −4.19% | 2.0 |
|  | 10 bps/side | −32.43% | −3.10 | −91.30% | −4.29% | 2.0 |

**Result:** the unconditional overnight drift is real in this window, and the last-minute/open
proxy captures slightly more than the continuous-VWAP proxy (12.7% vs 11.9% gross CAGR; Sharpe
1.05 vs 0.97). But a daily round trip costs about 25%/year at 5 bps per side and about 50%/year
at 10 bps per side, which overwhelms the gross drift. Net Sharpe after 10 bps is far below 1.0,
so this test is stopped.

## What this does and does not show

- **Does show:** with a free, IEX-only minute feed, none of the three proposed intraday rules
  produces a net Sharpe ≥ 1.0 after 10 bps per side. The opening reversal has no gross edge;
  the last-30-minute momentum effect is too small to pay for daily round trips; the overnight
  drift is visible gross but is consumed by costs.
- **Does not show:** that a consolidated-tape implementation, auction-only execution, or a
  lower-turnover version could not work. This study deliberately does not optimise, does not
  substitute synthetic fills, and does not treat IEX prints as consolidated auctions.
- **Auction caveat:** because 1-minute bars exclude auction prints, Test 3 is an
  auction-vs-VWAP *proxy* comparison. A true auction implementation would need official
  opening/closing auction data, which this free feed does not provide.
- **Fill caveat:** IEX is only ~1.2–1.6% of consolidated volume in this sample. Fills at those
  prints assume the small IEX book can absorb the trade at the observed price and do not model
  consolidated-book impact or adverse selection. Results are therefore more likely optimistic
  than pessimistic on execution, yet still fail after costs.

## Final answer

**No intraday edge measured here survives free-data costs.** All three tests are stopped at the
10 bps-per-side gate (net Sharpe < 1.0, in fact negative). The raw overnight drift is the only
interesting gross signal, and it does not cover a 5 bps-per-side daily round trip, let alone
10 bps.

Machine-readable numbers are in [`strategy_v15_minute_results.json`](strategy_v15_minute_results.json).
