"""Does the fast regime signal survive realistic transaction costs?

triple_10_30_60 flips the SPY trend vote more often than the eight-SMA base, so
it trades more. The whole result was measured at 2.5bp/side, which is optimistic
for a 2x-levered 20-name book. This sweeps COST_BPS for base8 and triple side by
side and reports the cost at which the fast signal stops beating the base.

EH.engine reads V8.COST_BPS at call time, so it can be monkeypatched per run.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEV = 2.00
SLOW8 = [100, 125, 150, 175, 200, 225, 250, 300]
VARIANTS = {
    "base8": SLOW8,
    "triple_10_30_60": [10, 30, 60] + SLOW8,
}
COSTS = [2.5, 5.0, 10.0, 20.0, 30.0, 50.0]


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
    global LEV, VARIANTS
    argv = sys.argv[1:]
    if "--lev" in argv:
        LEV = float(argv[argv.index("--lev") + 1])
    if "--only" in argv:
        keep = argv[argv.index("--only") + 1]
        VARIANTS = {k: v for k, v in VARIANTS.items() if k == keep}
    args, _ = EF.load_inputs()
    C = args[0]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]

    base_lev, base_dv, base_sel, base_cost = (
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names, V8.COST_BPS)
    out = {"lev": LEV, "costs": COSTS, "variants": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV
        a = list(args)
        a[7] = make_comp(comps, W)
        for name, windows in VARIANTS.items():
            g = sma_votes(spy, windows).fillna(0.0)
            rows = {}
            for c in COSTS:
                V8.COST_BPS = c
                eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                     target_vol=0.99, regime_series=g)
                m = stats(V8.sample_returns(eq))
                rows[c] = dict(cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                               max_dd=m["max_dd"],
                               turnover_per_rebal=info["turnover_per_rebal"],
                               rebalances=info["rebalances"],
                               avg_gross=info["avg_gross"])
                print("  %-16s %5.1fbp  cagr=%6.2f%%  sh=%.3f  dd=%7.2f%%  "
                      "turn/rebal=%.3f" % (name, c, m["cagr"] * 100, m["sharpe"],
                                           m["max_dd"] * 100,
                                           info["turnover_per_rebal"]), flush=True)
            out["variants"][name] = rows
    finally:
        (V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names,
         V8.COST_BPS) = base_lev, base_dv, base_sel, base_cost

    if "base8" in out["variants"] and "triple_10_30_60" in out["variants"]:
        print("")
        for c in COSTS:
            b = out["variants"]["base8"][c]
            t = out["variants"]["triple_10_30_60"][c]
            print("  %5.1fbp  triple-base cagr %+6.2fpp  sharpe %+0.3f" % (
                c, (t["cagr"] - b["cagr"]) * 100, t["sharpe"] - b["sharpe"]))

    tag = "" if LEV == 2.00 else "_%.2fx" % LEV
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "cost_sweep%s.json" % tag)
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
