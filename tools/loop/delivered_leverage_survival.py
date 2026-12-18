"""Leverage on the delivered config, scored by tuition survival.

Survival is driven by growth rate, not by Sharpe. The invATR variant has a better
Sharpe and a smaller drawdown but a lower CAGR, and it therefore pays the tuition
less often (11.4% vs 23.9%). So the delivered n6 eq r5 config is the better base
for this goal, and the question is how much leverage to put on it.

Reports survival, drawdown and the median final balance across leverage levels.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    eq, _ = EH.engine(*args, top_n=6, max_name=V8.MAX_LEV / 6,
                      target_vol=0.50, regime_series=regime, rebal=5)
    base = eq.pct_change().dropna()

    print("delivered n6 eq r5, leverage sweep")
    print("%5s %7s %8s %8s %8s %9s %10s"
          % ("lev", "sharpe", "cagr", "maxdd", "vol", "survival", "med final"))

    rows = []
    for L in (1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.5):
        r = base * L
        m = V8.metrics((1.0 + r).cumprod(), "x")
        s, med, p10 = survival(r.values)
        rows.append(dict(lev=L, sharpe=m["sharpe"], cagr=m["cagr"],
                         max_dd=m["max_dd"], vol=m["vol"],
                         survival=float(s), median_final=med, p10_final=p10))
        print("%5.1f %7.3f %7.2f%% %7.2f%% %7.2f%% %8.1f%% %10.0f"
              % (L, m["sharpe"], m["cagr"] * 100, m["max_dd"] * 100,
                 m["vol"] * 100, s * 100, med))

    best = max(rows, key=lambda x: x["survival"])
    print("\nbest survival: x%.1f -> %.1f%% (cagr %.2f%%, dd %.2f%%)"
          % (best["lev"], best["survival"] * 100, best["cagr"] * 100,
             best["max_dd"] * 100))

    path = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                        "results", "delivered_leverage_survival.json")
    with open(path, "w") as f:
        json.dump(rows, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
