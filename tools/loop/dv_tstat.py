"""Last untested stacking: the floor, the sector cap, and the tstat-only composite.

dv_sector.py showed the two confirmed wins stack: cap1 + dv1e8 = 0.845 Sharpe vs
0.635 baseline. Separately, dv1e8 with the tstat-only composite scored 0.889 --
the highest Sharpe seen anywhere in this project, at a low 23.3% vol.

Those two have never been combined. This runs the 2x2x3 grid: composite
(base vs tstat-only) x cluster cap (6, 2, 1) at the dv1e8 floor, across three
leverage points. cap=2 is included because cap=1 raised Sharpe but made the
drawdown worse per unit of vol (-39.57% at 29.0% vol vs -34.20% at 35.0%);
a looser cap may keep most of the Sharpe and fix the drawdown shape.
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
from honest_ladder import survival
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

LEVS = (1.25, 1.75, 2.25)
CAPS = (6, 2, 1)
COMPS = (("base", (1, 1, 1, 0, 0, 0)), ("tstat", (0, 0, 1, 0, 0, 0)))
FLOOR = 1e8
N_BOOT = 3000


def main():
    args, votes = EF.load_inputs()
    C, H, L, V = args[0], args[1], args[2], args[3]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, H, L, V, member)["components"]

    base_select = V8.select_names
    base_lev = V8.MAX_LEV
    base_dv = V8.MIN_DOLLAR_VOL
    out = {"start": str(C.index[0].date()), "end": str(C.index[-1].date()),
           "floor": FLOOR, "grid": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        for cname, w in COMPS:
            a = list(args)
            a[7] = make_comp(comps, w)
            for cap in CAPS:
                V8.select_names = capped_select(labels, cap)
                for lev in LEVS:
                    V8.MAX_LEV = lev
                    key = "%s_cap%d_lev%.2f" % (cname, cap, lev)
                    try:
                        eq, info = EH.engine(*a, top_n=EF.TOP_N,
                                             max_name=lev / EF.TOP_N,
                                             target_vol=0.99,
                                             regime_series=0.5 + 0.5 * votes)
                        m = V8.metrics(eq, key)
                        r = V8.sample_returns(eq)
                        surv = survival(r, n_boot=N_BOOT)[0]
                    except Exception as exc:  # noqa: BLE001
                        out["grid"][key] = {"error": "%s: %s"
                                            % (type(exc).__name__, exc)}
                        print("  %-20s ERROR %s" % (key, exc), flush=True)
                        continue
                    finally:
                        V8.MAX_LEV = base_lev
                    out["grid"][key] = dict(cagr=m["cagr"], vol=m["vol"],
                                            sharpe=m["sharpe"],
                                            max_dd=m["max_dd"], survival=surv,
                                            avg_gross=info["avg_gross"],
                                            turnover=info["turnover_per_rebal"])
                    print("  %-20s cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                          "surv=%5.1f%% dd/vol=%.2f"
                          % (key, m["cagr"] * 100, m["sharpe"],
                             m["max_dd"] * 100, m["vol"] * 100, surv * 100,
                             abs(m["max_dd"]) / m["vol"]), flush=True)
    finally:
        V8.select_names = base_select
        V8.MAX_LEV = base_lev
        V8.MIN_DOLLAR_VOL = base_dv

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_tstat.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
