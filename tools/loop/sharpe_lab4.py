"""Round 4: the beta cap is a re-lever, and MAX_LEV is its ceiling.

Round 3 killed the per-name-cap explanation: max_name 0.4167 / 0.50 / 0.60 / 0.75
all give the identical 44.85% book, so the per-name cap never binds. The real
mechanism is the vol-target feedback loop in edge_hunt.py:128 -

    gross = min(gross * expo2(j), V8.MAX_LEV)

Capping beta lowers realised vol, so target_vol/rv rises, so gross rises, and it
is clipped at MAX_LEV. At 2.50x the clip bites (avg gross 1.68); at 3.00x it
does not (avg gross 2.01). MAX_LEV is therefore a live lever, not a dead one.

Round 3 also found the beta lookback matters a lot: look 15 -> 44.85/1.285,
look 30 -> 45.40/1.288/-30.74, look 60 -> 48.92/1.320/-31.84. Slower is better.

This round sweeps the ceiling and the lookback together.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sharpe_lab as SL
from sharpe_lab import SPY, beta_path, beta_cap
from sharpe_lab3 import measure2

OUT = os.path.join("results", "sharpe_lab4.json")


def main():
    rows = []

    base, eq_base = measure2("2.50x uncapped")
    rows.append(base)
    r = eq_base.pct_change()
    b = {k: beta_path(r, SPY, k) for k in (60, 90, 120)}

    # --- ceiling sweep at the best lookback so far
    for lev in (2.50, 3.00, 3.50, 4.00):
        row, _ = measure2(f"look60 Bcap2.0 lev{lev:.2f}", lev=lev,
                          expo2=beta_cap(b[60], 2.0))
        rows.append(row)

    # --- lookback sweep at the ceiling that looked best
    for k in (90, 120):
        row, _ = measure2(f"look{k} Bcap2.0 lev3.00", lev=3.00,
                          expo2=beta_cap(b[k], 2.0))
        rows.append(row)

    # --- cap level at look60 / lev3.00
    for cap in (1.75, 2.25, 2.50):
        row, _ = measure2(f"look60 Bcap{cap:.2f} lev3.00", lev=3.00,
                          expo2=beta_cap(b[60], cap))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
