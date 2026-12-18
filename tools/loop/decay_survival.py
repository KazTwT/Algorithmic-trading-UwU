"""Survival under a structurally lower-Sharpe market.

The bootstrap in honest_ladder.survival resamples the FULL history, so it embeds
the average market Sharpe. decay_lab showed the h1->h2 Sharpe decay is market
beta, not signal decay. So the full-history bootstrap is optimistic.

Re-run survival on the full history, each half separately, and a 50/50 mix.
If the plan still closes on second-half-only returns, the plan is robust to the
market staying as hard as it has been.
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
import honest_ladder as HL
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "results", "decay_survival.json")
LEV = 2.00
NBOOT = 3000


def build():
    args, _ = EF.load_inputs()
    C, V, member, dvol, atrp, ret = args[0], args[3], args[6], args[9], args[10], args[11]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    a = list(args)
    try:
        V8.MAX_LEV = LEV
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a[7] = make_comp(comps, W)
        eq, _ = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                          target_vol=0.99, regime_series=g)
        return V8.sample_returns(eq).dropna()
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel


def report(name, r, out):
    s = stats(r)
    frac, med, p10 = HL.survival(r, n_boot=NBOOT, seed=11)
    out[name] = {
        "n_days": int(len(r)),
        "cagr": round(float(s["cagr"]), 4),
        "sharpe": round(float(s["sharpe"]), 4),
        "max_dd": round(float(s["max_dd"]), 4),
        "survival": round(float(frac), 4),
        "median_final": round(float(med), 0),
        "p10_final": round(float(p10), 0),
    }
    print("  %-10s n=%4d  cagr=%7.2f%%  sharpe=%6.3f  dd=%7.2f%%  surv=%5.1f%%  "
          "med=$%9s  p10=$%9s" % (
              name, len(r), s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
              frac * 100, format(int(med), ","), format(int(p10), ",")), flush=True)


def main():
    r = build()
    mid = r.index[len(r) // 2]
    h1, h2 = r[r.index < mid], r[r.index >= mid]

    out = {"lev": LEV, "n_boot": NBOOT, "slices": {}}
    print("SURVIVAL BY REGIME SLICE  (lev %.2fx, %d boot)" % (LEV, NBOOT))
    report("full", r, out["slices"])
    report("h1", h1, out["slices"])
    report("h2", h2, out["slices"])

    # 50/50 mix: draw each day from either half at random, so the bootstrap sees
    # a distribution that is half old-regime, half new-regime.
    rng = np.random.default_rng(11)
    n = len(r)
    pick = rng.random(n) < 0.5
    synth = pd.Series(np.where(pick, rng.choice(h1.values, n),
                               rng.choice(h2.values, n)), index=r.index)
    report("mix50", synth, out["slices"])

    # h2 with its own vol, i.e. the harder regime as-is (already the case) --
    # plus a stress: h2 returns with the mean shaved to zero excess.
    stress = h2 - h2.mean()
    report("h2_zeroex", stress, out["slices"])

    with open(OUT, "w") as f:
        import json
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
