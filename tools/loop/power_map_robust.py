"""Robustness for the convex vote->gross map.

regime_map_lab.py found that gross = MAX_LEV * vote**p cuts the 2.50x maxDD from
-39.15% to -34.24% (p=2) for 2.3pp of CAGR, and that p=1.5 holds 50.01% CAGR at
-35.99% DD. This checks the grid (leverage x p) and then runs halves + LOO +
survival + the tuition plan on the candidates, so the result is not a single
in-sample point.

The map is implementable: it is a static reshaping of the regime vote, no new
data, no path dependence, no lookahead. gross = min(vote**p * MAX_LEV, MAX_LEV).
"""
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
from triple_plan import (sma_votes, stats, run_plan, required_cagr, WINDOWS, W,
                         FLOOR, CAP)

LEVS = (2.00, 2.25, 2.50)
PS = (1.0, 1.5, 2.0, 2.5)
N_BOOT = 1000


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names

    def run(lev, p):
        try:
            V8.MIN_DOLLAR_VOL = FLOOR
            V8.select_names = capped_select(labels, CAP)
            a = list(args)
            a[7] = make_comp(comps, W)
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99, regime_series=g ** p)
            return V8.sample_returns(eq), info
        finally:
            V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    print("GRID  lev x p   (p=1.0 is the current linear map)")
    print("  lev    p     CAGR    Sharpe    maxDD   avg_gross")
    curves = {}
    for lev in LEVS:
        for p in PS:
            r, info = run(lev, p)
            curves[(lev, p)] = r
            s = stats(r)
            print("  %.2fx  %.1f  %6.2f%%   %.3f   %7.2f%%   %.3f" % (
                lev, p, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                info["avg_gross"]), flush=True)

    need = required_cagr()
    print("")
    print("ROBUSTNESS on the candidates   (plan bar = %.2f%% CAGR)" % (need * 100))
    for lev, p in ((2.50, 1.0), (2.50, 1.5), (2.50, 2.0), (2.25, 1.5), (2.25, 2.0)):
        r = curves[(lev, p)]
        s = stats(r)
        h = len(r) // 2
        s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
        loo = []
        for yr in sorted(set(r.index.year)):
            loo.append((yr, stats(r[r.index.year != yr])["cagr"] * 100))
        sv = survival(r, n_boot=N_BOOT, seed=11)[0]
        final, low, ok = run_plan(r.to_numpy(dtype=float))
        print("  %.2fx p=%.1f  full %6.2f%% / %.3f / %7.2f%% / surv %5.1f%%" % (
            lev, p, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100, sv * 100))
        print("            h1 %6.2f%% / %.3f / %7.2f%%   h2 %6.2f%% / %.3f / %7.2f%%" % (
            s1["cagr"] * 100, s1["sharpe"], s1["max_dd"] * 100,
            s2["cagr"] * 100, s2["sharpe"], s2["max_dd"] * 100))
        print("            LOO min %5.2f%%  max %5.2f%%  all_positive %s" % (
            min(c for _, c in loo), max(c for _, c in loo),
            all(c > 0 for _, c in loo)))
        print("            plan: final $%s  low $%s  pays_all %s" % (
            format(int(final), ","), format(int(low), ","), ok), flush=True)


if __name__ == "__main__":
    main()
