"""Q2 on the cap6 baseline. cap6 is a no-op (TOP_N=6), so this book needs no
clustering at all - it is the label-free, seed-free baseline. If the residual-QQQ
cap transfers here, cap6 becomes the more defensible headline.

Reference (honest labels, lev3.50, 5% fin):
  cap4 + SPY1.25                39.73 / 1.041 / -45.06 / surv 62.0  (5-seed mean)
  cap4 + SPY1.25 x Fcap1.50     40.73 / 1.092 / -40.39 / surv 64.6  (5-seed mean)
  cap6 + SPY1.25                39.44 / 1.032 / -43.42 / surv 61.0  (label-free)

Writes results/qqq_lab3.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import RET, SPY, C, beta_path, beta_cap
from sector_lab import cluster_labels
from lookahead_lab import measure, sel_hist, BCAP, LOOK

OUT = os.path.join("results", "qqq_lab3.json")
QQQ = V8.load_series(os.path.join(V8.TSMOM, "QQQ.csv"), C.index, strict=True)
GRID = (1.00, 1.25, 1.50, 2.00, 3.00, 5.00)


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
    rows = []
    sel = sel_hist(annual(0), 6)          # cap6 == no cluster constraint
    _, eq_u = measure("cap6 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    bp_spy = beta_path(r_u, SPY, LOOK)
    bf = beta_to(r_u, resid_qqq()).replace([np.inf, -np.inf], np.nan)
    spy_cap = beta_cap(bp_spy, BCAP)

    row, _ = measure("cap6 + SPY1.25", sel=sel, expo2=spy_cap)
    rows.append(row)

    for cap in GRID:
        fcap = beta_cap(bf, cap)
        row, _ = measure(f"cap6 + SPY1.25 x Fcap{cap:.2f}", sel=sel,
                         expo2=lambda j, eq, a=spy_cap, b=fcap: a(j, eq) * b(j, eq))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
