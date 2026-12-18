"""Can the regime multiplier buy back the drawdown?

tstat_cap2 at 2.00x gives 34.14% CAGR but -38.09% DD, and the goal wants DD
better than -35%. The drawdown is concentrated in the 2022 bear market, where
the second half of the sample only scored 0.690 Sharpe.

The regime series is currently 0.5 + 0.5*votes, i.e. gross never falls below
half even when every SMA says down. Lowering that floor is a portfolio-level
hedge that is already in scope and costs nothing to test. This sweeps the floor
from 0.0 (fully flat in a bad regime) to 0.6 (barely defensive) at 2.00x, then
re-runs the best two floors at 2.25x.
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
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
REG_FLOORS = (0.0, 0.2, 0.3, 0.5, 0.6)
LEV = 2.00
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
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W), "lev": LEV,
           "regime": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for rf in REG_FLOORS:
            V8.MAX_LEV = LEV
            g = rf + (1.0 - rf) * votes
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            r = V8.sample_returns(eq)
            m = V8.metrics(eq, "reg%.1f" % rf)
            surv = survival(r, n_boot=N_BOOT)[0]
            out["regime"]["floor%.1f" % rf] = dict(
                cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                max_dd=m["max_dd"], survival=surv, avg_gross=info["avg_gross"])
            print("  reg floor %.1f  cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                  "surv=%5.1f%% gross=%.2f"
                  % (rf, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     m["vol"] * 100, surv * 100, info["avg_gross"]), flush=True)
        V8.MAX_LEV = base_lev
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_tstat_regime.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
