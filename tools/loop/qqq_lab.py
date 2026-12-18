"""ChatGPT's Q2: does a residual-QQQ style factor add anything on top of the
SPY beta cap?

Factor: F_t = r_QQQ,t - beta_QQQ,SPY,t * r_SPY,t, with beta_QQQ,SPY a rolling
85-session beta. F is the part of QQQ that SPY does not explain - a growth /
long-duration style factor. The book is a momentum book, so it loads on that
style. If we scale exposure down when the book's beta to F is high, we may cut
drawdown without giving up CAGR.

Baseline is the honest-label cap4 book (expanding annual clusters, seed 0,
Bcap1.25, lev3.50, 5% financing) = 41.57 / 1.074 / -43.56 / surv 64.7.

Tests, all at lev3.50 / 5% fin on the same cap4 selection:
  - F cap alone, several caps
  - F cap multiplied into the existing SPY beta cap (the real question)

Writes results/qqq_lab.json.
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

OUT = os.path.join("results", "qqq_lab.json")
QQQ = V8.load_series(os.path.join(V8.TSMOM, "QQQ.csv"), C.index, strict=True)
CAPS = (0.10, 0.20, 0.30, 0.50, 0.75, 1.00)


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid_qqq():
    """F = r_QQQ - beta_QQQ,SPY * r_SPY, beta on a rolling 85-session window."""
    rq = QQQ.pct_change()
    rs = SPY.pct_change()
    b = rq.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (rq - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    """Rolling beta of a return series to a return series (not a price)."""
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def main():
    sel = sel_hist(annual(), 4)
    _, eq_u = measure("cap4 2.50x uncapped", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()

    f = resid_qqq()
    bf = beta_to(r_u, f).replace([np.inf, -np.inf], np.nan)
    q = bf.dropna().quantile([0.05, 0.25, 0.50, 0.75, 0.95])
    print("book beta to residual-QQQ factor, quantiles:")
    print("  " + "  ".join(f"p{int(k*100)}={v:.3f}" for k, v in q.items()))

    bp_spy = beta_path(r_u, SPY, LOOK)
    spy_cap = beta_cap(bp_spy, BCAP)

    rows = []
    row, _ = measure("cap4 + SPY Bcap1.25 (reference)", sel=sel, expo2=spy_cap)
    rows.append(row)

    for cap in CAPS:
        fcap = beta_cap(bf, cap)
        row, _ = measure(f"cap4 + Fcap{cap:.2f}", sel=sel, expo2=fcap)
        rows.append(row)
        row, _ = measure(f"cap4 + SPY1.25 x Fcap{cap:.2f}", sel=sel,
                         expo2=lambda j, eq, a=spy_cap, b=fcap: a(j, eq) * b(j, eq))
        rows.append(row)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
