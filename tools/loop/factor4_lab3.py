"""factor4_lab3.py -- full validation of the IWM fourth factor at cap4 = 0.50.

factor4_lab2.py swept the IWM residual cap 0.20-0.80 and found a flat ridge:
caps 0.35-0.60 all sit within 0.01 Sharpe of the peak, DD is -36.47 at every
cap from 0.20 to 0.80, and gross falls monotonically as the cap tightens.
The Sharpe-maximising point (0.40) is inside that ridge but so is 0.50, and
0.50 buys +0.75pp CAGR for -0.002 Sharpe at identical DD.

This script publishes cap4 = 0.50 -- the CENTRE of the flat region, not the
grid maximum -- and runs the full battery on it: halves, LOO, year-block
bootstrap, plan survival, plus a causality spot-check that the IWM cap
multiplier is computable from truncated history alone.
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
ICAP = 0.50
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "factor4_lab3.json")


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), CAP)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel, fin_spread=FIN)
    # NOTE: use the returned r_u (n=2260, starts at V8.START), never eq_u.pct_change()
    # or a NaN-padded series over eq_u.index. Warmup padding makes the rolling beta
    # NaN for the first LOOK sessions, beta_cap then returns 1.0 and the cap silently
    # does not bind. That is the Addendum 18 trap in a new disguise.
    bp = beta_path(r_u, SPY, LOOK)
    fq = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    fi = beta_to(r_u, resid("IWM")).replace([np.inf, -np.inf], np.nan)
    print(f"base built ({time.time() - t_all:.1f}s)", flush=True)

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
                    h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"],
                    h1_cagr=s1["cagr"] * 100, h2_cagr=s2["cagr"] * 100), r

    base, _ = build(None)
    win, r_win = build(ICAP)
    for tag, row in (("BASE 3-factor", base), (f"NEW 4-factor cap4={ICAP}", win)):
        print(f"  {tag:24s} cagr {row['cagr']:6.2f}  sh {row['sharpe']:.3f}  "
              f"dd {row['maxdd']:7.2f}  gross {row['gross']:.3f}  "
              f"h1 {row['h1_sharpe']:.3f}/{row['h1_cagr']:.2f}  "
              f"h2 {row['h2_sharpe']:.3f}/{row['h2_cagr']:.2f}", flush=True)

    # --- causality spot-check: IWM cap from truncated history only ---------
    # beta_cap(fi, ICAP) at bar j must depend only on fi[:j+1]. Recompute the
    # multiplier on truncated series at a few checkpoints and compare.
    cap_full = beta_cap(fi, ICAP)
    checks = []
    for j in (300, 700, 1100, 1500, 1900, 2200):
        if j >= len(fi):
            continue
        trunc = fi.iloc[:j + 1]
        c_tr = beta_cap(trunc, ICAP)
        a, b = float(cap_full(j, None)), float(c_tr(j, None))
        checks.append(dict(j=int(j), full=a, trunc=b, diff=abs(a - b)))
    max_diff = max(c["diff"] for c in checks) if checks else float("nan")
    print(f"\n[causal] IWM cap truncation check: max abs diff {max_diff:.3e} "
          f"over {len(checks)} checkpoints", flush=True)

    r_win = r_win.dropna()

    # --- LOO ---------------------------------------------------------------
    loo = {}
    for y in sorted(set(r_win.index.year)):
        s = stats(r_win[r_win.index.year != y])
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
        cagrs.append(stats(pd.Series(np.concatenate([blocks[y] for y in pick])))
                     ["cagr"] * 100)
    cagrs = np.array(cagrs)
    boot = dict(median=float(np.median(cagrs)),
                p10=float(np.percentile(cagrs, 10)),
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

    # --- cache the return series ------------------------------------------
    csv = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "..", "results", "cap3_iwm_returns.csv")
    r_win.rename("ret").to_csv(csv)
    print(f"\ncached {csv}", flush=True)

    with open(OUT, "w") as f:
        json.dump(dict(base=base, winner=win, icap=ICAP, loo=loo,
                       n_above_50=n_above, boot=boot, surv=surv,
                       causal_max_diff=max_diff, causal_checks=checks,
                       secs=round(time.time() - t_all, 1)), f, indent=2)
    print(f"wrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
