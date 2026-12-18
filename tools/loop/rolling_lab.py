"""Does a rolling label window rescue the cluster cap?

lookahead_caps showed the cap2 advantage is pure look-ahead: under full-period
labels cap2 beats cap6 by 11pp, under honest annual labels it loses by 4pp.
The practitioner-honest alternative to expanding-window labels is a *rolling*
window - cluster on the trailing 3 years only, re-estimated each year. That is
what a live desk would actually do, and it may make the cap useful again.

Seeds 0-2, caps 2 and 4, trailing 756 sessions, Bcap1.25 lev3.50 at 5% fin.
Writes results/rolling_lab.json.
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

OUT = os.path.join("results", "rolling_lab.json")
WIN = 756


def rolling(seed):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        end = pd.Timestamp(f"{y - 1}-12-31")
        hist = RET.loc[:end].tail(WIN)
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def main():
    rows = []
    for seed in range(3):
        by_year = rolling(seed)
        for cap in (2, 4):
            sel = sel_hist(by_year, cap)
            _, eq_u = measure(f"roll s{seed} cap{cap} unc", lev=2.50, sel=sel)
            bp = beta_path(eq_u.pct_change(), SPY, LOOK)
            row, _ = measure(f"roll s{seed} cap{cap} +Bcap", sel=sel,
                             expo2=beta_cap(bp, BCAP))
            rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
