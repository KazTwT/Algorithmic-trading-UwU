"""The user wants >=50% CAGR back on the honest (label-free) book, without giving
up the drawdown improvement. The F cap raises Sharpe (1.032 -> 1.093) but cuts
gross (1.978 -> 1.847), so the obvious move is to spend that Sharpe on leverage.

Part A: leverage ladder on cap6 + SPY1.25 x Fcap1.25, with the SPY-only book at
        the same leverage as a control (does the F cap still help at high lev?).
Part B: at the first leverage that clears 50% CAGR, test a third style factor
        (IWM / HYG / UUP residual) multiplied into the same cap stack.

Writes results/lev50_lab.json.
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

OUT = os.path.join("results", "lev50_lab.json")
LADDER = (3.50, 4.00, 4.50, 5.00, 5.50, 6.00)
FCAP = 1.25
THIRD = ("IWM", "HYG", "UUP")
TCAPS = (1.00, 1.25, 1.50)


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid(ticker):
    """Return of `ticker` with its SPY beta removed."""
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
    spy_cap = beta_cap(beta_path(r_u, SPY, LOOK), BCAP)
    fcap = beta_cap(beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan), FCAP)
    both = lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e)

    # --- Part A: ladder
    best_lev = None
    for lev in LADDER:
        row, _ = measure(f"cap6 SPY1.25 x F1.25 @{lev:.2f}x", lev=lev, sel=sel,
                         expo2=both)
        rows.append(row)
        row, _ = measure(f"cap6 SPY1.25 only   @{lev:.2f}x", lev=lev, sel=sel,
                         expo2=spy_cap)
        rows.append(row)
        if best_lev is None and row["cagr"] >= 50.0:
            best_lev = lev
    if best_lev is None:
        best_lev = LADDER[-1]
    print(f"\nfirst leverage clearing 50% CAGR: {best_lev:.2f}x\n", flush=True)

    # --- Part B: third style factor at that leverage
    for t in THIRD:
        bt = beta_to(r_u, resid(t)).replace([np.inf, -np.inf], np.nan)
        for cap in TCAPS:
            tcap = beta_cap(bt, cap)
            row, _ = measure(f"cap6 SPY1.25 x F1.25 x {t}{cap:.2f} @{best_lev:.2f}x",
                             lev=best_lev, sel=sel,
                             expo2=lambda j, e, a=both, b=tcap: a(j, e) * b(j, e))
            rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
