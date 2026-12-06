# T-V16: volatility risk premium (free data) - target 40%+/low DD

Three roles, played in order every turn. Be rigorous, not polite.

## Role 1 - BUILDER
Propose one concrete construction using ONLY free data in this repo:
SVXY, VIXY, UVXY, VXX, SPY, QQQ, TLT, HYG, LQD, GLD, plus `^VIX` and `^VIX3M`
if the loader can fetch them.

The volatility risk premium is the one return source we have not tested:
- **Short-vol carry**: hold SVXY while the VIX term structure is in contango
  (`^VIX < ^VIX3M`) and SVXY is above its 200-session SMA; go to cash on
  inversion or trend break. Vol-target the sleeve at 10-15%.
- **Long-vol hedge**: VIXY/UVXY only when the curve inverts, sized small.
- **Carry proxies**: HYG/LQD spread, TLT/TIP, GLD real-rate proxy.
- Combine the surviving sleeve with the 185d/8-ETF trend book and V10.1.

## Role 2 - RED TEAM
Attack the proposal with specific mechanisms: 2018-02-05 (XIV termination,
SVXY -90% day), contango decay, ETN closure risk, survivorship of the fund
list, look-ahead in the term-structure signal, costs. Name the exact failure
date and what it would do to the book.

## Role 3 - GATEKEEPER
Accept nothing that is not, on honest out-of-sample data:
- CAGR >= 40%, AND
- MaxDD <= 25% (or state the exact DD and reject if above),
- with a Monte Carlo 5th-percentile CAGR > 0 and P(touch 50% DD) < 10%.

If the best honest construction is below the bar, say the number and its DD,
then propose the next mechanism to try. Do not restate "it is impossible";
produce the closest construction and the gap.

## Hard rules
- Real prices only; no synthetic series; no back-filled tickers.
- Report the 2018-02-05 stress day for every short-vol row.
- No V10.1/execution/settings edits, no orders, no printed credentials.
- Deterministic seeds. Do not commit or push; the controller commits.
- Never touch `main`; work only on this branch.

## Deliverable
`docs/strategy_v16_vol.md`: builder proposal, red-team attack, gatekeeper
verdict, and the table (CAGR, Sharpe, MaxDD, worst day, MC 5th-pct CAGR,
P(50% DD)) for each construction.

## Council additions (Builder, round 1) - test after the carry sleeve

2. **Leverage-drag harvesting**: beta-neutral pair, long 1x sector ETF and short
   the matched 2x/3x fund (e.g. XLK vs ROM), rebalanced monthly. The short leg
   bleeds from daily-reset decay in choppy markets. Test net of costs and state
   the failure mode: a sustained trend makes the short leg lose more than the
   drag income.
3. **VIX-spike mean reversion**: buy UPRO/TQQQ only after a VIX percentile
   extreme, exit on normalisation. Test entry timing (first spike vs second)
   and sequential-crash losses.

Both use only free data. Keep the Gatekeeper bar: report CAGR, MaxDD, 2018-type
stress, MC 5th percentile, and reject anything below 40% CAGR / 25% MaxDD
without softening the bar.
## Red Team demand: execution-staleness stress (free, run next)

Take the best <=25% DD blend (29/52/19 V10/trend/SV-high+hedge) and rerun it
with:

1. every signal delayed by one full session (decision at N close used at N+2
   open instead of N+1),
2. a 3-sigma gap applied to the SV sleeve at the worst point (use the largest
   observed one-day move as the stress input),
3. the 2018-02-05 stale-signal case explicitly forced (hold SVXY through the
   inversion).

Report CAGR, MaxDD, and the 2018-02-05/06 two-session loss for each. If the
1-day-delayed book's MaxDD stays under 30%, the blend is paper-eligible; if it
blows through, state the DD and stop.

Do not change weights to repair the stressed result; the point is robustness,
not a prettier number.
## Gatekeeper-approved falsification test: SPY put-spread carry

The Gatekeeper ruled that a VIX-implied model may be used to KILL an idea, never
to promote it. Run exactly this, once, and label the result "UNREJECTED" or
"FALSIFIED" - never "candidate".

Rules:
- Monthly, sell a 1-month SPY put spread: short put 5% OTM, long put 15% OTM.
- Size so the maximum loss (width minus credit) is at most **4% of equity**.
- Price both legs with Black-Scholes at flat IV = same-day VIX close.
- One-sided penalties so every unknown hurts:
  * long put IV = VIX + delta_skew,
  * short put IV = VIX - delta_skew,
  * delta_skew from the free VIX3M/VVIX spread (state the mapping),
  * add **2x** the measured ETF half-spread to each leg,
  * no mid fills: pay the worse side on entry and exit.
- Hold to expiry or close at 21 DTE; roll monthly. Cash-secured, capped loss.
- Window 2011-2026, real ^VIX/^VIX3M/VVIX/SPY prices only.

Report: CAGR, Sharpe, MaxDD, 2018-02-05 and 2020-03-16 gap-through P&L, MC
5th-percentile CAGR, P(touch 25% DD). Compare with the V16 best blend.

Verdict rule: if net edge after all penalties is positive over the sample, mark
**UNREJECTED - still not a candidate**; if negative, mark **FALSIFIED** and
close the options door. Do not tune strikes or sizing to rescue it.