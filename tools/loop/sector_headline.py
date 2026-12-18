"""Does sector neutrality help the CURRENT headline?

The old sector_lab.py numbers (17% CAGR / 0.64 Sharpe) were built on the
pre-leverage 1.25x baseline with full-sample (look-ahead) cluster labels, so
they do not answer the question for the delivered config.

This re-tests the cluster cap on the delivered config:
  cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%, honest annual labels.

For every cluster cap the beta / QQQ-residual / HYG-residual paths are rebuilt
from that cap's OWN 2.50x uncapped book, so the comparison is apples to apples
and no cap is scored against another cap's risk path.

NOTE: the beta path is taken from the returned `r` (n=2260), never from
`eq.pct_change()` - `eq` carries the 2015-16 warmup and those zeros silently
disable the cap for the first 85 sessions.

Writes results/sector_headline.json.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import C, SPY, RET, beta_path, beta_cap, stats, survival, N_BOOT
from sector_lab import cluster_labels
from lookahead_lab import build2, sel_hist

FIN = 0.025
LEV = 5.00
LOOK = 85
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join("results", "sector_headline.json")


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
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    h = len(r) // 2
    s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               gross=round(float(info["avg_gross"]), 3),
               h1_sharpe=round(s1["sharpe"], 3),
               h2_sharpe=round(s2["sharpe"], 3),
               h1_cagr=round(s1["cagr"] * 100, 2),
               h2_cagr=round(s2["cagr"] * 100, 2),
               secs=round(time.time() - t0, 1))
    print(f"{name:<22} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} gross {row['gross']:>5} "
          f"| h1 {row['h1_sharpe']:>6} h2 {row['h2_sharpe']:>6} "
          f"({row['secs']}s)", flush=True)
    return row, r


def main():
    rows = []
    print("building annual label sets", flush=True)
    by_year = annual(0)
    f_src = resid("QQQ")
    h_src = resid("HYG")

    for cap in (6, 5, 4, 3, 2, 1):
        sel = sel_hist(by_year, cap)
        _, r_u = run(f"cap{cap} 2.50x unc", 2.50, sel)
        bp = beta_path(r_u, SPY, LOOK)
        f_res = beta_to(r_u, f_src).replace([np.inf, -np.inf], np.nan)
        h_res = beta_to(r_u, h_src).replace([np.inf, -np.inf], np.nan)
        caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
        expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
        row, _ = run(f"cap{cap} headline", LEV, sel, expo)
        row["cap"] = cap
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
