"""Round 5: the cap x ceiling grid, and beta *targeting* instead of capping.

Round 4 result that matters: look60 Bcap1.75 lev3.00 = 54.49% / 1.315 / -33.96%
/ surv 85.8%, which beats the old 51.25% / 1.233 / -39.15% on all three axes.
Sharpe is now ~1.32 flat from 2.50x to 3.50x, up from 1.233.

Two things left to try:
  1. tighter cap at a higher ceiling - the cap and the ceiling trade off, so walk
     the diagonal instead of the axes.
  2. beta *targeting* - the cap only ever scales down (min(1, cap/beta)). A
     target also scales UP on low-beta days, which the vol-target loop then
     clips at MAX_LEV. That is a different lever and it has never been tested.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from sharpe_lab3 import measure2

OUT = os.path.join("results", "sharpe_lab5.json")


def beta_target(b, tgt, lo=0.2, hi=3.0):
    """Scale exposure toward a constant book beta, both up and down."""
    arr = b.to_numpy(dtype=float)

    def f(j, eq):
        x = arr[j] if 0 <= j < len(arr) else np.nan
        if not np.isfinite(x) or x <= 1e-6:
            return 1.0
        return float(np.clip(tgt / x, lo, hi))

    return f


def main():
    rows = []

    base, eq_base = measure2("2.50x uncapped")
    rows.append(base)
    r = eq_base.pct_change()
    b60 = beta_path(r, SPY, 60)
    b75 = beta_path(r, SPY, 75)

    # --- diagonal: tighter cap, higher ceiling
    for lev, cap in ((3.00, 1.25), (3.00, 1.50),
                     (3.50, 1.25), (3.50, 1.50), (3.50, 1.75),
                     (4.00, 1.25), (4.00, 1.50), (4.00, 1.75)):
        row, _ = measure2(f"look60 Bcap{cap:.2f} lev{lev:.2f}", lev=lev,
                          expo2=beta_cap(b60, cap))
        rows.append(row)

    # --- lookback 75 at the current best point
    row, _ = measure2("look75 Bcap1.75 lev3.00", lev=3.00,
                      expo2=beta_cap(b75, 1.75))
    rows.append(row)

    # --- beta targeting (scales up as well as down)
    for lev, tgt in ((3.00, 1.5), (3.00, 2.0), (4.00, 1.5)):
        row, _ = measure2(f"look60 Btgt{tgt:.1f} lev{lev:.2f}", lev=lev,
                          expo2=beta_target(b60, tgt))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
