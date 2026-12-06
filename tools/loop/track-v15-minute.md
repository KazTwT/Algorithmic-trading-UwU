# T-V15: free minute-bar test (Alpaca IEX)

Data is free through the Alpaca market-data API already in the repo secrets.
Use it to test the only things daily bars cannot answer. Store nothing large in
the repo: fetch inside the job, write only the report and a small JSON.

## Scope (keep the job bounded)

- Symbols: SPY, QQQ.
- Window: 2020-01-01 -> 2026-12-04 (if IEX history is shorter, use what exists
  and say so).
- Timeframe: 1-minute bars, feed `iex`, adjustment `all`.
- Do not download more than the two symbols and that window.

## Tests

1. **Opening reversal**: rank the first-30-minute return; buy the weakest and
   short/sell the strongest (or long-only weakest if shorting is unavailable),
   exit at the close. Report net of 5 and 10 bps per side.
2. **Last-30-minute momentum**: buy names up in the final 30 minutes, hold to
   the next open, exit at the auction. Report net of 5 and 10 bps.
3. **Auction vs continuous**: compare the close-to-open capture when entering
   at the closing auction and exiting at the opening auction versus mid-session
   VWAP fills. State the fill assumptions explicitly.

For each: gross and net annualised return, Sharpe, MaxDD, turnover, worst day.
If net Sharpe < 1.0 after 10 bps, say so and stop that test.

## Honesty

- No synthetic bars, no back-fill, no interpolating missing minutes.
- IEX is a single venue: report what share of consolidated volume that implies
  and why fills may be optimistic.
- Minute data does not include the auction prints; state that limitation
  instead of pretending.
- If the data pull fails or is too thin, report that and stop.

## Rules

- No V10.1/execution/settings edits, no orders, no credentials printed.
- Do not commit large data files; commit only `docs/strategy_v15_minute.md`
  and a small results JSON.
- Do not touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v15_minute.md` with the three tests, net Sharpe/DD, and a plain
verdict: does any intraday edge survive free-data costs?
