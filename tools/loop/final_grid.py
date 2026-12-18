"""
Last untested knobs, at the honest config (regime ON, vol50).

Everything else has been swept: signals, construction, timing overlays,
frictions, beta caps, turnover. What is left is the machinery of the vol
target itself and the regime switch:

  vol_look      how many days of book returns feed the vol estimate
  rebal         rebalance every N days
  regime_gross  exposure multiplier when SPY < SMA
  sma_len       the regime moving average

Base = vol50, regime ON, vol_look 60, rebal 5, regime_gross 0.5, sma_len 200.
Output: results/final_grid.json
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import make_comp
import edge_hunt as EH

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "final_grid.json")

BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
VOL_T = 0.50
BASE = dict(vol_look=60, rebal=5, regime_gross=0.5, sma_len=200)


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    out = {"base": BASE, "target_vol": VOL_T, "grids": {}}

    def go(label, **kw):
        p = dict(BASE)
        p.update(kw)
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp, sma200, dvol, atrp, ret,
                             top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                             target_vol=VOL_T, **p)
        m = V8.metrics(eq, label)
        return dict(label=label, cagr=m["cagr"], sharpe=m["sharpe"], max_dd=m["max_dd"],
                    vol=m["vol"], avg_gross=info["avg_gross"], **p)

    def show(r, base=None):
        d = "" if base is None else "  d_sh %+.3f" % (r["sharpe"] - base["sharpe"])
        print("%-24s cagr %6.2f%%  sh %.3f  dd %6.1f%%  vol %5.1f%%  gross %5.1f%%%s" % (
            r["label"], r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100,
            r["vol"] * 100, r["avg_gross"] * 100, d))

    b = go("base")
    out["base_row"] = b
    show(b)

    grids = {
        "vol_look": [dict(vol_look=v) for v in (20, 40, 90, 120)],
        "rebal": [dict(rebal=v) for v in (1, 10, 21)],
        "regime_gross": [dict(regime_gross=v) for v in (0.0, 0.25, 0.75)],
        "sma_len": [dict(sma_len=v) for v in (150, 250)],
    }

    for name, rows in grids.items():
        print("\n-- %s --" % name)
        out["grids"][name] = []
        for kw in rows:
            lbl = name + "_" + "_".join("%s%s" % (k[0], v) for k, v in kw.items())
            r = go(lbl, **kw)
            out["grids"][name].append(r)
            show(r, b)

    # best of each dimension, then all four together
    picks = {}
    for name in grids:
        picks[name] = max(out["grids"][name], key=lambda r: r["sharpe"])
    combo_kw = {}
    for name, r in picks.items():
        combo_kw.update({k: r[k] for k in BASE})
    print("\n-- combo of best per dimension --")
    print("  " + "  ".join("%s=%s" % (k, v) for k, v in combo_kw.items()))
    rc = go("combo_best", **combo_kw)
    out["combo"] = rc
    show(rc, b)

    allr = [r for g in out["grids"].values() for r in g] + [rc]
    best = max(allr, key=lambda r: r["sharpe"])
    out["verdict"] = {
        "best_label": best["label"],
        "best_sharpe": best["sharpe"],
        "delta_vs_base": best["sharpe"] - b["sharpe"],
        "best_cagr": best["cagr"],
        "best_dd": best["max_dd"],
        "passes_0.05": bool(best["sharpe"] - b["sharpe"] >= 0.05),
    }
    print("\nVERDICT: best=%s  sh %.3f (%+.3f)  cagr %.2f%%  dd %.1f%%  passes=%s" % (
        best["label"], best["sharpe"], best["sharpe"] - b["sharpe"],
        best["cagr"] * 100, best["max_dd"] * 100, out["verdict"]["passes_0.05"]))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
