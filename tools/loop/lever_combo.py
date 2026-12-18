"""Stack the lever_lab winners and check they are not the same effect twice.

lever_lab found three things that beat the baseline on Sharpe *and* survival:
a 1e8 dollar-volume floor, rebalancing every session, and the all-six-signal
blend. This asks whether they add up, and whether the liquidity floor is just
a mega-cap tilt wearing a disguise.
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import lever_lab as LL
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "lever_combo.json")
N_BOOT = 1000


def universe_size(C, V, member, floor):
    """Eligible names per session at a given dollar-volume floor."""
    dv = (C * V).rolling(20).mean()
    ok = (dv > floor) & member
    n = ok.sum(axis=1)
    return n.loc[V8.START:]


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    comps = S["components"]
    base = make_comp(comps, (1, 1, 1, 0, 0, 0))
    all6 = make_comp(comps, (1, 1, 1, 1, 1, 1))
    tstat = make_comp(comps, (0, 0, 1, 0, 0, 0))

    print("\nuniverse size by dollar-volume floor (median / min over sample):")
    for fl in (5e6, 5e7, 1e8, 2e8):
        n = universe_size(C, V, member, fl)
        print(f"  {fl:.0e}  median={n.median():5.0f}  min={n.min():4.0f}  "
              f"p10={n.quantile(0.1):5.0f}", flush=True)

    rows = []

    def add(tag, **kw):
        try:
            r = LL.run(ctx, tag, n_boot=N_BOOT, **kw)
        except Exception as exc:  # noqa: BLE001
            r = dict(label=tag, error=f"{type(exc).__name__}: {exc}")
        rows.append(r)
        if "error" in r:
            print(f"  {tag:30s} ERROR {r['error'][:60]}", flush=True)
        else:
            print(f"  {tag:30s} cagr={r['cagr']*100:6.2f}% sh={r['sharpe']:5.3f} "
                  f"dd={r['max_dd']*100:7.2f}% vol={r['vol']*100:5.1f}% "
                  f"surv={r['survival']*100:5.1f}% g={r['avg_gross']:.3f}", flush=True)

    print("\nreference", flush=True)
    add("baseline", comp=base)
    add("dv1e8", comp=base, min_dv=1e8)
    add("rebal1", comp=base, rebal=1)
    add("all6", comp=all6)

    print("\npairs", flush=True)
    add("dv1e8_rebal1", comp=base, min_dv=1e8, rebal=1)
    add("dv1e8_all6", comp=all6, min_dv=1e8)
    add("rebal1_all6", comp=all6, rebal=1)

    print("\ntriples and beyond", flush=True)
    add("dv1e8_rebal1_all6", comp=all6, min_dv=1e8, rebal=1)
    add("dv1e8_rebal1_all6_v60", comp=all6, min_dv=1e8, rebal=1, target_vol=0.60)
    add("dv1e8_rebal1_all6_v70", comp=all6, min_dv=1e8, rebal=1, target_vol=0.70)
    add("dv1e8_rebal1_tstat", comp=tstat, min_dv=1e8, rebal=1)
    add("dv1e8_tstat", comp=tstat, min_dv=1e8)
    add("dv2e8_rebal1_all6", comp=all6, min_dv=2e8, rebal=1)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=1)
    print(f"\nwrote {OUT}", flush=True)

    ok = [r for r in rows if "error" not in r]
    b = [r for r in ok if r["label"] == "baseline"][0]
    print("\nranked by survival, delta vs baseline:")
    for r in sorted(ok, key=lambda x: -x["survival"]):
        print(f"  {r['label']:30s} surv={r['survival']*100:5.1f}% "
              f"({(r['survival']-b['survival'])*100:+5.1f}) "
              f"sh={r['sharpe']:5.3f} ({r['sharpe']-b['sharpe']:+.3f}) "
              f"cagr={r['cagr']*100:6.2f}% dd={r['max_dd']*100:7.2f}%")


if __name__ == "__main__":
    main()
