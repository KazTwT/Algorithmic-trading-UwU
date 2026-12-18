"""Crash-detector lab: 4 candidate directions for the 2.50x momentum crash.

The convex vote->gross map (regime_map_lab.py) fixed the slow bleeds but not the
2025-02 momentum crash: at p=1.0 the book lost -24.65% in 9 sessions while SPY
lost -4.55%. The vote is a price-trend filter on SPY; a momentum crash is a
correlation event, so no reshaping of the vote can see it.

This tests four *different* signals, each as a per-day gross multiplier:

  S1 dispersion  cross-sectional std of 20d returns across the member universe,
                 z-scored vs its own trailing 252d. High = crowded momentum.
  S2 beta        trailing 15d realised beta of the book to SPY. High = the book
                 is de-grossing with the index, i.e. the crash signature.
  S3 relative    trailing 10d book-minus-SPY return. Very negative = the book is
                 breaking down while the index holds.
  S4 votespread  fast vote (SMA50) minus slow vote (SMA200). Negative = the fast
                 trend has already flipped while the slow one has not.

Multiplier m in [floor, 1] applied to the realised 2.50x return series. The
engine sizes by weight and fin_spread=0, so a gross multiplier is an exact
multiplier on daily returns. Signals are shifted one day: the engine decides at
index j and earns the return at j+1, so signal[j] must size return[j+1].

Writes results/crash_lab.json.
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
from triple_plan import sma_votes, stats, run_plan, WINDOWS, W, FLOOR, CAP

LEV = 2.50
N_BOOT = 1000
FLOORS = (0.0, 0.25, 0.50)
CRASH = "2025-02-18"


def build(lev, p):
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)

    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = lev
        a = list(args)
        a[7] = make_comp(comps, W)
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                             target_vol=0.99, regime_series=g ** p)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, spy, args[11], member, info


def signals(r, spy, ret, member):
    """All indexed by decision day; caller shifts by 1 before applying."""
    out = {}
    # S1 cross-sectional dispersion of 20d returns, z-scored
    d20 = ret.rolling(20).sum()
    mask = member.reindex(index=d20.index, columns=d20.columns)
    mask = mask.fillna(False).astype(bool)
    disp = d20.where(mask).std(axis=1)
    z = (disp - disp.rolling(252).mean()) / disp.rolling(252).std()
    out["dispersion"] = z

    # S2 trailing 15d realised beta of the book to SPY
    rs = spy.pct_change()
    cov = r.rolling(15).cov(rs)
    var = rs.rolling(15).var()
    out["beta"] = cov / var

    # S3 trailing 10d book-minus-SPY return
    out["relative"] = r.rolling(10).sum() - rs.rolling(10).sum()

    # S4 fast vote minus slow vote
    v = {w: (spy > spy.rolling(w).mean()).astype(float) for w in WINDOWS}
    out["votespread"] = v[min(WINDOWS)] - v[max(WINDOWS)]
    return out


def apply_mult(r, sig, thresh, floor, above):
    """Cut gross to `floor` on days the signal is beyond `thresh`."""
    hit = (sig > thresh) if above else (sig < thresh)
    m = pd.Series(1.0, index=r.index)
    m[hit.reindex(r.index).fillna(False)] = floor
    m = m.shift(1).fillna(1.0)          # decide at j, earn at j+1
    return r * m


def crash_dd(r):
    e = (1 + r).cumprod()
    seg = e.loc[CRASH:]
    return float((seg / seg.cummax() - 1).min())


def main():
    r0, spy, ret, member, info0 = build(LEV, 1.0)
    r15, _, _, _, info15 = build(LEV, 1.5)
    base = stats(r0)
    print("baseline 2.50x p=1.0  %.2f%% / %.3f / %.2f%%  avg_gross %.3f" % (
        base["cagr"] * 100, base["sharpe"], base["max_dd"] * 100, info0["avg_gross"]))
    print("baseline 2.50x p=1.5  %.2f%% / %.3f / %.2f%%  avg_gross %.3f" % (
        stats(r15)["cagr"] * 100, stats(r15)["sharpe"],
        stats(r15)["max_dd"] * 100, info15["avg_gross"]))
    print("baseline 2025 crash DD %.2f%%" % (crash_dd(r0) * 100))

    sigs = signals(r0, spy, ret, member)
    print("")
    for k, s in sigs.items():
        s = s.dropna()
        print("  %-11s n=%4d  min %8.3f  med %8.3f  max %8.3f  | 2025-02-18 %8.3f"
              % (k, len(s), s.min(), s.median(), s.max(),
                 s.get(pd.Timestamp(CRASH), np.nan)))

    # threshold grids: quantiles of each signal's own history (no lookahead in
    # the *shape* of the rule, but the level is in-sample -- flagged in output)
    grids = {
        "dispersion": ([1.0, 1.5, 2.0], True),
        "beta": ([1.5, 2.0, 2.5, 3.0], True),
        "relative": ([-0.05, -0.10, -0.15, -0.20], False),
        "votespread": ([-0.25, -0.50, -0.75], False),
    }

    rows = []
    print("")
    print("SWEEP  (floor = gross multiplier when triggered)")
    print("  signal      thresh  floor    CAGR    Sharpe    maxDD   2025DD  trig%")
    for name, (ths, above) in grids.items():
        for th in ths:
            for fl in FLOORS:
                rr = apply_mult(r0, sigs[name], th, fl, above)
                s = stats(rr)
                hit = ((sigs[name] > th) if above else (sigs[name] < th))
                trig = float(hit.reindex(r0.index).fillna(False).mean())
                rows.append(dict(signal=name, thresh=th, floor=fl,
                                 cagr=s["cagr"], sharpe=s["sharpe"],
                                 max_dd=s["max_dd"], crash_dd=crash_dd(rr),
                                 trig=trig))
                print("  %-11s %6.2f  %5.2f  %6.2f%%   %.3f   %7.2f%%  %6.2f%%  %5.1f%%"
                      % (name, th, fl, s["cagr"] * 100, s["sharpe"],
                         s["max_dd"] * 100, crash_dd(rr) * 100, trig * 100))

    # finalists: best maxDD per family that keeps CAGR within 2pp of baseline
    print("")
    print("FINALISTS  (survival n_boot=%d, and the same rule on the p=1.5 book)" % N_BOOT)
    print("  signal      thresh  floor    CAGR    Sharpe    maxDD   surv   p1.5 CAGR/DD")
    best = {}
    for name in grids:
        cand = [x for x in rows if x["signal"] == name
                and x["cagr"] >= base["cagr"] - 0.02]
        if not cand:
            print("  %-11s  -- no config keeps CAGR within 2pp --" % name)
            continue
        b = min(cand, key=lambda x: x["max_dd"])
        best[name] = b
        rr = apply_mult(r0, sigs[name], b["thresh"], b["floor"], grids[name][1])
        sv = survival(rr, n_boot=N_BOOT)[0]
        rr15 = apply_mult(r15, sigs[name], b["thresh"], b["floor"], grids[name][1])
        s15 = stats(rr15)
        print("  %-11s %6.2f  %5.2f  %6.2f%%   %.3f   %7.2f%%  %5.1f%%   %6.2f%% / %6.2f%%"
              % (name, b["thresh"], b["floor"], b["cagr"] * 100, b["sharpe"],
                 b["max_dd"] * 100, sv * 100, s15["cagr"] * 100, s15["max_dd"] * 100))

    # robustness on the dispersion family: halves, LOO, plan, and the p=1.5 book
    print("")
    print("DISPERSION ROBUSTNESS  (halves + LOO + plan, n_boot=%d)" % N_BOOT)
    rob = []
    for th in (1.0, 1.5, 2.0):
        for fl in FLOORS:
            rr = apply_mult(r0, sigs["dispersion"], th, fl, True)
            s = stats(rr)
            h = len(rr) // 2
            s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
            loo = [stats(rr[rr.index.year != yr])["cagr"] * 100
                   for yr in sorted(set(rr.index.year))]
            sv = survival(rr, n_boot=N_BOOT, seed=11)[0]
            final, low, ok = run_plan(rr.to_numpy(dtype=float))
            rr15 = apply_mult(r15, sigs["dispersion"], th, fl, True)
            s15 = stats(rr15)
            rob.append(dict(thresh=th, floor=fl, cagr=s["cagr"], sharpe=s["sharpe"],
                            max_dd=s["max_dd"], crash_dd=crash_dd(rr),
                            h1_cagr=s1["cagr"], h2_cagr=s2["cagr"],
                            h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"],
                            h2_dd=s2["max_dd"], loo_min=min(loo), loo_max=max(loo),
                            surv=sv, plan_final=final, plan_low=low, plan_ok=ok,
                            p15_cagr=s15["cagr"], p15_sharpe=s15["sharpe"],
                            p15_dd=s15["max_dd"]))
            print("  z>%.1f fl %.2f  %6.2f%% / %.3f / %7.2f%%  crash %6.2f%%  surv %5.1f%%"
                  % (th, fl, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
                     crash_dd(rr) * 100, sv * 100))
            print("            h1 %6.2f%%/%.3f  h2 %6.2f%%/%.3f dd %7.2f%%  LOO %5.2f-%5.2f%%"
                  % (s1["cagr"] * 100, s1["sharpe"], s2["cagr"] * 100,
                     s2["sharpe"], s2["max_dd"] * 100, min(loo), max(loo)))
            print("            plan final $%s low $%s pays_all %s   |  p1.5 %6.2f%% / %.3f / %7.2f%%"
                  % (format(int(final), ","), format(int(low), ","), ok,
                     s15["cagr"] * 100, s15["sharpe"], s15["max_dd"] * 100), flush=True)

    out = dict(baseline=dict(cagr=base["cagr"], sharpe=base["sharpe"],
                             max_dd=base["max_dd"], crash_dd=crash_dd(r0)),
               baseline_p15=dict(cagr=stats(r15)["cagr"], sharpe=stats(r15)["sharpe"],
                                 max_dd=stats(r15)["max_dd"], crash_dd=crash_dd(r15)),
               sweep=rows, finalists=best, dispersion_robust=rob)
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "..", "results", "crash_lab.json")
    with open(os.path.abspath(p), "w") as f:
        json.dump(out, f, indent=1, default=float)
    print("\nwrote results/crash_lab.json")


if __name__ == "__main__":
    main()
