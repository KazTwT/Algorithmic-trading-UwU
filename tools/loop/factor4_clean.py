"""4-factor (IWM residual cap) measured on the PUBLISHED basis.

factor4_lab2/lab3 disagree with sector_headline.py on the 3-factor baseline
(61.17 vs 55.45) even though the nominal config is identical. This script
copies sector_headline.py's cap3 block verbatim and only adds the IWM cap,
so the 3-factor and 4-factor rows are guaranteed apples-to-apples.

Writes results/factor4_clean.json.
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
CAP = 3
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
ICAP = 0.50
OUT = os.path.join("results", "factor4_clean.json")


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


def run(name, lev, sel, expo=None):
    t0 = time.time()
    r, eq, info = build2(lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    h = len(r) // 2
    s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               gross=round(float(info["avg_gross"]), 3),
               h1_sharpe=round(s1["sharpe"], 3),
               h2_sharpe=round(s2["sharpe"], 3),
               h1_cagr=round(s1["cagr"] * 100, 2),
               h2_cagr=round(s2["cagr"] * 100, 2),
               secs=round(time.time() - t0, 1))
    print(f"{name:<24} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} gross {row['gross']:>5} "
          f"| h1 {row['h1_sharpe']:>6} h2 {row['h2_sharpe']:>6} "
          f"({row['secs']}s)", flush=True)
    return row, r


def main():
    rows = []
    print("building annual label sets", flush=True)
    by_year = annual(0)
    f_src = resid("QQQ")
    h_src = resid("HYG")
    i_src = resid("IWM")

    sel = sel_hist(by_year, CAP)
    _, r_u = run(f"cap{CAP} 2.50x unc", 2.50, sel)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, f_src).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, h_src).replace([np.inf, -np.inf], np.nan)
    i_res = beta_to(r_u, i_src).replace([np.inf, -np.inf], np.nan)

    caps3 = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo3 = lambda j, e, cs=caps3: np.prod([c(j, e) for c in cs])
    row, _ = run("3-factor (published)", LEV, sel, expo3)
    row["n_factors"] = 3
    rows.append(row)

    for icap in (0.30, 0.40, 0.50, 0.60, 0.75, 1.00):
        caps4 = caps3 + [beta_cap(i_res, icap)]
        expo4 = lambda j, e, cs=caps4: np.prod([c(j, e) for c in cs])
        row, _ = run(f"4-factor icap={icap}", LEV, sel, expo4)
        row["n_factors"] = 4
        row["icap"] = icap
        rows.append(row)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=1)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
