"""Read results/dd_frontier.json and answer the question the sweep was built for.

Two things this does that the sweep itself could not:

1. Fixes the selection rule. maxDD is stored negative, so `min(..., key=maxdd)`
   picked the *worst* drawdown. The right pick is the least negative maxDD among
   configs that clear the return bar.

2. Tests whether any brake beats the leverage ladder. The ladder (base lev1.00
   -> 2.50) is a straight line in (CAGR, maxDD). If a brake point sits below that
   line it is strictly dominated: you could get the same return with less
   drawdown, or the same drawdown with more return, just by changing leverage.
   That is the only comparison that matters, because leverage is free and the
   brake is not.
"""
import json
import os

import numpy as np

ROWS = json.load(open(os.path.join("results", "dd_frontier.json")))
BAR = 20.0


def ladder():
    pts = sorted([r for r in ROWS if r["name"].startswith("base lev")],
                 key=lambda r: r["lev"])
    return [(r["cagr"], r["maxdd"]) for r in pts]


def interp_dd(cagr, pts):
    """maxDD the ladder would deliver at this CAGR (linear between rungs).

    Returns None when the CAGR is outside the ladder's range, because there is
    no leverage setting that produces it and the comparison is meaningless.
    """
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if cagr < xs[0] or cagr > xs[-1]:
        return None
    return float(np.interp(cagr, xs, ys))


def main():
    pts = ladder()
    print("leverage ladder (the free frontier)")
    for r in sorted([r for r in ROWS if r["name"].startswith("base lev")],
                    key=lambda r: r["lev"]):
        ratio = abs(r["maxdd"]) / r["cagr"]
        print(f"  {r['lev']:.2f}x  cagr {r['cagr']:>6}  dd {r['maxdd']:>7}  "
              f"sharpe {r['sharpe']:.3f}  surv {r['surv']:>5}  dd/cagr {ratio:.3f}")

    print("\nbrake configs vs the ladder at the same CAGR")
    print("  (excess = ladder_dd - brake_dd; positive means the brake is WORSE)")
    brakes = [r for r in ROWS if not r["name"].startswith("base lev")]
    for r in sorted(brakes, key=lambda r: r["cagr"]):
        want = interp_dd(r["cagr"], pts)
        if want is None:
            print(f"  {r['name']:<26} cagr {r['cagr']:>6}  dd {r['maxdd']:>7}  "
                  f"outside ladder range")
            continue
        excess = want - r["maxdd"]
        flag = "DOMINATED" if excess > 0.5 else ("tie" if abs(excess) <= 0.5 else "beats")
        print(f"  {r['name']:<26} cagr {r['cagr']:>6}  dd {r['maxdd']:>7}  "
              f"ladder_dd {want:>7.2f}  excess {excess:>+6.2f}  {flag}")

    ok = [r for r in ROWS if r["cagr"] >= BAR]
    best = max(ok, key=lambda r: r["maxdd"])
    print(f"\nlowest maxDD clearing {BAR:.0f}% CAGR: {best['name']} -> "
          f"{best['cagr']}% / {best['sharpe']} / {best['maxdd']}% / "
          f"surv {best['surv']}% / med ${best['med']:,}")

    print("\nwhat maxDD costs, read off the ladder")
    dd_abs = [abs(p[1]) for p in pts]
    cagrs = [p[0] for p in pts]
    for target in (5, 10, 15, 17, 20, 25, 30, 35, 39):
        c = float(np.interp(target, dd_abs, cagrs))
        note = "  (below the 1.00x rung - not reachable)" if target < dd_abs[0] else ""
        print(f"  maxDD -{target:>2}%  ->  cagr ~{c:>5.1f}%{note}")

    print("\nplan bar is 29.70% CAGR -> ladder needs ~1.47x -> maxDD ~-24.4%")


if __name__ == "__main__":
    main()
