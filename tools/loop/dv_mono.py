"""Is the liquidity floor a premium or a fit?

The 1e8 floor is the best lever found so far. Before it gets a dollar it has to
pass the monotonicity test: if the gain rises smoothly with the floor it is a
liquidity premium, if it jumps at exactly 1e8 it is a curve fit.
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lever_lab as LL
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "dv_mono.json")
FLOORS = (5e6, 2e7, 3e7, 5e7, 7.5e7, 1e8, 1.5e8, 2e8)
N_BOOT = 3000


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))

    rows = []
    for fl in FLOORS:
        r = LL.run(ctx, "dv%.0e" % fl, comp=base, min_dv=fl, n_boot=N_BOOT)
        rows.append(r)
        print("  floor=%.1e  cagr=%6.2f%%  sh=%.3f  dd=%7.2f%%  vol=%5.1f%%  "
              "surv=%5.1f%%  turn=%.3f"
              % (fl, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100,
                 r["vol"] * 100, r["survival"] * 100, r["turnover"]), flush=True)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print("\nwrote %s" % OUT, flush=True)


if __name__ == "__main__":
    main()
