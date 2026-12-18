"""Does a beta hedge beat de-levering at matched drawdown?

The 2.50x book is a levered long-only equity basket: net beta ~2.7, so its maxDD
is roughly 2.5x the market's. Every overlay tested so far (vol targeting, regime
asymmetry, 22 drawdown brakes) reduces DD by reducing SIZE, which cuts alpha and
beta together. A hedge reduces beta only, keeping the momentum alpha intact.

At matched beta:
  de-lever to k : alpha_eff = k*alpha, beta_eff = k*beta
  hedge by h    : alpha_eff = alpha,   beta_eff = beta - h

So the hedge should dominate whenever alpha > 0 and the hedge is cheap. This is
the one axis the drawdown work has not touched.

Hedge cost: shorting SPY pays borrow (~0.3%/yr) and forfeits the dividend
(~1.3%/yr), so 1.6%/yr on the hedged notional. Charged daily.

Variants
  static  - short h units of SPY every day
  scaled  - short h * (gross/MAX_LEV) units, so the hedge tracks the book
  cond    - short h units only while the regime vote is bearish (g < 0.5)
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
HEDGE_COST = 0.016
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
    curves = {}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for lev in (1.50, 1.75, 2.00, 2.25, 2.50):
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            curves[lev] = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    r = curves[LEV]
    sr = spy.pct_change().reindex(r.index).fillna(0.0)
    gv = g.reindex(r.index).ffill().fillna(1.0).clip(0.0, 1.0)

    beta = float(np.polyfit(sr.to_numpy(), r.to_numpy(), 1)[0])
    print("BASE %.2fx  %6.2f%% / %.3f / %7.2f%%   beta_to_spy %.2f" % (
        LEV, stats(r)["cagr"] * 100, stats(r)["sharpe"],
        stats(r)["max_dd"] * 100, beta))
    print("")

    print("LEVERAGE LADDER (de-lever: alpha and beta both scale)")
    print("  lev     CAGR    Sharpe    maxDD    surv")
    for lev in (1.50, 1.75, 2.00, 2.25, 2.50):
        s = stats(curves[lev])
        sv = survival(curves[lev], n_boot=N_BOOT, seed=11)[0]
        print("  %.2fx  %6.2f%%   %.3f   %7.2f%%   %5.1f%%" % (
            lev, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100, sv * 100))
    print("")

    print("HEDGE (beta only: alpha stays)")
    print("  variant   h     CAGR    Sharpe    maxDD    surv   avg_hedge")
    rows = []
    for h in (0.25, 0.50, 0.75, 1.00, 1.25, 1.50):
        for kind in ("static", "scaled", "cond"):
            if kind == "static":
                w = pd.Series(h, index=r.index)
            elif kind == "scaled":
                w = gv * h
            else:
                w = pd.Series(np.where(gv < 0.5, h, 0.0), index=r.index)
            rh = r - w * sr - w * HEDGE_COST / 252.0
            s = stats(rh)
            sv = survival(rh, n_boot=N_BOOT, seed=11)[0]
            rows.append((kind, h, s, sv, float(w.mean())))
            print("  %-8s %.2f  %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f" % (
                kind, h, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                sv * 100, float(w.mean())), flush=True)

    print("")
    print("MATCHED-DD COMPARISON (best hedge vs the leverage that gives the same DD)")
    for kind, h, s, sv, ah in rows:
        if s["max_dd"] > -0.30:
            continue
        # find the leverage whose maxDD is closest to this hedge's maxDD
        best = min(curves, key=lambda L: abs(stats(curves[L])["max_dd"] - s["max_dd"]))
        sl = stats(curves[best])
        print("  %-8s h=%.2f  %6.2f%% / %7.2f%%   vs  %.2fx  %6.2f%% / %7.2f%%   edge %+5.2fpp" % (
            kind, h, s["cagr"] * 100, s["max_dd"] * 100,
            best, sl["cagr"] * 100, sl["max_dd"] * 100,
            (s["cagr"] - sl["cagr"]) * 100))


if __name__ == "__main__":
    main()
