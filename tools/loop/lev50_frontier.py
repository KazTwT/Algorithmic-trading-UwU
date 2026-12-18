"""Final refinement: find the beta cap that holds maxDD at or better than the
-39.15% reference while still clearing 50% CAGR, at the realistic 2.5% borrow cost.

lev50_lab3 bracketed it: B0.75 @5.50x fin0.025 ~ 46.5% CAGR at ~-38.4% DD, and
B1.00 @5.50x fin0.025 = 53.66% at -44.11%. The crossing is somewhere in between.
Grid BCAP 0.80-0.95 x lev 5.00-6.00 at fin 0.025 and pick the best CAGR subject to
maxDD >= -39.15%.

Writes results/lev50_frontier.json.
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

OUT = os.path.join("results", "lev50_frontier.json")
BCAPS = (0.80, 0.85, 0.90, 0.95)
LEVS = (5.00, 5.50, 6.00)
FIN = 0.025
FCAP = 1.25
DD_BAR = -39.15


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

    best = None
    for bcap in BCAPS:
        spy_cap = beta_cap(bp, bcap)
        for lev in LEVS:
            row, _ = measure(f"B{bcap:.2f} x F1.25 @{lev:.2f}x fin{FIN:.3f}", lev=lev,
                             sel=sel, fin_spread=FIN,
                             expo2=lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e))
            rows.append(row)
            if row["maxdd"] >= DD_BAR and row["cagr"] >= 50.0:
                if best is None or row["cagr"] > best["cagr"]:
                    best = row

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)

    print(f"\n--- best CAGR with maxDD >= {DD_BAR}% and CAGR >= 50% ---")
    if best:
        print(f"{best['name']}  cagr {best['cagr']:.2f}  sh {best['sharpe']:.3f}  "
              f"dd {best['maxdd']:.2f}  surv {best['surv']:.1f}  gross {best['gross']:.3f}")
    else:
        print("none - the 50% / -39.15% corner is empty")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
