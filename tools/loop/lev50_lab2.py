"""The leverage ladder says DD/CAGR is ~0.91 at 3.50x and worsens with leverage
(1.00 at 5.00x, 1.10 at 6.00x). So 50% CAGR costs ~-50% DD if leverage is the only
dial. The beta cap is the other dial: it cuts gross and raises Sharpe. Grid the two
together and find the cheapest 50% CAGR.

Part A: BCAP x leverage grid at Fcap1.25.
Part B: financing sensitivity at the best point (borrow cost is the biggest single
        drag at high gross - at 5x gross 2.5 the borrow alone is ~7.5%/yr at 5%).

Writes results/lev50_lab2.json.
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
from lookahead_lab import measure, sel_hist, LOOK

OUT = os.path.join("results", "lev50_lab2.json")
BCAPS = (0.75, 1.00, 1.25, 1.50)
LEVS = (4.00, 4.50, 5.00, 5.50, 6.00)
FCAP = 1.25
FINS = (0.02, 0.03, 0.05)


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid(ticker):
    px = V8.load_series(os.path.join(V8.TSMOM, f"{ticker}.csv"), C.index, strict=True)
    r = px.pct_change()
    rs = SPY.pct_change()
    b = r.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (r - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def main():
    rows = []
    sel = sel_hist(annual(0), 6)
    _, eq_u = measure("cap6 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    bp = beta_path(r_u, SPY, LOOK)
    fcap = beta_cap(beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan), FCAP)

    # --- Part A: BCAP x leverage
    best = None
    for bcap in BCAPS:
        spy_cap = beta_cap(bp, bcap)
        for lev in LEVS:
            row, _ = measure(f"B{bcap:.2f} x F1.25 @{lev:.2f}x", lev=lev, sel=sel,
                             expo2=lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e))
            rows.append(row)
            if row["cagr"] >= 50.0:
                key = (row["maxdd"], row["cagr"])
                if best is None or key > best[0]:
                    best = (key, bcap, lev)
    if best is None:
        print("\nno grid point clears 50% CAGR")
        best = ((0, 0), BCAPS[-1], LEVS[-1])
    _, bcap, lev = best
    print(f"\ncheapest 50%+ point: B{bcap:.2f} x F1.25 @{lev:.2f}x\n", flush=True)

    # --- Part B: financing at that point
    spy_cap = beta_cap(bp, bcap)
    for fin in FINS:
        row, _ = measure(f"B{bcap:.2f} x F1.25 @{lev:.2f}x fin{fin:.2f}", lev=lev,
                         sel=sel, fin_spread=fin,
                         expo2=lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
