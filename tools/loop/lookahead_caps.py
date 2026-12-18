"""Seed robustness for the honest-label cluster caps that looked best.

Under honest annual labels at seed 0: cap2 32.94, cap3 42.83, cap4 41.57,
cap6 39.44 (all with Bcap1.25 lev3.50 at 5% financing). cap6 is label-free so
it needs no seed sweep. Sweep seeds 1-4 for cap3 and cap4.

Writes results/lookahead_caps.json.
"""
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import RET, SPY, beta_path, beta_cap
from sector_lab import cluster_labels
from lookahead_lab import measure, sel_hist, BCAP, LOOK

OUT = os.path.join("results", "lookahead_caps.json")


def annual(seed):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def main():
    rows = []
    for seed in range(1, 5):
        by_year = annual(seed)
        for cap in (3, 4):
            sel = sel_hist(by_year, cap)
            _, eq_u = measure(f"s{seed} cap{cap} unc", lev=2.50, sel=sel)
            bp = beta_path(eq_u.pct_change(), SPY, LOOK)
            row, _ = measure(f"s{seed} cap{cap} +Bcap", sel=sel,
                             expo2=beta_cap(bp, BCAP))
            rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
