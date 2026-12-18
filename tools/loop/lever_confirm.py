"""Re-run the lever_combo finalists at n_boot=3000 so survival is not noise.

lever_combo (n_boot=1000) said the 1e8 dollar-volume floor is the only lever
that survives stacking. This confirms the top four at the full bootstrap count
and writes results/lever_confirm.json.
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lever_lab as LL
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "lever_confirm.json")
N_BOOT = 3000


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    comps = S["components"]
    base = make_comp(comps, (1, 1, 1, 0, 0, 0))
    all6 = make_comp(comps, (1, 1, 1, 1, 1, 1))

    rows = []

    def add(tag, **kw):
        r = LL.run(ctx, tag, n_boot=N_BOOT, **kw)
        rows.append(r)
        print(f"  {tag:20s} cagr={r['cagr']*100:6.2f}% sh={r['sharpe']:5.3f} "
              f"dd={r['max_dd']*100:7.2f}% vol={r['vol']*100:5.1f}% "
              f"surv={r['survival']*100:5.1f}% g={r['avg_gross']:.3f} "
              f"turn={r['turnover']:.3f}", flush=True)

    print("\nfinalists at n_boot=3000", flush=True)
    add("baseline", comp=base)
    add("dv1e8", comp=base, min_dv=1e8)
    add("all6", comp=all6)
    add("dv1e8_all6", comp=all6, min_dv=1e8)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print(f"\nwrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
