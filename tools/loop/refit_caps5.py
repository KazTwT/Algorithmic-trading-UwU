"""refit_caps5.py -- re-fit the three style caps on the CLEAN path at cap3.

The caps 0.95 / 1.25 / 0.75 were fitted at cap6 on the warmup-contaminated
beta path. cap6 is now known to be a no-op (bit-identical to uncapped), so
that fit was effectively an uncapped fit on a broken path. This script
re-fits them at cap3 on the clean path.

Purpose is ROBUSTNESS, not squeezing CAGR: if the clean-path optimum sits
near 0.95/1.25/0.75 the caps are not a fitted artifact. If it sits far away,
the headline is a fitted point and must be labelled as such.

Coordinate descent (B -> F -> T) then a 3x3x3 local grid to catch
interactions. Survival / halves / LOO only for the finalists.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from lookahead_lab import build2, sel_hist, LOOK
from lev50_dd import annual, resid, beta_to
from triple_plan import stats
import honest_ladder as HL

FIN = 0.025
LEV = 5.00
CAP = 3
HEAD = (0.95, 1.25, 0.75)          # current published caps
DD_BAR = -37.74                    # current published maxDD (percent)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "refit_caps5.json")

B_GRID = [0.85, 0.90, 0.95, 1.00, 1.05]
F_GRID = [1.15, 1.20, 1.25, 1.30, 1.35]
T_GRID = [0.60, 0.65, 0.70, 0.75, 0.80, 0.85]


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), CAP)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    print(f"base built ({time.time() - t_all:.1f}s)", flush=True)

    cache = {}

    def run(b, f, t):
        key = (round(b, 4), round(f, 4), round(t, 4))
        if key in cache:
            return cache[key]
        cs = [beta_cap(bp, b), beta_cap(fq, f), beta_cap(fh, t)]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        row = dict(bcap=b, fcap=f, tcap=t,
                   cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                   maxdd=s["max_dd"] * 100, gross=float(info["avg_gross"]))
        cache[key] = (row, r)
        return cache[key]

    def score(row):
        """Feasible = DD no worse than the published headline. Then max CAGR."""
        feas = row["maxdd"] >= DD_BAR
        return (1 if feas else 0, row["cagr"])

    def show(tag, row):
        print(f"  {tag:26s} B{row['bcap']:.3f} F{row['fcap']:.3f} "
              f"T{row['tcap']:.3f}  cagr {row['cagr']:6.2f}  "
              f"sh {row['sharpe']:.3f}  dd {row['maxdd']:7.2f}  "
              f"gross {row['gross']:.3f}", flush=True)

    # ---- reference point -------------------------------------------------
    print("\n[ref] published caps", flush=True)
    ref, _ = run(*HEAD)
    show("HEADLINE", ref)

    # ---- stage A: BCAP ---------------------------------------------------
    print("\n[A] BCAP sweep (F1.25 T0.75)", flush=True)
    best = None
    for b in B_GRID:
        row, _ = run(b, 1.25, 0.75)
        show(f"B{b:.2f}", row)
        if best is None or score(row) > score(best):
            best = row
    b0 = best["bcap"]

    # ---- stage B: FCAP ---------------------------------------------------
    print(f"\n[B] FCAP sweep (B{b0:.3f} T0.75)", flush=True)
    for f in F_GRID:
        row, _ = run(b0, f, 0.75)
        show(f"F{f:.2f}", row)
        if score(row) > score(best):
            best = row
    f0 = best["fcap"]

    # ---- stage C: HCAP ---------------------------------------------------
    print(f"\n[C] HCAP sweep (B{b0:.3f} F{f0:.3f})", flush=True)
    for t in T_GRID:
        row, _ = run(b0, f0, t)
        show(f"T{t:.2f}", row)
        if score(row) > score(best):
            best = row
    t0 = best["tcap"]

    # ---- stage D: local 3x3x3 -------------------------------------------
    print(f"\n[D] local grid around B{b0:.3f} F{f0:.3f} T{t0:.3f}", flush=True)
    for b in (b0 - 0.025, b0, b0 + 0.025):
        for f in (f0 - 0.025, f0, f0 + 0.025):
            for t in (t0 - 0.025, t0, t0 + 0.025):
                row, _ = run(b, f, t)
                if score(row) > score(best):
                    best = row
    show("BEST", best)

    # ---- finalists: survival, halves, LOO --------------------------------
    ranked = sorted(cache.values(), key=lambda kv: score(kv[0]), reverse=True)
    finalists = []
    seen = set()
    for row, r in ranked:
        key = (round(row["bcap"], 3), round(row["fcap"], 3),
               round(row["tcap"], 3))
        if key in seen:
            continue
        seen.add(key)
        finalists.append((row, r))
        if len(finalists) == 3:
            break
    # always include the published point for comparison
    if (round(HEAD[0], 3), round(HEAD[1], 3), round(HEAD[2], 3)) not in seen:
        finalists.append(run(*HEAD))

    print("\n[E] finalists", flush=True)
    out_rows = []
    for row, r in finalists:
        ok, med, p10 = HL.survival(r, 1000, 0)
        rr = r.dropna()
        h = len(rr) // 2
        s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
        yrs = sorted(set(rr.index.year))
        loo = {}
        for y in yrs:
            sub = rr[rr.index.year != y]
            loo[str(y)] = round(stats(sub)["cagr"] * 100, 2)
        rec = dict(row)
        rec.update(h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"],
                   h1_cagr=s1["cagr"] * 100, h2_cagr=s2["cagr"] * 100,
                   surv=ok * 100, median=med, p10=p10, loo=loo,
                   loo_min=min(loo.values()), loo_max=max(loo.values()),
                   loo_above_50=sum(1 for v in loo.values() if v >= 50.0))
        out_rows.append(rec)
        print(f"  B{rec['bcap']:.3f} F{rec['fcap']:.3f} T{rec['tcap']:.3f}  "
              f"cagr {rec['cagr']:6.2f}  sh {rec['sharpe']:.3f}  "
              f"dd {rec['maxdd']:7.2f}  gross {rec['gross']:.3f}  "
              f"h1 {rec['h1_sharpe']:.3f}/{rec['h1_cagr']:.2f}  "
              f"h2 {rec['h2_sharpe']:.3f}/{rec['h2_cagr']:.2f}  "
              f"surv {rec['surv']:5.1f}%  med ${med:,.0f}  "
              f"LOO {rec['loo_min']:.2f}-{rec['loo_max']:.2f} "
              f"({rec['loo_above_50']}/{len(loo)})", flush=True)

    # ---- surface flatness ------------------------------------------------
    cagrs = [v[0]["cagr"] for v in cache.values()]
    dds = [v[0]["maxdd"] for v in cache.values()]
    flat = dict(n=len(cache), cagr_min=min(cagrs), cagr_max=max(cagrs),
                cagr_sd=float(np.std(cagrs)),
                dd_min=min(dds), dd_max=max(dds),
                n_feasible=sum(1 for d in dds if d >= DD_BAR))
    print(f"\n[F] surface: n={flat['n']}  cagr {flat['cagr_min']:.2f}-"
          f"{flat['cagr_max']:.2f} (sd {flat['cagr_sd']:.2f})  "
          f"dd {flat['dd_min']:.2f}..{flat['dd_max']:.2f}  "
          f"feasible {flat['n_feasible']}/{flat['n']}", flush=True)

    with open(OUT, "w") as fh_:
        json.dump(dict(ref=ref, best=best, finalists=out_rows, surface=flat,
                       secs=round(time.time() - t_all, 1)), fh_, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
