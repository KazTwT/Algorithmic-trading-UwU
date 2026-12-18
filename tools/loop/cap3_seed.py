"""Is the cap3 spike real, or a knife-edge?

The re-measured cap sweep is cap6 52.96, cap5 52.14, cap4 54.55, cap3 61.17,
cap2 44.01, cap1 39.41 -- a 7pp spike at cap3 then a 17pp drop. That shape is
suspicious. Test it against the one free parameter that should not matter:
the cluster-label seed.

If cap3 moves a lot with the seed, 61.17 is noise and the published 55.45
(gentler curve) is the more honest number.

Writes results/cap3_seed.json.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import C, SPY, RET, beta_path, beta_cap, stats
from sector_lab import cluster_labels
from lookahead_lab import build2, sel_hist

FIN = 0.025
LEV = 5.00
LOOK = 85
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join("results", "cap4_seed.json")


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


def headline(sel):
    r_u, _, _ = build2(lev=2.50, sel=sel, fin_spread=FIN)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
    r, _, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    return dict(cagr=round(s["cagr"] * 100, 2),
                sharpe=round(s["sharpe"], 3),
                maxdd=round(s["max_dd"] * 100, 2),
                gross=round(float(info["avg_gross"]), 3))


def main():
    rows = []
    for seed in (3, 4, 5):
        t0 = time.time()
        by_year = annual(seed)
        for cap in (4, 6):
            row = headline(sel_hist(by_year, cap))
            row["seed"] = seed
            row["cap"] = cap
            rows.append(row)
            print(f"seed {seed} cap {cap}  cagr {row['cagr']:>7} "
                  f"sh {row['sharpe']:>6} dd {row['maxdd']:>7} "
                  f"gross {row['gross']:>5}  ({time.time() - t0:.0f}s)", flush=True)
    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=1)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
