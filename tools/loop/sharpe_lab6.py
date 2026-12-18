"""Round 6: refine the beta lookback, then hand the winner to a robustness check.

Round 5 headline: look75 Bcap1.75 lev3.00 = 57.38% / 1.339 / -35.03% / surv 87.0%.
That beats the old 51.25% / 1.233 / -39.15% on all three axes.

The lookback curve so far: 15 -> 1.285, 30 -> 1.288, 60 -> 1.319, 75 -> 1.339,
90 -> 1.329, 120 -> 1.273. There is a hump somewhere in 60-90. This round walks
it finely, and checks whether the cap/ceiling pair around the winner is stable.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from sharpe_lab3 import measure2

OUT = os.path.join("results", "sharpe_lab6.json")


def main():
    rows = []

    base, eq_base = measure2("2.50x uncapped")
    rows.append(base)
    r = eq_base.pct_change()
    b = {k: beta_path(r, SPY, k) for k in (65, 70, 75, 80, 85)}

    for k in (65, 70, 75, 80, 85):
        row, _ = measure2(f"look{k} Bcap1.75 lev3.00", lev=3.00,
                          expo2=beta_cap(b[k], 1.75))
        rows.append(row)

    # --- neighbours of the winner
    row, _ = measure2("look75 Bcap1.50 lev3.50", lev=3.50,
                      expo2=beta_cap(b[75], 1.50))
    rows.append(row)
    row, _ = measure2("look75 Bcap2.00 lev3.00", lev=3.00,
                      expo2=beta_cap(b[75], 2.00))
    rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
