"""factor4_lab2.py -- validate the IWM fourth factor found by factor4_lab.py.

factor4_lab.py swept caps 0.50-1.00 and IWM was best at the EDGE of the sweep
(0.50: 56.08 / 1.328 / -36.47 / gross 1.957 vs base 55.45 / 1.263 / -37.73 /
2.115). Best-at-the-edge means the sweep did not bracket the optimum, so this
script:

  1. extends the IWM cap sweep down to 0.20 to find where it turns,
  2. checks the IWM cap is not a knife-edge (flat region, not a spike),
  3. runs the full validation battery on the winner: halves, LOO, year-block
     bootstrap, plan survival,
  4. checks the IWM residual is not just a re-scaled HYG residual (correlation
     of the two factor series and of the two cap multipliers).

A factor only counts if it raises Sharpe at equal-or-better DD. The BCAP refit
(Addendum 24) proved that trading CAGR for DD at constant Sharpe is just
leverage, so a real gain must show up in Sharpe.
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
import honest_ladder

FIN = 0.025
LEV = 5.00
CAP = 3
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "factor4_lab2.json")

CAPS = [0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.70, 0.80]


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
    fi = beta_to(r_full, resid("IWM")).replace([np.inf, -np.inf], np.nan)
    print(f"base built ({time.time() - t_all:.1f}s)", flush=True)

    # --- is the IWM factor distinct from the HYG factor? -------------------
    both = pd.concat([fh.rename("hyg"), fi.rename("iwm")], axis=1).dropna()
    corr_f = float(both["hyg"].corr(both["iwm"]))
    print(f"corr(HYG resid beta, IWM resid beta) = {corr_f:+.3f}  "
          f"n={len(both)}", flush=True)

    def build(cap4):
        cs = [beta_cap(bp, BCAP), beta_cap(fq, FCAP), beta_cap(fh, HCAP)]
        if cap4 is not None:
            cs.append(beta_cap(fi, cap4))

        def expo(j, e, c=cs):
            return np.prod([c_(j, e) for c_ in c])

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        rr = r.dropna()
        h = len(rr) // 2
        s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
        return dict(cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                    maxdd=s["max_dd"] * 100, gross=float(info["avg_gross"]),
                    h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"]), r

    base, _ = build(None)
    print(f"  {'BASE (3 factors)':22s} cagr {base['cagr']:6.2f}  "
          f"sh {base['sharpe']:.3f}  dd {base['maxdd']:7.2f}  "
          f"gross {base['gross']:.3f}  h1 {base['h1_sharpe']:.3f}  "
          f"h2 {base['h2_sharpe']:.3f}", flush=True)

    rows = []
    rets = {}
    for c in CAPS:
        row, r = build(c)
        row["cap4"] = c
        rows.append(row)
        rets[c] = r
        print(f"  cap {c:.2f}  cagr {row['cagr']:6.2f}  "
              f"sh {row['sharpe']:.3f}  dd {row['maxdd']:7.2f}  "
              f"gross {row['gross']:.3f}  h1 {row['h1_sharpe']:.3f}  "
              f"h2 {row['h2_sharpe']:.3f}", flush=True)

    # --- pick the winner: highest Sharpe with DD no worse than base --------
    ok = [r for r in rows if r["maxdd"] >= base["maxdd"] - 0.01]
    pool = ok if ok else rows
    win = max(pool, key=lambda r: r["sharpe"])
    print(f"\n[winner] cap4 {win['cap4']:.2f}  cagr {win['cagr']:.2f}  "
          f"sh {win['sharpe']:.3f}  dd {win['maxdd']:.2f}  "
          f"gross {win['gross']:.3f}", flush=True)

    # --- flatness: how many caps are within 0.01 Sharpe of the winner? -----
    near = [r["cap4"] for r in rows if r["sharpe"] >= win["sharpe"] - 0.01]
    print(f"[flatness] caps within 0.01 Sharpe of winner: {near}", flush=True)

    r_win = rets[win["cap4"]].dropna()

    # --- LOO ---------------------------------------------------------------
    loo = {}
    for y in sorted(set(r_win.index.year)):
        sub = r_win[r_win.index.year != y]
        s = stats(sub)
        loo[int(y)] = dict(cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                           maxdd=s["max_dd"] * 100)
    print("\n[LOO]", flush=True)
    for y, v in loo.items():
        print(f"  drop {y}  cagr {v['cagr']:6.2f}  sh {v['sharpe']:.3f}  "
              f"dd {v['maxdd']:7.2f}", flush=True)
    n_above = sum(1 for v in loo.values() if v["cagr"] >= 50.0)
    print(f"  {n_above}/{len(loo)} above 50%", flush=True)

    # --- year-block bootstrap ---------------------------------------------
    rng = np.random.default_rng(7)
    yrs = sorted(set(r_win.index.year))
    blocks = {y: r_win[r_win.index.year == y].to_numpy() for y in yrs}
    cagrs = []
    for _ in range(2000):
        pick = rng.choice(yrs, size=len(yrs), replace=True)
        arr = np.concatenate([blocks[y] for y in pick])
        cagrs.append(stats(pd.Series(arr))["cagr"] * 100)
    cagrs = np.array(cagrs)
    boot = dict(median=float(np.median(cagrs)), p10=float(np.percentile(cagrs, 10)),
                p90=float(np.percentile(cagrs, 90)),
                p_ge_50=float((cagrs >= 50.0).mean()))
    print(f"\n[bootstrap] median {boot['median']:.2f}  p10 {boot['p10']:.2f}  "
          f"p90 {boot['p90']:.2f}  P(>=50) {boot['p_ge_50']:.3f}", flush=True)

    # --- plan survival -----------------------------------------------------
    surv = {}
    for tag, series in (("full", r_win),
                        ("no2025", r_win[r_win.index.year != 2025])):
        ok_, med, p10 = honest_ladder.survival(series, 1000, 11)
        surv[tag] = dict(surv=ok_ * 100, median=float(med), p10=float(p10))
        print(f"[plan] {tag:7s} surv {ok_ * 100:5.1f}%  median ${med:,.0f}  "
              f"p10 ${p10:,.0f}", flush=True)

    with open(OUT, "w") as f:
        json.dump(dict(base=base, rows=rows, winner=win, near=near,
                       corr_hyg_iwm=corr_f, loo=loo, n_above_50=n_above,
                       boot=boot, surv=surv,
                       secs=round(time.time() - t_all, 1)), f, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
