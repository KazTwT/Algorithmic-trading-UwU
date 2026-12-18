"""
Is sma_len=150 real, or is 200 just an unlucky dip?

final_grid found sma_len 150 -> Sharpe 1.112 and 250 -> 1.092, both beating the
200 default. Two neighbours beating the centre is the classic signature of noise
on a flat surface, so sweep the whole curve finely and check it at a second vol
target. If the surface is smooth with a broad plateau the effect is real; if it
is jagged, 200 was fine and the +0.066 was luck.

Output: results/sma_sweep.json
"""
import os
import sys
import json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import make_comp
import edge_hunt as EH

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "sma_sweep.json")
BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
SMAS = [100, 125, 150, 175, 200, 225, 250, 300]


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    out = {"sweeps": {}}
    for tv in (0.50, 0.32):
        key = "vol%d" % round(tv * 100)
        print("\n== target_vol %.2f ==" % tv)
        print("%-8s %7s %6s %7s %6s %7s" % ("sma", "cagr", "sharpe", "maxdd", "vol", "gross"))
        rows = []
        for s in SMAS:
            eq, info = EH.engine(C, H, L, V, spy, None, member, comp, sma200, dvol, atrp, ret,
                                 top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                                 target_vol=tv, sma_len=s)
            m = V8.metrics(eq, "sma%d" % s)
            r = dict(sma=s, cagr=round(m["cagr"], 4), sharpe=round(m["sharpe"], 4),
                     max_dd=round(m["max_dd"], 4), vol=round(m["vol"], 4),
                     avg_gross=round(info["avg_gross"], 4))
            rows.append(r)
            print("%-8d %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%%" % (
                s, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                m["vol"] * 100, info["avg_gross"] * 100))
        out["sweeps"][key] = rows
        sh = [r["sharpe"] for r in rows]
        out["sweeps"][key + "_stats"] = {
            "min": min(sh), "max": max(sh), "mean": round(float(np.mean(sh)), 4),
            "std": round(float(np.std(sh)), 4),
            "argmax_sma": rows[int(np.argmax(sh))]["sma"],
            "sharpe_at_200": rows[SMAS.index(200)]["sharpe"],
        }
        print("  range %.3f-%.3f  mean %.3f  std %.3f  best sma=%d" % (
            min(sh), max(sh), np.mean(sh), np.std(sh), rows[int(np.argmax(sh))]["sma"]))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
