"""The h1->h2 decay is market beta, not signal decay (see decay_lab.py).

  EW universe Sharpe      0.852 -> 0.613   (the market got harder)
  triple excess over EW   0.189 -> 0.371   (selection IMPROVED)
  regime contribution    -0.091 -> +0.332   (timing IMPROVED)

So the strategy's own contributions both got better. The regime overlay is what
turns 0.881 Sharpe (always-on) into 1.216, so it is the highest-value thing to
improve. Two untested, causal transforms of the vote series:

  A. ASYMMETRIC - cut exposure immediately when votes fall, re-add slowly.
     Classic trend-following asymmetry; avoids whipsaw re-entry.
  B. SMOOTHED   - EMA of the votes, to damp single-window flips.

Both are pure functions of past votes, so no lookahead. 2.00x, n_boot=1000.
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
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

LEV = 2.00
STEPS = (1.0, 0.5, 0.25, 0.10)
SPANS = (5, 10, 21)
N_BOOT = 1000


def asym(v, step):
    """Cut immediately, add back at most `step` per observation."""
    x = v.to_numpy(dtype=float)
    out = np.empty(len(x))
    cur = x[0]
    for i in range(len(x)):
        cur = x[i] if x[i] < cur else min(x[i], cur + step)
        out[i] = cur
    return pd.Series(out, index=v.index)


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

    def run(regime):
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                             target_vol=0.99, regime_series=regime)
        return V8.sample_returns(eq), info

    def report(label, regime):
        r, info = run(regime)
        s = stats(r)
        mid = r.index[len(r) // 2]
        h1, h2 = stats(r.loc[:mid]), stats(r.loc[mid:])
        sv = survival(r, n_boot=N_BOOT, seed=11)[0]
        print("  %-14s %6.2f%% / %.3f / %7.2f%%  surv %5.1f%%  gross %.3f  "
              "h1 %.3f  h2 %.3f" % (
                  label, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                  sv * 100, info["avg_gross"], h1["sharpe"], h2["sharpe"]),
              flush=True)
        return s, sv

    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV

        print("A. ASYMMETRIC REGIME  (cut fast, re-add at most `step` per day)")
        print("   variant        CAGR    Sharpe    maxDD    surv   avg_gross  h1/h2 Sharpe")
        for st in STEPS:
            report("step %.2f" % st, asym(g, st) if st < 1.0 else g)

        print("")
        print("B. SMOOTHED REGIME  (EMA of the vote series)")
        print("   variant        CAGR    Sharpe    maxDD    surv   avg_gross  h1/h2 Sharpe")
        for sp in SPANS:
            report("ema %d" % sp, g.ewm(span=sp, adjust=False).mean())
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel


if __name__ == "__main__":
    main()
