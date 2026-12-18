"""Follow-up to lev50_lab2: the BCAP x leverage grid showed the beta cap is a far
better DD dial than leverage (B0.75 @6.00x = 44.43% CAGR at -41.81% DD, vs B1.25
@5.00x = 50.13% at -50.22%). Financing then turned out to be worth ~7pp of CAGR at
6x gross. So: what is the cheapest DD that still clears 50% CAGR, once borrow cost
is realistic?

Grid BCAP (0.75, 1.00) x lev (5.00, 5.50, 6.00) x fin (0.02, 0.03, 0.05).
Writes results/lev50_lab3.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import SPY, C, beta_path, beta_cap
from sector_lab import cluster_labels
from lookahead_lab import measure, sel_hist, LOOK

OUT = os.path.join("results", "lev50_lab3.json")
BCAPS = (0.75, 1.00)
LEVS = (5.00, 5.50, 6.00)
FINS = (0.02, 0.03, 0.05)
FCAP = 1.25


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


from sharpe_lab import RET  # noqa: E402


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

    best = None
    for bcap in BCAPS:
        spy_cap = beta_cap(bp, bcap)
        for lev in LEVS:
            for fin in FINS:
                row, _ = measure(f"B{bcap:.2f} x F1.25 @{lev:.2f}x fin{fin:.2f}",
                                 lev=lev, sel=sel, fin_spread=fin,
                                 expo2=lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e))
                rows.append(row)
                if row["cagr"] >= 50.0:
                    key = (row["maxdd"], row["cagr"])
                    if best is None or key > best[0]:
                        best = (key, row["name"])

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)

    print("\n--- cheapest DD clearing 50% CAGR ---")
    if best:
        print(f"{best[1]}  dd {best[0][0]:.2f}  cagr {best[0][1]:.2f}")
    else:
        print("none")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
