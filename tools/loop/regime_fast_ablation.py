"""Is it the 20/50 windows specifically, or does any fast pair work?

regime_fast_robust.py showed fast10 (SMA 20 and 50 added to the eight-SMA vote
set) improves all five metrics at 2.00x and closes the tuition plan. But 20 and
50 were chosen by looking at the same 2017-2025 window they are scored on, so
the obvious objection is that the specific windows are fitted noise.

This swaps the fast pair for four alternatives and also tests each window alone.
If every fast pair lands in the same neighbourhood, the effect is "react faster
to SPY trend turns" and the exact windows do not matter. If only 20/50 works,
the result is a fit and should not be trusted.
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
LEV = 2.00
N_BOOT = 1000
SLOW8 = [100, 125, 150, 175, 200, 225, 250, 300]
# Stage 2: stage 1 found every fast pair beats base8 and that 20/50 is the
# WEAKEST of them, with 10/30 best at 40.35% / 1.212 / -33.21% / 69.5%. So the
# effect is "react faster", not a fit to two windows. Push further: how fast is
# too fast, and does a third fast window or a full fast ladder add anything?
VARIANTS = {
    "base8": SLOW8,
    "fast10_20_50": [20, 50] + SLOW8,
    "pair_5_15": [5, 15] + SLOW8,
    "pair_8_20": [8, 20] + SLOW8,
    "pair_10_30": [10, 30] + SLOW8,
    "pair_12_25": [12, 25] + SLOW8,
    "triple_10_30_60": [10, 30, 60] + SLOW8,
    "ladder_5_10_20_30_50": [5, 10, 20, 30, 50] + SLOW8,
}


def stats(r):
    r = r.dropna()
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    return dict(cagr=float(eq.iloc[-1] ** (1.0 / yrs) - 1.0),
                vol=float(r.std() * np.sqrt(252.0)),
                sharpe=float(r.mean() / r.std() * np.sqrt(252.0)),
                max_dd=float((eq / eq.cummax() - 1.0).min()), n=int(len(r)))


def sma_votes(spy, windows):
    vs = []
    for n in windows:
        ma = spy.rolling(n).mean()
        vs.append((spy > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"lev": LEV, "n_boot": N_BOOT, "variants": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV
        a = list(args)
        a[7] = make_comp(comps, W)
        for name, windows in VARIANTS.items():
            g = sma_votes(spy, windows).fillna(0.0)
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            r = V8.sample_returns(eq)
            m = stats(r)
            surv = survival(r, n_boot=N_BOOT)[0]
            out["variants"][name] = dict(windows=windows, cagr=m["cagr"],
                                         vol=m["vol"], sharpe=m["sharpe"],
                                         max_dd=m["max_dd"], survival=surv,
                                         avg_gross=info["avg_gross"])
            print("  %-14s cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% surv=%5.1f%%"
                  % (name, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     m["vol"] * 100, surv * 100), flush=True)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "regime_fast_ablation2.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
