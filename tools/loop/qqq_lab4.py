"""Robustness for the new label-free headline: cap6 + SPY1.25 x Fcap1.25.

cap6 is a no-op (TOP_N=6), so this book uses no clustering at all - no labels,
no seeds, no look-ahead. Prints full stats, halves, and leave-one-year-out.

Writes results/qqq_lab4.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import RET, SPY, C, beta_path, beta_cap, stats, survival, N_BOOT
from sector_lab import cluster_labels
from lookahead_lab import measure, sel_hist, BCAP, LOOK

OUT = os.path.join("results", "qqq_lab4.json")
QQQ = V8.load_series(os.path.join(V8.TSMOM, "QQQ.csv"), C.index, strict=True)
FCAP = 1.25


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid_qqq():
    rq = QQQ.pct_change()
    rs = SPY.pct_change()
    b = rq.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (rq - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def main():
    sel = sel_hist(annual(0), 6)
    _, eq_u = measure("cap6 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    spy_cap = beta_cap(beta_path(r_u, SPY, LOOK), BCAP)
    fcap = beta_cap(beta_to(r_u, resid_qqq()).replace([np.inf, -np.inf], np.nan), FCAP)

    row, eq = measure(f"cap6 + SPY1.25 x Fcap{FCAP:.2f}", sel=sel,
                      expo2=lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e))
    r = eq.pct_change().dropna()

    loo = []
    for y in sorted({d.year for d in r.index}):
        rr = r[r.index.year != y]
        s = stats(rr)
        loo.append(dict(year=y, cagr=round(s["cagr"] * 100, 2),
                        sharpe=round(s["sharpe"], 3),
                        maxdd=round(s["max_dd"] * 100, 2)))
        print(f"  drop {y}: cagr {loo[-1]['cagr']:>7} sh {loo[-1]['sharpe']:>6} "
              f"dd {loo[-1]['maxdd']:>7}", flush=True)

    out = dict(headline=row, loo=loo)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
