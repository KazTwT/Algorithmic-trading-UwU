"""Build the cap3 headline return series and cache it.

cap3 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%, honest annual labels.
The three cap paths are rebuilt from cap3's OWN 2.50x uncapped book.

Writes results/cap3_returns.csv (2260 rows) for the analysis-only scripts.
"""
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
CAP = 3
OUT = os.path.join("results", "cap3_returns.csv")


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
    t0 = time.time()
    by_year = annual(0)
    sel = sel_hist(by_year, CAP)

    r_u, _, _ = build2(lev=2.50, sel=sel, fin_spread=FIN)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])

    r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    h = len(r) // 2
    s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    print("cap%d headline  %.2f%% CAGR / %.3f Sharpe / %.2f%% maxDD / "
          "%.1f%% surv / gross %.3f"
          % (CAP, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
             surv * 100, float(info["avg_gross"])))
    print("  h1 %.3f / %.2f%%   h2 %.3f / %.2f%%"
          % (s1["sharpe"], s1["cagr"] * 100, s2["sharpe"], s2["cagr"] * 100))
    print("  plan median final $%s  p10 $%s"
          % (format(int(med), ","), format(int(p10), ",")))

    r.to_csv(OUT, header=["ret"])
    print("wrote %s (%d rows, %.1fs)" % (OUT, len(r), time.time() - t0))


if __name__ == "__main__":
    main()
