"""Full validation for the triple fast regime signal (SMA 10, 30, 60 + slow8).

Ablation stage 2 (regime_fast_ablation2.json) at 2.00x:

    base8                34.76% / 1.033 / -34.50% / surv 57.8%
    pair_5_15            35.29% / 1.099 / -34.38% / surv 59.1%
    pair_8_20            35.26% / 1.093 / -33.21% / surv 58.1%
    pair_10_30           40.35% / 1.212 / -33.21% / surv 69.5%
    pair_12_25           38.14% / 1.158 / -33.35% / surv 64.5%
    triple_10_30_60      40.79% / 1.226 / -32.20% / surv 70.8%   <- best
    ladder_5_10_20_30_50 35.91% / 1.147 / -32.70% / surv 60.5%

Every fast variant beats base8, which is the robust part. But the shape is a hump
peaking at 10-30, and a hump is what a fitted parameter looks like. So the peak
gets the same three tests as everything else: leverage frontier, two-half split,
leave-one-year-out. If the peak is real it should hold up on both halves.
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
LEVS = (1.75, 2.00, 2.25, 2.50)
N_BOOT = 3000
WINDOWS = [10, 30, 60, 100, 125, 150, 175, 200, 225, 250, 300]


def stats(r):
    r = r.dropna()
    if len(r) < 30:
        return dict(cagr=0.0, vol=0.0, sharpe=0.0, max_dd=0.0, n=len(r))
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
    g = sma_votes(spy, WINDOWS).fillna(0.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"windows": WINDOWS, "n_boot": N_BOOT, "frontier": {}}
    curves = {}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for lev in LEVS:
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            r = V8.sample_returns(eq)
            curves[lev] = r
            m = stats(r)
            surv = survival(r, n_boot=N_BOOT)[0]
            out["frontier"]["%.2fx" % lev] = dict(
                cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                max_dd=m["max_dd"], survival=surv, avg_gross=info["avg_gross"])
            print("  %.2fx  cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% surv=%5.1f%% "
                  "gross=%.2f" % (lev, m["cagr"] * 100, m["sharpe"],
                                  m["max_dd"] * 100, m["vol"] * 100, surv * 100,
                                  info["avg_gross"]), flush=True)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    r = curves[2.00]
    mid = r.index[len(r) // 2]
    out["halves"] = {}
    for name, sl in (("h1", r.loc[:mid]), ("h2", r.loc[mid:])):
        m = stats(sl)
        out["halves"][name] = m
        print("  %s %s..%s  cagr=%6.2f%% sh=%.3f dd=%7.2f%%"
              % (name, sl.index[0].date(), sl.index[-1].date(),
                 m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100), flush=True)

    full = stats(r)["cagr"]
    out["loo"] = {}
    for yr in sorted(set(r.index.year)):
        m = stats(r[r.index.year != yr])
        out["loo"][str(yr)] = dict(cagr=m["cagr"], sharpe=m["sharpe"],
                                   max_dd=m["max_dd"],
                                   delta_cagr=m["cagr"] - full)
        print("  drop %d  cagr=%6.2f%% (%+5.2fpp) sh=%.3f dd=%7.2f%%"
              % (yr, m["cagr"] * 100, (m["cagr"] - full) * 100, m["sharpe"],
                 m["max_dd"] * 100), flush=True)

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "regime_triple_robust.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
