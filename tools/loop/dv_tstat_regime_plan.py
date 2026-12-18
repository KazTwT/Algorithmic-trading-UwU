"""Tuition arithmetic for the fully-defensive regime config.

Runs tstat_cap2 + dv1e8 + regime floor 0.0 at 2.00x and 2.10x, then hands the
daily return series to plan_math.plan_math() so the capital-needed /
payment-affordable / years-of-growth numbers are computed the same way as every
earlier config and stay comparable.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival
from plan_math import plan_math
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
REG_FLOOR = 0.0
LEVS = (2.00, 2.10)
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
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W),
           "reg_floor": REG_FLOOR, "plans": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        g = REG_FLOOR + (1.0 - REG_FLOOR) * votes
        for lev in LEVS:
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            r = V8.sample_returns(eq)
            m = V8.metrics(eq, "%.2fx" % lev)
            frac, med, p10 = survival(r, n_boot=N_BOOT)
            print("\n=== %.2fx  cagr=%.2f%% sh=%.3f dd=%.2f%% surv=%.1f%% "
                  "median_final=$%.0f p10=$%.0f"
                  % (lev, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     frac * 100, med, p10), flush=True)
            plan = plan_math(m["cagr"], "reg0_%.2fx" % lev)
            out["plans"]["%.2fx" % lev] = dict(
                cagr=m["cagr"], sharpe=m["sharpe"], max_dd=m["max_dd"],
                vol=m["vol"], survival=frac, median_final=med, p10_final=p10,
                plan=plan)
        V8.MAX_LEV = base_lev
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_tstat_regime_plan.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2, default=str)
    print("\nwrote", path, flush=True)


if __name__ == "__main__":
    main()
