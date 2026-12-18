r"""
How much starting capital does the tuition plan actually need?

The leverage table says the best survival is ~46% at 1.6x from $100k. That is a
capital problem, not a leverage problem: the plan asks $400k of tuition out of
$100k. This sweeps starting capital at the two best leverage levels so the
answer is "you need $X", not "it doesn't work".

Output: results/capital_needed.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from leverage_10y import simulate

CAPS = [100_000, 150_000, 200_000, 250_000, 300_000, 400_000]
LEVS = [1.0, 1.4, 1.6]
N_BOOT = 2000


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes
    eq, _ = EH.engine(*args, top_n=6, max_name=V8.MAX_LEV / 6,
                      target_vol=0.50, regime_series=regime, rebal=5)
    base = eq.pct_change().dropna().values

    print("P(all 8 x $50k tuition paid) by starting capital")
    print("%10s" % "capital" + "".join("%9s" % f"x{L}" for L in LEVS))
    rows = []
    for c in CAPS:
        line = "%10.0f" % c
        for L in LEVS:
            r = simulate(base, L, capital=float(c), n_boot=N_BOOT)
            rows.append(dict(capital=c, lev=L, survival=r["survival"],
                             ruin=r["ruin"], median_final=r["median_final"]))
            line += "%8.1f%%" % (r["survival"] * 100)
        print(line)

    p = os.path.join(V8.ROOT, "results", "capital_needed.json")
    with open(p, "w") as f:
        json.dump(rows, f, indent=1)
    print("\nwrote", p)


if __name__ == "__main__":
    main()
