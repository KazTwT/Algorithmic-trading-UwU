"""Append Addendum 12 (the drawdown frontier) to the three reports.

Idempotent: guards on the heading, not on the phrase, because the phrase appears
inside the body text.
"""
import os

HEAD = "## Addendum 12 - the drawdown frontier"

BODY = """
## Addendum 12 - the drawdown frontier

**Question.** How low can maxDD go while the strategy still earns a usable
return? Earlier DD work (`dd_brake_lab.py`, `dd_guard.json`, `dd_overlay.json`)
answered this on the *realised return series*, which Addendum 11 showed is
invalid: `target_vol=0.99` scales gross off the realised equity path, so a
multiplier on returns is not a multiplier on the book. Those results are void.

**Method.** `tools/loop/dd_frontier.py` (20 full `EH.engine` runs, 489s) adds a
path-aware hook `expo2(j, equity[j])` at `edge_hunt.py:116`. It receives the
equity already realised at the decision close, so a drawdown brake is now
implementable exactly rather than approximated. The brake is evaluated at
rebalance frequency (`V8.REBAL = 5`), which is what a live implementation would
do. Every row below is one engine run plus a 1000-path bootstrap.

### The frontier is the leverage ladder

| leverage | CAGR | Sharpe | maxDD | survival | DD/CAGR |
|---|---|---|---|---|---|
| 1.00x | 19.96% | 1.216 | -17.01% | 9.5% | 0.852 |
| 1.50x | 30.31% | 1.221 | -24.83% | 48.1% | 0.819 |
| 2.00x | 40.79% | 1.226 | -32.20% | 70.8% | 0.789 |
| 2.50x | 51.25% | 1.233 | -39.15% | 79.7% | 0.764 |

Sharpe is flat to three decimals across a 2.5x range of leverage. That is the
whole result: **maxDD here is a pure volatility phenomenon.** It scales with
CAGR at a near-constant ratio of 0.76-0.85, and the ratio *improves* slightly
with leverage, so leverage is mildly efficient for drawdown per unit of return.
There is no setting of this strategy that produces low drawdown at high return,
because drawdown is a function of vol and Sharpe and Sharpe does not move.

### Every brake is dominated by simply de-levering

`excess = ladder_maxDD - brake_maxDD` at matched CAGR. Positive means the brake
is worse than just running less leverage.

| config | CAGR | maxDD | ladder at same CAGR | excess |
|---|---|---|---|---|
| hard 0.08/0.50 @1.50x | 21.45% | -19.85% | -18.14% | +1.71 |
| hard 0.08/0.50 @2.00x | 26.31% | -26.02% | -21.81% | +4.21 |
| ramp 0.08-0.25/0.25 | 30.73% | -28.70% | -25.13% | +3.57 |
| hard 0.08/0.50 +p1.5 | 31.54% | -30.32% | -25.69% | +4.63 |
| hard 0.08/0.50 | 33.21% | -31.99% | -26.87% | +5.12 |
| hard 0.12/0.50 | 34.27% | -31.99% | -27.61% | +4.38 |
| hard 0.16/0.50 | 41.40% | -31.99% | -32.61% | -0.62 |

16 of 17 brake configurations are strictly dominated. The single apparent
exception, `hard 0.16/0.50` at 41.40% / -31.99%, buys 0.62pp of drawdown - inside
noise - and costs 9.85pp of CAGR against the 2.50x baseline. It is a tie at best.

### Why the brakes fail

They are lagging. By the time drawdown reaches 8% the loss has already been
taken; cutting gross to 0.50 only slows the bleed, and the recovery you miss
costs more than the bleed you avoid. The extreme case makes it obvious: a full
de-gross at 8% drawdown (`hard 0.08/0.00`) returns **-0.96% CAGR** with a -9.90%
maxDD. It converts a 51% strategy into a flat line.

Five separate configurations land on exactly -31.99% maxDD. That is not a
coincidence: the binding drawdown occurs while the brake is already saturated at
its floor, so the *floor* sets the drawdown, not the trigger. A brake whose floor
is 0.50 cannot protect against a drawdown that happens at 0.50 gross.

### Vol targeting is the same story

From Addendum 5, at 2.00x: `target_vol` 0.30 gives 32.31% / -27.24%. The ladder
at 32.31% CAGR gives -26.24%. Vol targeting is 1.0pp *worse* than the ladder at
matched return. It is de-levering with extra steps, exactly as Addendum 5 said.

### Is maxDD near 0% attainable?

**No, not at a usable return.** maxDD is bounded below by 0 by construction, so
"positive drawdown" is not a thing, and the frontier is a straight line through
the origin rather than a curve that flattens near zero. Read off the ladder:

- maxDD -17% is the floor, at 1.00x, and it costs the plan (survival 9.5%)
- maxDD -20% -> ~23.9% CAGR
- maxDD -25% -> ~30.6% CAGR
- maxDD -30% -> ~37.7% CAGR
- maxDD -39% -> ~51.0% CAGR

The tuition plan needs 29.70% CAGR, which the ladder delivers at ~1.47x with a
maxDD of about **-24.4%**. That is the honest operating point: roughly a quarter
of the account gone at the worst moment, in exchange for funding the plan.

The lowest-maxDD configuration that still clears 20% CAGR is
`hard 0.08/0.50 @1.50x` at 21.45% / 1.091 / -19.85% / survival 18.3% - and it is
dominated by plain 1.50x leverage, which earns 30.31% at -24.83%. If drawdown
tolerance is the binding constraint, the answer is to run less leverage, not to
add a brake.

**Bottom line: the drawdown lever is leverage. Nothing else in this universe
moves maxDD without moving CAGR by more.**
"""


def main():
    for path in ("results/REPORT.md", "results/FINAL.md",
                 "results/HANDOFF_CHATGPT_2.md"):
        if not os.path.exists(path):
            print(f"skip {path} (missing)")
            continue
        txt = open(path, encoding="utf-8").read()
        if HEAD in txt:
            print(f"skip {path} (already has addendum 12)")
            continue
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n" + BODY)
        print(f"appended to {path} ({len(txt.splitlines())} -> "
              f"{len(open(path, encoding='utf-8').read().splitlines())} lines)")


if __name__ == "__main__":
    main()
