"""Frontier and robustness for the fast regime signal.

regime_signal.py found that adding SMA 20 and 50 to the SPY vote set improves
every metric at once at 2.00x: 37.46% CAGR / 1.133 Sharpe / -34.10% DD /
32.8% vol / 63.4% survival, versus 34.76% / 1.033 / -34.50% / 34.8% / 57.2%
for the live 8-SMA signal. Multi-asset ETF breadth lost badly, so the win is
specifically about reacting faster to SPY trend turns, not about breadth.

A lever that improves five metrics simultaneously is exactly the kind of thing
that has died in this project before, so it gets the same three tests: a
leverage frontier, a two-half split, and leave-one-year-out. fast4 is carried
along because it had the best drawdown (-31.30%) and Sharpe (1.115) of the
slower-CAGR variants.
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
REG_FLOOR = 0.0
LEVS = (1.75, 2.00, 2.25, 2.50)
N_BOOT = 3000
SIGNALS = {
    "fast10": [20, 50, 100, 125, 150, 175, 200, 225, 250, 300],
    "fast4": [20, 50, 100, 200],
}


def stats(r):
    """Metrics straight off a daily return series."""
    r = r.dropna()
    if len(r) < 30:
        return dict(cagr=0.0, vol=0.0, sharpe=0.0, max_dd=0.0, n=len(r))
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    cagr = eq.iloc[-1] ** (1.0 / yrs) - 1.0
    vol = r.std() * np.sqrt(252.0)
    sharpe = (r.mean() / r.std() * np.sqrt(252.0)) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1.0).min()
    return dict(cagr=float(cagr), vol=float(vol), sharpe=float(sharpe),
                max_dd=float(dd), n=int(len(r)))


def sma_votes(spy, windows):
    vs = []
    for n in windows:
        ma = spy.rolling(n).mean()
        vs.append((spy > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def main():
    args, _ = EF.load_inputs()
    C, H, L, V = args[0], args[1], args[2], args[3]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, H, L, V, member)["components"]

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W),
           "reg_floor": REG_FLOOR, "n_boot": N_BOOT, "signals": {}}
    curves = {}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for sname, windows in SIGNALS.items():
            g = sma_votes(spy, windows).fillna(0.0)
            out["signals"][sname] = {"windows": windows, "frontier": {}}
            for lev in LEVS:
                V8.MAX_LEV = lev
                eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                     target_vol=0.99, regime_series=g)
                r = V8.sample_returns(eq)
                curves[(sname, lev)] = r
                m = stats(r)
                surv = survival(r, n_boot=N_BOOT)[0]
                out["signals"][sname]["frontier"]["%.2fx" % lev] = dict(
                    cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                    max_dd=m["max_dd"], survival=surv,
                    avg_gross=info["avg_gross"])
                print("  %-7s %.2fx  cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                      "surv=%5.1f%% gross=%.2f"
                      % (sname, lev, m["cagr"] * 100, m["sharpe"],
                         m["max_dd"] * 100, m["vol"] * 100, surv * 100,
                         info["avg_gross"]), flush=True)
            V8.MAX_LEV = base_lev
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    # Two-half split and leave-one-year-out on fast10 at 2.00x.
    r = curves[("fast10", 2.00)]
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
        keep = r[r.index.year != yr]
        m = stats(keep)
        out["loo"][str(yr)] = dict(cagr=m["cagr"], sharpe=m["sharpe"],
                                   max_dd=m["max_dd"],
                                   delta_cagr=m["cagr"] - full)
        print("  drop %d  cagr=%6.2f%% (%+5.2fpp) sh=%.3f dd=%7.2f%%"
              % (yr, m["cagr"] * 100, (m["cagr"] - full) * 100, m["sharpe"],
                 m["max_dd"] * 100), flush=True)

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "regime_fast_robust.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
