"""Why does the 2.50x book still eat -39% when the regime vote is already inside it?

hedge_lab.py showed the book's full-sample beta to SPY is only 0.97, so it is NOT
a levered beta-1 basket - the regime overlay already neutralises beta. Yet the
maxDD is -39%. That means the drawdown is a FAST beta event the vote catches too
late, not a slow one it misses.

Two things follow, and neither has been tested:
  1. anatomy - what was the vote doing while the account fell 39%?
  2. mapping - gross = vote * MAX_LEV is LINEAR. A convex map (gross = vote**p)
     cuts exposure much harder in the 0.6-0.9 vote band where the damage happens,
     while leaving the fully-bullish book untouched. EMA-smoothing the vote is
     dead (Addendum 6) but reshaping the vote->gross map is a different axis.

Passing a transformed vote series into EH.engine is exact: with target_vol=0.99
the vol clip saturates at MAX_LEV, so effective gross = min(vote * MAX_LEV, MAX_LEV).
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

LEV = 2.50
N_BOOT = 1000


def episodes(r, top=3):
    eq = (1.0 + r).cumprod()
    peak = eq.cummax()
    dd = eq / peak - 1.0
    out, s = [], eq.index[0]
    i = 0
    idx = list(eq.index)
    while i < len(idx):
        if dd.iloc[i] < -0.05:
            j = i
            while j + 1 < len(idx) and dd.iloc[j + 1] < 0:
                j += 1
            seg = dd.iloc[i:j + 1]
            out.append((idx[i - 1] if i else idx[0], seg.idxmin(), idx[j],
                        float(seg.min())))
            i = j + 1
        else:
            i += 1
    out.sort(key=lambda t: t[3])
    return out[:top]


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

    def run(gs):
        try:
            V8.MIN_DOLLAR_VOL = FLOOR
            V8.select_names = capped_select(labels, CAP)
            a = list(args)
            a[7] = make_comp(comps, W)
            V8.MAX_LEV = LEV
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=gs)
            return V8.sample_returns(eq), info
        finally:
            V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    r, info = run(g)
    s = stats(r)
    print("BASE %.2fx  %6.2f%% / %.3f / %7.2f%%  avg_gross %.3f" % (
        LEV, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100, info["avg_gross"]))
    print("")

    print("ANATOMY OF THE WORST DRAWDOWNS  (vote = fraction of 11 SMAs price is above)")
    for pk, tr, rc, v in episodes(r):
        print("  %s -> %s -> %s   %6.2f%%" % (pk.date(), tr.date(), rc.date(), v * 100))
        win = r.loc[pk:tr]
        gv = g.reindex(win.index).ffill()
        sp = spy.reindex(win.index)
        spdd = sp / spy.loc[:tr].cummax().reindex(win.index) - 1.0
        step = max(1, len(win) // 8)
        for d in win.index[::step]:
            sd = float(((1 + r.loc[pk:d]).cumprod().iloc[-1] - 1) * 100)
            print("    %s  vote %.2f  gross %.2f  strat_dd %6.2f%%  spy_dd %6.2f%%" % (
                d.date(), gv.loc[d], min(gv.loc[d] * LEV, LEV), sd,
                float(spdd.loc[d] * 100)))
        print("")

    print("VOTE -> GROSS MAPPING   gross = MAX_LEV * vote**p")
    print("  p     CAGR    Sharpe    maxDD    surv   avg_gross")
    rows = []
    for p in (0.5, 1.0, 1.5, 2.0, 3.0, 4.0):
        gs = g.clip(0.0, 1.0) ** p
        rp, ip = run(gs)
        sp = stats(rp)
        sv = survival(rp, n_boot=N_BOOT, seed=11)[0]
        rows.append((p, sp, sv, ip["avg_gross"]))
        print("  %.1f  %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f" % (
            p, sp["cagr"] * 100, sp["sharpe"], sp["max_dd"] * 100, sv * 100,
            ip["avg_gross"]), flush=True)

    print("")
    print("THRESHOLD MAPPING   gross = MAX_LEV * clip((vote-lo)/(hi-lo), 0, 1)")
    print("  lo    hi     CAGR    Sharpe    maxDD    surv   avg_gross")
    for lo, hi in ((0.0, 1.0), (0.3, 1.0), (0.5, 1.0), (0.6, 1.0), (0.7, 1.0),
                   (0.8, 1.0), (0.5, 0.9), (0.6, 0.9)):
        gs = ((g.clip(0.0, 1.0) - lo) / (hi - lo)).clip(0.0, 1.0)
        rp, ip = run(gs)
        sp = stats(rp)
        sv = survival(rp, n_boot=N_BOOT, seed=11)[0]
        print("  %.1f  %.1f  %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f" % (
            lo, hi, sp["cagr"] * 100, sp["sharpe"], sp["max_dd"] * 100, sv * 100,
            ip["avg_gross"]), flush=True)


if __name__ == "__main__":
    main()
