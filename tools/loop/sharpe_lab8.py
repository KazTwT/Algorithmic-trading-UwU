"""Round 8: walk the frontier at the 51% CAGR target, minimising drawdown.

Robustness (round 7) says the beta cap is real: look70 Bcap1.75 lev3.00 gives
56.61/1.334/-33.23 with h2 Sharpe 1.137 vs the baseline's 1.068, and LOO CAGR
46.27..67.16. Not a single-period artifact.

Now the specific ask: hold ~51% CAGR and push maxDD as low as it goes. The
cap/ceiling pair trades off, so sweep the diagonal at the two best lookbacks.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from sharpe_lab3 import measure2

OUT = os.path.join("results", "sharpe_lab8.json")


def main():
    rows = []

    base, eq_base = measure2("2.50x uncapped")
    rows.append(base)
    r = eq_base.pct_change()
    b = {k: beta_path(r, SPY, k) for k in (70, 85)}

    for k in (70, 85):
        for cap in (1.25, 1.40, 1.50, 1.60):
            row, _ = measure2(f"look{k} Bcap{cap:.2f} lev3.50", lev=3.50,
                              expo2=beta_cap(b[k], cap))
            rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
