# T-V11LS: long/short momentum with inverse funds (READY, NOT RUN)

Status: spec only. Do not launch until the operator says so.

## Idea

Remove the long-only constraint. The candidate pool contains both the 3x long
and the 3x inverse of each index/sector, so a downtrend is a profit engine
rather than a reason to sit in cash. The book is still "long an ETF" - no short
selling, no borrow, no margin model.

## Pool

Long side (3x): TQQQ UPRO TNA FAS SOXL LABU NAIL RETL DFEN DUSL UTSL CURE YINN EDC
Inverse side (3x): SQQQ SPXU TZA FAZ SOXS LABD NAIL-inverse? (use only funds with
real history) SRS DRV
Bonds: TMF (3x long 20y), **TMV (3x inverse 20y)**, TYD, TYO
Real assets: UGL (2x gold), UCO (2x oil), GLL (2x inverse gold)
Cash: **BIL** (always in the candidate set)

Every ticker's inception date must be checked; a fund that did not exist cannot
be back-filled. List the usable history window and the funds that drop.

## Guardrails (operator additions, mandatory)

1. **TMV in the pool.** In rate-hike cycles long bonds trend down more cleanly
   than equities. TMV is a first-class candidate, not a hedge. Report its
   contribution by year, especially 2022.
2. **BIL as the fallback.** If neither the 3x long nor the 3x inverse of a
   candidate clears the **5-10 session persistence filter**, park that sleeve in
   BIL rather than forcing an inverse trade. Report how often the book sits in
   cash.
3. **Asymmetric inverse treatment.** Bear rallies snap back faster than bull
   dips. Use **either** a smaller cap on inverse positions (e.g. 0.75x the long
   weight) **or** a faster exit on inverses (e.g. 5 sessions vs 10), test both,
   and report which preserves more crash profit after whipsaw.

## Signal

- Rank every eligible fund by 63/126-session trend; long the strongest positive
  trend, inverse the strongest negative trend.
- Require the trend to persist 5-10 sessions before entry (whipsaw filter).
- Monthly or 2-week rebalance; exits on trend flip or the faster inverse rule.
- Vol target optional; gross <= 1.0x for promotable rows.

## Reporting (must include)

- CAGR, Sharpe, MaxDD, worst year, Calmar, turnover, cost.
- Number of long / inverse / cash months.
- 2022 and 2026 (down years) contribution by sleeve.
- Decay cost of inverse funds: compare a 3x inverse held 1 day vs 10 sessions in
  a choppy month.
- Monte Carlo: 5th-percentile CAGR, 95th-percentile MaxDD, P(50% drawdown).
- Whipsaw count: entries reversed within 5 sessions.

## Rules

- No crypto, no V10.1/execution/settings edits, no orders, no credentials.
- No synthetic series; use real adjusted prices for every fund.
- Labelled diagnostic until it passes IS/OOS and MC honestly.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.
