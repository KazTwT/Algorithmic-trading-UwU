"""Tuition arithmetic for the tstat_cap2 config.

dv_tstat_robust.py showed tstat-only + cap2 + dv1e8 holds 0.984-0.990 Sharpe
across 1.75x-2.50x with a monotonic curve, passes leave-one-year-out (dropping
2024 RAISES CAGR 3.15pp), and beats the baseline in the first half of the sample
where the baseline was weakest. This converts that into the three numbers that
matter: capital needed today, payment affordable, years of growth needed.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival
from plan_math import plan_math, yearly
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEVS = (1.75, 2.00, 2.25)
N_BOOT = 3000


def main():
    args, votes = EF.load_inputs()
    C, H, L, V = args[0], args[1], args[2], args[3]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, H, L, V, member)["components"]

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W), "plans": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for lev in LEVS:
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99,
                                 regime_series=0.5 + 0.5 * votes)
            r = V8.sample_returns(eq)
            m = V8.metrics(eq, "lev%.2f" % lev)
            surv, med, p10 = survival(r, n_boot=N_BOOT)
            p = plan_math(m["cagr"], "tstat_cap2 lev %.2fx" % lev)
            p.update(sharpe=m["sharpe"], max_dd=m["max_dd"], vol=m["vol"],
                     survival=surv, median_final=med, p10_final=p10,
                     avg_gross=info["avg_gross"])
            out["plans"]["lev%.2f" % lev] = p
            print("  survival %.1f%%  median final $%s  p10 $%s"
                  % (surv * 100, f"{med:,.0f}", f"{p10:,.0f}"), flush=True)
            y = yearly(eq)
            print("  yearly: " + "  ".join("%d %+.1f%%" % (k, v * 100)
                                           for k, v in y.items()), flush=True)
        V8.MAX_LEV = base_lev
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_tstat_plan.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
