"""Q2 follow-up: the combined SPY-beta x residual-QQQ cap improves monotonically
toward looser caps, so the grid in qqq_lab stopped too early. Extend it upward,
then seed-sweep whatever wins.

qqq_lab reference (seed 0, cap4, lev3.50, 5% fin):
  SPY Bcap1.25 alone            41.57 / 1.074 / -43.56 / surv 64.7
  SPY1.25 x Fcap1.00            41.26 / 1.125 / -35.60 / surv 66.1
F-only caps are pure de-levering (DD pinned at -53.13 for every cap) - rejected.

Writes results/qqq_lab2.json.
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

OUT = os.path.join("results", "qqq_lab2.json")
QQQ = V8.load_series(os.path.join(V8.TSMOM, "QQQ.csv"), C.index, strict=True)
GRID = (1.25, 1.50, 2.00, 3.00, 5.00)
SEED_CAPS = (1.00, 1.50)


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


def paths(seed):
    """Uncapped 2.50x book for this seed -> (SPY beta path, F beta path)."""
    sel = sel_hist(annual(seed), 4)
    _, eq_u = measure(f"s{seed} cap4 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    return (sel,
            beta_path(r_u, SPY, LOOK),
            beta_to(r_u, resid_qqq()).replace([np.inf, -np.inf], np.nan))


def main():
    rows = []
    sel, bp_spy, bf = paths(0)
    spy_cap = beta_cap(bp_spy, BCAP)

    for cap in GRID:
        fcap = beta_cap(bf, cap)
        row, _ = measure(f"cap4 + SPY1.25 x Fcap{cap:.2f}", sel=sel,
                         expo2=lambda j, eq, a=spy_cap, b=fcap: a(j, eq) * b(j, eq))
        rows.append(row)

    for seed in range(1, 5):
        sel, bp_spy, bf = paths(seed)
        spy_cap = beta_cap(bp_spy, BCAP)
        for cap in SEED_CAPS:
            fcap = beta_cap(bf, cap)
            row, _ = measure(f"s{seed} cap4 + SPY1.25 x Fcap{cap:.2f}", sel=sel,
                             expo2=lambda j, eq, a=spy_cap, b=fcap: a(j, eq) * b(j, eq))
            rows.append(row)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
