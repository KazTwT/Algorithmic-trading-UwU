# T-V10D: V10.1 signal, diversified execution

Keep V10.1's signal and regime ladder exactly as they are. Change only **how**
the position is implemented, so no single ticker ever holds the whole account.

## Why

V10.1 currently puts 100% of the book into one of TQQQ / QLD / QQQ / BIL. The
operator's objection is concentration, not the signal. Effective exposure can be
built from a mix of leverage levels:

- TQQQ = 3x QQQ, QLD = 2x QQQ, QQQ = 1x.
- A blend reaches any exposure between 1x and 3x without a 100% single-name
  position.

Defensive mode is the same problem: 100% BIL. Split across BIL, SHY and cash if
data allows (SHY may be absent from `data/yahoo_v10`; fall back to BIL + cash
and say so).

## Variants (one deterministic run each)

Keep the same signal dates, the same fill rule, the same cost model.

1. **Cap 50%**: RISK_ON = 50% TQQQ + 50% QLD (2.5x). Lower-vol rung =
   50% QLD + 50% QQQ (1.5x). Defensive = BIL/SHY/cash split.
2. **Cap 40%**: 40% TQQQ + 40% QLD + 20% QQQ (2.2x); next rung
   60% QQQ + 40% QLD; defensive split.
3. **Cap 33%**: equal thirds TQQQ/QLD/QQQ (2.0x); next rung equal thirds
   QLD/QQQ/cash (1.33x); defensive split.
4. **Cap 25%**: 25% TQQQ + 25% QLD + 25% QQQ + 25% cash (1.5x).
5. **Control**: unchanged V10.1 (100% single fund).

For each: report CAGR, Sharpe, MaxDD, worst year, Calmar, turnover, cost, and
the maximum weight any single fund ever reached.

## Gate

- MaxDD <= 40% for a promotable row,
- OOS Sharpe as high as possible; report honestly if below V10.1's 0.82,
- is Calmar better than V10.1's 0.74? That is the main question.

## Rules

- Do not change the signal, the SMA buffer, the vol ladder or the universe.
- No V10.1 code edits, no execution/settings edits, no orders, no credentials.
- No synthetic data. Real prices only.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v10_diversified.md`: the variant table, the year table for the
best row against V10.1 and the blend, and a verdict: does diversified execution
improve risk-adjusted return, or does it just dilute the edge?

Reply `DONE` when the variants are measured.

## Max-return frontier (operator prioritises return over Sharpe)

The operator has said return matters more than risk-adjusted metrics. Measure the
return frontier honestly, with the drawdown and ruin statistics attached:

- **V10.1 sleeve** at gross 1.0x, 1.25x, 1.5x, 2.0x (margin at the pinned 7.5%).
- **Risk-parity blend** at 1.0x, 1.5x, 2.0x.
- **Trend book** at 2x and 3x vol-scaled.

For each: OOS CAGR, MaxDD, worst year, margin interest, and Monte Carlo
(1,000 paths) 5th-percentile CAGR, 95th-percentile MaxDD, and the probability of
ever touching a 50% drawdown.

Rules: above 1.25x is a labelled diagnostic and not promotable. No signal edits,
no V10.1 code changes, no orders. Report the recovery fact for each row (after
a 50% loss the book needs +100% just to get even).

The deliverable is one table: return vs drawdown vs ruin probability, so the
operator can choose the risk they actually want.
## 2x gross with drawdown control (operator's chosen base)

The operator wants V10.1 at **2x gross** but with the drawdown reduced. Keep the
V10.1 signal and ladder; add overlays and measure each honestly.

Baseline: V10.1 at 2x gross (margin at 7.5%), no overlay. Report its CAGR and
MaxDD first so the overlays are measured against a real number.

Overlays, one per turn, then combined:

1. **Vol targeting**: scale = min(2.0, target_vol / trailing 63-session vol),
   with target vols 15%, 20%, 25%, 30%. Never scale above 2.0x.
2. **Drawdown brake**: track equity high; cut gross to 1.5x at -10% DD, 1.0x at
   -20%, 0.5x at -30%, restore one step after a 5% recovery. Hysteresis to
   avoid whipsaw.
3. **Crash filter**: go to cash when QQQ is below its SMA50 OR SPY 20-session
   vol is above its trailing 80th percentile; re-enter when both clear.
4. **Diversified 2x**: build 2x from TQQQ/QLD/QQQ with a 50% per-fund cap
   (e.g. 50% TQQQ + 50% QLD = 2.5x; adjust weights to hit exactly 2x).
5. **Combined**: best vol target + drawdown brake + crash filter + diversified
   execution. This is the row the operator actually wants.

For every row: CAGR, MaxDD, worst year, Calmar, margin interest, Monte Carlo
5th-percentile CAGR and 95th-percentile MaxDD, and the probability of a 50% DD.

Target to report against: CAGR >= 30% with MaxDD <= 35%. Say plainly if it is
not reachable; do not tune individual years.

Rules unchanged: no signal edits, no V10.1 code changes, no orders, no
credentials. Above 1.25x is labelled diagnostic.