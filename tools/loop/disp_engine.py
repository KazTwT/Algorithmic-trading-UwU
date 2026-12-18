"""End-to-end verification of the dispersion overlay inside EH.engine.

The dispersion headline (57.39% CAGR / 1.368 Sharpe / -31.00% maxDD) was produced
by multiplying the *realised* 2.50x return series by a per-day gross multiplier.
That is exact only because the engine sizes by weight and fin_spread=0 -- it
silently assumes de-grossing is free.

This script re-runs the same rule through the engine via the expo(j) hook, so
every de-gross pays real turnover cost and the headline becomes a strategy
rather than an overlay on a return series.

Writes results/disp_engine.json.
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
from triple_plan import sma_votes, stats, run_plan, WINDOWS, W, FLOOR, CAP

LEV = 2.50
N_BOOT = 3000
Q = 0.90
MIN_OBS = 252


def disp_mult(ret, member):
    """Expanding-quantile dispersion multiplier, indexed by decision day."""
    d20 = ret.rolling(20).sum()
    mask = member.reindex(index=d20.index, columns=d20.columns)
    mask = mask.fillna(False).astype(bool)
    disp = d20.where(mask).std(axis=1)
    z = (disp - disp.rolling(252).mean()) / disp.rolling(252).std()
    thr = z.expanding(min_periods=MIN_OBS).quantile(Q)
    hit = (z > thr).fillna(False)
    return np.where(hit.values, 0.0, 1.0), hit


def loo_cagr(r):
    """Leave-one-calendar-year-out CAGR range."""
    out = []
    yrs = r.index.year
    for y in sorted(set(yrs)):
        sub = r[yrs != y]
        out.append(stats(sub)["cagr"])
    return min(out), max(out)


def halves(r):
    h = len(r) // 2
    return stats(r.iloc[:h]), stats(r.iloc[h:])


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)
    mult, hit = disp_mult(args[11], member)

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
            return V8.sample_returns(eq), info
        finally:
            V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs

    base, _ = run(None)
    disp, _ = run(lambda j: mult[j])

    res = {"lev": LEV, "q": Q, "trig": float(hit.mean()), "n_boot": N_BOOT}
    for name, r in (("baseline", base), ("dispersion", disp)):
        s = stats(r)
        h1, h2 = halves(r)
        lo, hi = loo_cagr(r)
        frac, med, p10 = survival(r, n_boot=N_BOOT, seed=11)
        eq, low, paid = run_plan(r.values)
        res[name] = dict(
            cagr=s["cagr"], sharpe=s["sharpe"], max_dd=s["max_dd"],
            h1_cagr=h1["cagr"], h1_sharpe=h1["sharpe"],
            h2_cagr=h2["cagr"], h2_sharpe=h2["sharpe"], h2_max_dd=h2["max_dd"],
            loo_lo=lo, loo_hi=hi,
            surv=frac, boot_med=med, boot_p10=p10,
            plan_final=eq, plan_low=low, plan_paid=bool(paid),
        )
        print("%-11s %6.2f%% %6.3f %7.2f%% | h1 %5.2f%%/%5.3f h2 %5.2f%%/%5.3f "
              "dd %6.2f%% | loo %5.2f-%5.2f | surv %5.1f%% med %10.0f p10 %8.0f"
              % (name, 100 * s["cagr"], s["sharpe"], 100 * s["max_dd"],
                 100 * h1["cagr"], h1["sharpe"], 100 * h2["cagr"], h2["sharpe"],
                 100 * h2["max_dd"], 100 * lo, 100 * hi, 100 * frac, med, p10))

    print("trigger %.1f%% of days" % (100 * res["trig"]))
    with open("results/disp_engine.json", "w") as f:
        json.dump(res, f, indent=2)
    print("wrote results/disp_engine.json")


if __name__ == "__main__":
    main()
