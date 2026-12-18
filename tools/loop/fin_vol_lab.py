"""Two correctness/robustness gaps in the triple_10_30_60 headline.

A. FINANCING. The base path charges no interest on the borrowed notional
   (fin_spread=0.0, rf=None). At 2x gross the book borrows ~1x, so at 5% rates
   ~5pp/yr of CAGR is missing. Sweep fin_spread and see where the 35% bar and
   the 29.70% plan bar break.

B. VOL TARGETING. target_vol=0.99 with clip(.,0.2,MAX_LEV) means gross is pinned
   at MAX_LEV unless 60d book vol exceeds 0.495. A genuinely lower target would
   scale gross down in high vol and could cut maxDD, which is the binding
   constraint. Sweep target_vol.

Both at 2.00x, triple_10_30_60, same panel as triple_plan.py.
"""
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
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

LEV = 2.00
FIN = (0.0, 0.02, 0.04, 0.05, 0.06)
VOLT = (0.99, 0.45, 0.35, 0.30, 0.25)
N_BOOT = 1000


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    a = list(args)
    a[7] = make_comp(comps, W)

    def run(fin=0.0, volt=0.99):
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                             target_vol=volt, regime_series=g, fin_spread=fin)
        return V8.sample_returns(eq), info

    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV

        print("A. FINANCING SWEEP  (triple_10_30_60 @ %.2fx, target_vol=0.99)" % LEV)
        print("   fin_spread   CAGR    Sharpe    maxDD    surv   avg_gross")
        for fin in FIN:
            r, info = run(fin=fin)
            s = stats(r)
            sv = survival(r, n_boot=N_BOOT, seed=11)[0]
            print("   %6.2f%%   %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f" % (
                fin * 100, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                sv * 100, info["avg_gross"]), flush=True)

        print("")
        print("B. VOL TARGET SWEEP  (triple_10_30_60 @ %.2fx, fin_spread=0)" % LEV)
        print("   target_vol   CAGR    Sharpe    maxDD    surv   avg_gross  peak_lev")
        for vt in VOLT:
            r, info = run(volt=vt)
            s = stats(r)
            sv = survival(r, n_boot=N_BOOT, seed=11)[0]
            print("   %6.2f      %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f      %.3f" % (
                vt, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                sv * 100, info["avg_gross"], info["peak_lev"]), flush=True)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel


if __name__ == "__main__":
    main()
