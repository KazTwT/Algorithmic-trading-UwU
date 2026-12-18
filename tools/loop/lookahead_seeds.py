"""Follow-up to lookahead_lab: is the honest-cluster collapse a seed artifact?

lookahead_lab found annual historical clustering costs 15pp of CAGR
(47.96 -> 32.94). k-means on noisy short-history correlations could easily be
unlucky at seed 0, so sweep seeds. Also sweep the cluster cap under honest
labels - if the cap is the fragile part, a looser cap should recover.

Writes results/lookahead_seeds.json.
"""
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import RET, SPY, CAP, beta_path, beta_cap
from sector_lab import cluster_labels
from lookahead_lab import build2, measure, sel_hist, LEV, BCAP, LOOK

OUT = os.path.join("results", "lookahead_seeds.json")


def annual(seed):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def main():
    rows = []
    for seed in range(5):
        by_year = annual(seed)
        sel = sel_hist(by_year, CAP)
        _, eq_u = measure(f"seed{seed} 2.50x uncapped", lev=2.50, sel=sel)
        bp = beta_path(eq_u.pct_change(), SPY, LOOK)
        row, _ = measure(f"seed{seed} + Bcap1.25", sel=sel,
                         expo2=beta_cap(bp, BCAP))
        rows.append(row)

    # --- cap sweep under honest labels, seed 0
    by_year = annual(0)
    for cap in (3, 4, 6):
        sel = sel_hist(by_year, cap)
        _, eq_u = measure(f"cap{cap} 2.50x uncapped", lev=2.50, sel=sel)
        bp = beta_path(eq_u.pct_change(), SPY, LOOK)
        row, _ = measure(f"cap{cap} + Bcap1.25", sel=sel,
                         expo2=beta_cap(bp, BCAP))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
