"""Round 9: charge financing on the beta-cap winners.

Every beta-cap number so far ran with fin_spread=0.0, i.e. free leverage. At
~2x gross the book borrows ~1x, so a 5%/yr spread is a real cost. Addendum 5
measured it on the 2.00x book: -4.85pp CAGR, -0.109 Sharpe, -10.1pp survival.

Beta path is always taken from the 2.50x uncapped book (round-8 convention) so
the cap is a fixed signal, not a function of the config being tested.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap, stats
from sharpe_lab3 import measure2, build2

OUT = os.path.join("results", "sharpe_lab9.json")
FINS = (0.0, 0.03, 0.05, 0.06)


def halves(r):
    n = len(r) // 2
    a, b = stats(r.iloc[:n]), stats(r.iloc[n:])
    return (a["cagr"] * 100, a["sharpe"], b["cagr"] * 100, b["sharpe"])


def main():
    rows = []

    # beta source: the 2.50x uncapped book, same as round 8
    base, eq_base = measure2("2.50x uncapped fin0%", lev=2.50)
    rows.append(base)
    rb = eq_base.pct_change()
    B = {k: beta_path(rb, SPY, k) for k in (70, 85)}

    row, _ = measure2("2.50x uncapped fin5%", lev=2.50, fin_spread=0.05)
    rows.append(row)

    for tag, look in (("look70", 70), ("look85", 85)):
        for fin in FINS:
            row, _ = measure2(f"{tag} Bcap1.25 lev3.50 fin{fin:.0%}", lev=3.50,
                              expo2=beta_cap(B[look], 1.25), fin_spread=fin)
            rows.append(row)

    print("\nhalves at 5% financing")
    for tag, look in (("look70", 70), ("look85", 85)):
        r, eq, info = build2(lev=3.50, expo2=beta_cap(B[look], 1.25),
                             fin_spread=0.05)
        h1c, h1s, h2c, h2s = halves(r)
        print(f"  {tag} Bcap1.25 lev3.50 fin5%   h1 {h1c:6.2f}/{h1s:.3f}   "
              f"h2 {h2c:6.2f}/{h2s:.3f}")
        rows.append(dict(name=f"{tag} fin5% halves", h1_cagr=round(h1c, 2),
                         h1_sharpe=round(h1s, 3), h2_cagr=round(h2c, 2),
                         h2_sharpe=round(h2s, 3)))

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
