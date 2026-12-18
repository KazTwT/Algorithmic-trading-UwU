"""Round 7: robustness on the beta-cap winners - halves and leave-one-year-out.

The lookback sweep peaked around 85 (Sharpe 1.344) but the drawdown drifts up
with it. Before quoting anything, check the winners are not a single-period
artifact: split the realised path in half, then drop each calendar year in turn.

This is a robustness check on the realised path, not a lever test, so working on
the return series is legitimate here.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap, stats
from sharpe_lab3 import build2

OUT = os.path.join("results", "sharpe_lab7.json")


def line(tag, r):
    s = stats(r)
    return (f"{tag:<26} cagr {s['cagr'] * 100:>7.2f} sh {s['sharpe']:>6.3f} "
            f"dd {s['max_dd'] * 100:>7.2f}")


def robustness(name, r):
    out = {"name": name, "full": stats(r)}
    n = len(r)
    h = n // 2
    out["h1"] = stats(r.iloc[:h])
    out["h2"] = stats(r.iloc[h:])

    loo = {}
    for yr, idx in r.groupby(r.index.year).groups.items():
        keep = r.drop(index=idx)
        loo[int(yr)] = stats(keep)
    out["loo"] = loo

    print(line(name, r))
    print("  " + line("  h1", r.iloc[:h]))
    print("  " + line("  h2", r.iloc[h:]))
    lo = min(v["cagr"] for v in loo.values())
    hi = max(v["cagr"] for v in loo.values())
    sh_lo = min(v["sharpe"] for v in loo.values())
    print(f"  LOO cagr {lo * 100:.2f} .. {hi * 100:.2f}   min Sharpe {sh_lo:.3f}")
    return out


def main():
    rows = []

    base, eq_base, _i = build2(lev=2.50)
    r = eq_base.pct_change()
    b = {k: beta_path(r, SPY, k) for k in (60, 70, 85)}

    cands = [
        ("baseline 2.50x uncapped", dict(lev=2.50)),
        ("look70 Bcap1.75 lev3.00", dict(lev=3.00, expo2=beta_cap(b[70], 1.75))),
        ("look85 Bcap1.75 lev3.00", dict(lev=3.00, expo2=beta_cap(b[85], 1.75))),
        ("look60 Bcap1.25 lev3.50", dict(lev=3.50, expo2=beta_cap(b[60], 1.25))),
    ]

    for name, kw in cands:
        rr, _eq, _info = build2(**kw)
        rows.append(robustness(name, rr))

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2, default=float)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
