"""Robustness for the tstat_cap2 find, plus a fine leverage sweep.

dv_tstat.py produced the best numbers in the project: tstat-only composite at the
dv1e8 floor with a 2-name-per-cluster cap scored 0.978 / 0.984 / 0.990 Sharpe at
1.25x / 1.75x / 2.25x, against 0.618 for the delivered baseline. cap=2 beat both
cap=6 and cap=1 at every leverage point, which is the kind of non-monotonicity
that has burned this project before (dv_mono.py).

So this script does three things:
  1. fine leverage sweep on tstat_cap2 to locate the -35% drawdown crossing
  2. two-half test (2017-2021 vs 2022-2025) -- must beat baseline in BOTH halves
  3. leave-one-year-out -- dropping the best year must not collapse the edge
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

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEVS = (1.75, 1.90, 2.00, 2.10, 2.25, 2.50)
N_BOOT = 3000


def stats(r):
    r = r.dropna()
    if len(r) < 20:
        return dict(cagr=0.0, vol=0.0, sharpe=0.0, max_dd=0.0, n=len(r))
    eq = (1 + r).cumprod()
    yrs = len(r) / 252.0
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sharpe = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return dict(cagr=float(cagr), vol=float(vol), sharpe=float(sharpe),
                max_dd=float(dd), n=int(len(r)))


def main():
    args, votes = EF.load_inputs()
    C, H, L, V = args[0], args[1], args[2], args[3]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, H, L, V, member)["components"]

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W), "sweep": {},
           "halves": {}, "loo": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        curves = {}
        for lev in LEVS:
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99,
                                 regime_series=0.5 + 0.5 * votes)
            r = V8.sample_returns(eq)
            curves[lev] = r
            m = stats(r)
            surv = survival(r, n_boot=N_BOOT)[0]
            out["sweep"]["lev%.2f" % lev] = dict(m, survival=surv,
                                                avg_gross=info["avg_gross"])
            print("  lev %.2f  cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                  "surv=%5.1f%%" % (lev, m["cagr"] * 100, m["sharpe"],
                                    m["max_dd"] * 100, m["vol"] * 100,
                                    surv * 100), flush=True)
        V8.MAX_LEV = base_lev

        # two-half and leave-one-year-out on the 2.00x curve
        r = curves[2.00]
        idx = r.index
        mid = idx[idx >= "2022-01-01"][0]
        for name, sl in (("h1_2017_2021", r.loc[:mid].iloc[:-1]),
                         ("h2_2022_2025", r.loc[mid:])):
            m = stats(sl)
            out["halves"][name] = m
            print("  %-14s cagr=%6.2f%% sh=%.3f dd=%7.2f%%"
                  % (name, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100),
                  flush=True)
        full = stats(r)
        for yr in sorted(set(idx.year)):
            sl = r[idx.year != yr]
            m = stats(sl)
            out["loo"]["drop%d" % yr] = dict(m, delta_cagr=m["cagr"] - full["cagr"],
                                            delta_sharpe=m["sharpe"] - full["sharpe"])
            print("  drop %d  cagr=%6.2f%% (d%+6.2f) sh=%.3f (d%+.3f)"
                  % (yr, m["cagr"] * 100, (m["cagr"] - full["cagr"]) * 100,
                     m["sharpe"], m["sharpe"] - full["sharpe"]), flush=True)
        out["full_2x"] = full
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_tstat_robust.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
