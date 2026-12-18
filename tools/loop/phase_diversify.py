"""Rebalance-phase diversification.

The rebal sweep is a sawtooth (0.663..0.916, spread 0.253) driven by which
calendar days rebalances land on. That is a source of *idiosyncratic* noise, and
idiosyncratic noise can be diversified.

Idea: run K sleeves of the same strategy at different rebalance periods and hold
them together. Each sleeve has the same expected edge but a different phase, so
the phase noise should partly cancel. If the combined Sharpe exceeds the average
sleeve Sharpe, the diversification is real. If it only reaches the average, the
sawtooth is not diversifiable and the honest number stands at ~0.81.

Also reports the leverage frontier at the honest Sharpe, since that is the only
remaining way to raise the return rate.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from concentration_lab import inv_atr

SPLIT = pd.Timestamp("2022-01-01")
REBALS = list(range(5, 17))


def stats(r):
    eq = (1.0 + r).cumprod()
    m = V8.metrics(eq, "x")
    tr = V8.metrics((1.0 + r.loc[:SPLIT]).cumprod(), "tr")
    te = V8.metrics((1.0 + r.loc[SPLIT:]).cumprod(), "te")
    return m, tr, te


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    rets = {}
    for r in REBALS:
        eq, _ = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                          target_vol=0.50, regime_series=regime,
                          weight_fn=inv_atr, rebal=r, vol_look=60)
        rets[r] = eq.pct_change().dropna()
    df = pd.DataFrame(rets).dropna()
    print("sleeves %d, days %d" % (df.shape[1], df.shape[0]))

    singles = [stats(df[c])[0]["sharpe"] for c in df.columns]
    print("single-sleeve Sharpe: mean %.3f  min %.3f  max %.3f"
          % (np.mean(singles), np.min(singles), np.max(singles)))

    corr = df.corr().values
    off = corr[np.triu_indices_from(corr, 1)]
    print("sleeve correlation: mean %.3f  min %.3f  max %.3f"
          % (off.mean(), off.min(), off.max()))

    print("\ncombined sleeves (equal weight)")
    print("%5s %7s %7s %8s %8s %7s %7s"
          % ("K", "sharpe", "cagr", "maxdd", "vol", "train", "test"))
    combos = {}
    for K in (1, 2, 3, 4, 6, 8, 12):
        # spread the chosen sleeves evenly across the phase range
        idx = np.linspace(0, len(df.columns) - 1, K).round().astype(int)
        cols = [df.columns[i] for i in sorted(set(idx))]
        r = df[cols].mean(axis=1)
        m, tr, te = stats(r)
        combos[K] = dict(sharpe=m["sharpe"], cagr=m["cagr"],
                         max_dd=m["max_dd"], vol=m["vol"],
                         train=tr["sharpe"], test=te["sharpe"],
                         sleeves=[int(c) for c in cols])
        print("%5d %7.3f %6.2f%% %7.2f%% %7.2f%% %7.3f %7.3f"
              % (K, m["sharpe"], m["cagr"] * 100, m["max_dd"] * 100,
                 m["vol"] * 100, tr["sharpe"], te["sharpe"]))

    # Leverage frontier at the honest (phase-averaged) Sharpe.
    print("\nleverage frontier at phase-averaged Sharpe 0.809")
    base = df.mean(axis=1)
    m0, _, _ = stats(base)
    print("unlevered: cagr %.2f%%  dd %.2f%%  vol %.2f%%"
          % (m0["cagr"] * 100, m0["max_dd"] * 100, m0["vol"] * 100))
    print("%5s %8s %8s %8s" % ("lev", "cagr", "maxdd", "vol"))
    frontier = []
    for L in (1.0, 1.2, 1.4, 1.6, 1.8, 2.0):
        m, _, _ = stats(base * L)
        frontier.append(dict(lev=L, cagr=m["cagr"], max_dd=m["max_dd"],
                             vol=m["vol"], sharpe=m["sharpe"]))
        print("%5.1f %7.2f%% %7.2f%% %7.2f%%"
              % (L, m["cagr"] * 100, m["max_dd"] * 100, m["vol"] * 100))

    out = dict(single_mean=float(np.mean(singles)),
               single_min=float(np.min(singles)),
               single_max=float(np.max(singles)),
               corr_mean=float(off.mean()),
               combos={str(k): v for k, v in combos.items()},
               frontier=frontier)
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "phase_diversify.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote", path)


if __name__ == "__main__":
    main()
