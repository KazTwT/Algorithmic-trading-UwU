"""Is the dispersion edge real, or an artifact of costless de-grossing?

disp_engine.py ran the rule through EH.engine and got 38.98% / 1.043 / -33.40%,
against 57.39% / 1.368 / -31.00% from multiplying the realised return series.
This script isolates the cause:

  1. reproduce the return-series overlay on the *same* base series (sanity check)
  2. run the engine at floors 0.00 / 0.25 / 0.50 (partial de-gross is cheaper)

If (1) reproduces ~57% and the engine runs sit far below it, the headline was an
artifact of free de-grossing and the honest number is the engine one.

Writes results/disp_engine2.json.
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
from triple_plan import sma_votes, stats, run_plan, WINDOWS, W, FLOOR, CAP

LEV = 2.50
N_BOOT = 3000
Q = 0.90
MIN_OBS = 252
FLOORS = (0.0, 0.25, 0.50)


def disp_hit(ret, member):
    d20 = ret.rolling(20).sum()
    mask = member.reindex(index=d20.index, columns=d20.columns)
    mask = mask.fillna(False).astype(bool)
    disp = d20.where(mask).std(axis=1)
    z = (disp - disp.rolling(252).mean()) / disp.rolling(252).std()
    thr = z.expanding(min_periods=MIN_OBS).quantile(Q)
    return (z > thr).fillna(False)


def report(name, r, res):
    s = stats(r)
    h = len(r) // 2
    h1, h2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    frac, med, p10 = survival(r, n_boot=N_BOOT, seed=11)
    eq, low, paid = run_plan(r.values)
    res[name] = dict(cagr=s["cagr"], sharpe=s["sharpe"], max_dd=s["max_dd"],
                     h1_cagr=h1["cagr"], h1_sharpe=h1["sharpe"],
                     h2_cagr=h2["cagr"], h2_sharpe=h2["sharpe"],
                     h2_max_dd=h2["max_dd"], surv=frac, boot_med=med,
                     boot_p10=p10, plan_final=eq, plan_low=low,
                     plan_paid=bool(paid))
    print("%-22s %6.2f%% %6.3f %7.2f%% | h1 %5.2f%%/%5.3f h2 %5.2f%%/%5.3f "
          "dd %6.2f%% | surv %5.1f%% med %10.0f p10 %8.0f"
          % (name, 100 * s["cagr"], s["sharpe"], 100 * s["max_dd"],
             100 * h1["cagr"], h1["sharpe"], 100 * h2["cagr"], h2["sharpe"],
             100 * h2["max_dd"], 100 * frac, med, p10))


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)
    hit = disp_hit(args[11], member)

    def run(expo):
        bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
        try:
            V8.MIN_DOLLAR_VOL = FLOOR
            V8.select_names = capped_select(labels, CAP)
            V8.MAX_LEV = LEV
            a = list(args)
            a[7] = make_comp(comps, W)
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=g, expo=expo)
            return V8.sample_returns(eq)
        finally:
            V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs

    base = run(None)
    res = {"lev": LEV, "q": Q, "trig": float(hit.mean()), "n_boot": N_BOOT}
    report("engine baseline", base, res)

    # 1. return-series overlay on the same base series
    for fl in FLOORS:
        m = pd.Series(np.where(hit.values, fl, 1.0), index=C.index).shift(1)
        m = m.reindex(base.index).fillna(1.0)
        report("series overlay f=%.2f" % fl, base * m, res)

    # 2. engine runs
    for fl in FLOORS:
        mult = np.where(hit.values, fl, 1.0)
        report("engine f=%.2f" % fl, run(lambda j: mult[j]), res)

    print("trigger %.1f%% of days" % (100 * res["trig"]))
    with open("results/disp_engine2.json", "w") as f:
        json.dump(res, f, indent=2)
    print("wrote results/disp_engine2.json")


if __name__ == "__main__":
    main()
