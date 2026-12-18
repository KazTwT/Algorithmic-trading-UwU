"""What does 'more money' actually buy?

The only lever that raises the return rate is leverage, and it costs drawdown
proportionally. This converts that trade into the number that matters: the
fraction of bootstrap paths that pay all 8 semesters of tuition.

Uses the phase-averaged portfolio (mean of the 12 rebalance sleeves) so the
result is not a single lucky phase, and the honest_ladder.survival() machinery
so it is comparable to the previously reported 41.7% at baseline.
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
from concentration_lab import inv_atr
from honest_ladder import survival

SPLIT = pd.Timestamp("2022-01-01")
REBALS = list(range(5, 17))


def stats(r):
    eq = (1.0 + r).cumprod()
    return V8.metrics(eq, "x")


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    # Phase-averaged portfolio: equal weight across all 12 rebalance sleeves.
    rets = {}
    for r in REBALS:
        eq, _ = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                          target_vol=0.50, regime_series=regime,
                          weight_fn=inv_atr, rebal=r, vol_look=60)
        rets[r] = eq.pct_change().dropna()
    base = pd.DataFrame(rets).dropna().mean(axis=1)

    # Delivered baseline for reference.
    eq0, _ = EH.engine(*args, top_n=6, max_name=V8.MAX_LEV / 6,
                       target_vol=0.50, regime_series=regime, rebal=5)
    base0 = eq0.pct_change().dropna()

    print("survival = fraction of bootstrap paths paying all 8 x $50k")
    print("%-22s %7s %8s %8s %8s %8s %9s"
          % ("config", "sharpe", "cagr", "maxdd", "vol", "survival", "med final"))

    rows = []
    for label, r in (("delivered n6 eq r5", base0),
                     ("phase-avg n7 invATR", base)):
        m = stats(r)
        s, med, p10 = survival(r.values)
        rows.append(dict(label=label, lev=1.0, sharpe=m["sharpe"],
                         cagr=m["cagr"], max_dd=m["max_dd"], vol=m["vol"],
                         survival=float(s), median_final=med, p10_final=p10))
        print("%-22s %7.3f %7.2f%% %7.2f%% %7.2f%% %7.1f%% %9.0f"
              % (label, m["sharpe"], m["cagr"] * 100, m["max_dd"] * 100,
                 m["vol"] * 100, s * 100, med))

    print()
    for L in (1.2, 1.4, 1.6, 1.8, 2.0):
        r = base * L
        m = stats(r)
        s, med, p10 = survival(r.values)
        rows.append(dict(label="phase-avg x%.1f" % L, lev=L,
                         sharpe=m["sharpe"], cagr=m["cagr"],
                         max_dd=m["max_dd"], vol=m["vol"],
                         survival=float(s), median_final=med, p10_final=p10))
        print("%-22s %7.3f %7.2f%% %7.2f%% %7.2f%% %7.1f%% %9.0f"
              % ("phase-avg x%.1f" % L, m["sharpe"], m["cagr"] * 100,
                 m["max_dd"] * 100, m["vol"] * 100, s * 100, med))

    path = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                        "results", "leverage_survival.json")
    with open(path, "w") as f:
        json.dump(rows, f, indent=2)
    print("\nwrote", path)


if __name__ == "__main__":
    main()
