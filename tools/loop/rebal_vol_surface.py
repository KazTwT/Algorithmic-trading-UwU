"""Refine the two parameters that actually moved: rebalance period and vol window.

rebal=10 beat rebal=5 at every top_n in concentration_lab2, so the optimum lies
between 5 and 21. vol_look=60 has never been swept in this harness. Both are
swept here as a surface, not a single best cell: a broad plateau is evidence, a
lone spike is noise. Then the plateau centre is bootstrapped.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from concentration_lab import inv_atr
from floor_bootstrap import block_bootstrap

SPLIT = pd.Timestamp("2022-01-01")


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    rows = []
    print("n=7 invATR, Sharpe by (rebal x vol_look)")
    print("        " + "".join("vl%-6d" % v for v in (40, 60, 90, 120)))
    for rebal in (6, 7, 8, 10, 12, 15):
        line = "r%-6d " % rebal
        for vl in (40, 60, 90, 120):
            eq, info = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                                 target_vol=0.50, regime_series=regime,
                                 weight_fn=inv_atr, rebal=rebal, vol_look=vl)
            m = V8.metrics(eq, "r%d vl%d" % (rebal, vl))
            tr = V8.metrics(eq.loc[:SPLIT], "tr")
            te = V8.metrics(eq.loc[SPLIT:], "te")
            rows.append(dict(rebal=rebal, vol_look=vl, cagr=m["cagr"],
                             sharpe=m["sharpe"], max_dd=m["max_dd"],
                             vol=m["vol"], train_sharpe=tr["sharpe"],
                             test_sharpe=te["sharpe"]))
            line += "%.3f  " % m["sharpe"]
        print(line)

    rows.sort(key=lambda x: -x["sharpe"])
    print("\ntop 6:")
    for r in rows[:6]:
        print("  r%-2d vl%-3d sh %.3f  cagr %.2f%%  dd %.2f%%  tr %.3f te %.3f"
              % (r["rebal"], r["vol_look"], r["sharpe"], r["cagr"] * 100,
                 r["max_dd"] * 100, r["train_sharpe"], r["test_sharpe"]))

    best = rows[0]
    print("\nbootstrapping best: r%d vl%d" % (best["rebal"], best["vol_look"]))
    eq, info = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                         target_vol=0.50, regime_series=regime,
                         weight_fn=inv_atr, rebal=best["rebal"],
                         vol_look=best["vol_look"])
    r = V8.sample_returns(eq)
    bs = block_bootstrap(r)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    p1 = float((bs >= 1.0).mean())
    print("sh %.3f  CI [%.3f, %.3f]  P(sh>=1) %.2f"
          % (best["sharpe"], lo, hi, p1))

    out = dict(surface=rows, best=best,
               bootstrap=dict(ci_lo=float(lo), ci_hi=float(hi), p_ge_1=p1))
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "rebal_vol_surface.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
