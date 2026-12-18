"""Regime alignment: is SPY the right index for this book?

The delivered config sizes gross off an ensemble of SPY-vs-SMA votes. But the
book is an equal-weight top-6 of mid/small caps drawn from the dated
membership. SPY is cap-weighted and dominated by mega caps, so its trend can
disagree with the trend of the actual opportunity set. This tests three
better-aligned regime inputs on the identical engine and universe:

  spy   - delivered baseline (cap-weight SPY, SMA ensemble)
  ew    - equal-weight index of the covered universe, SMA ensemble
  br    - breadth: share of members above their own SMA, ensemble over lengths
  mix   - average of the spy and ew vote paths (signal ensembling)

All use gross = 0.5 + 0.5 * votes, top_n=6, target_vol=0.50, MAX_LEV/6 caps.

Writes results/regime_align.json
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import edge_hunt as EH
import ens_final as EF
from honest_ladder import survival

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "regime_align.json")
ALL8 = EF.ALL8
MIN_NAMES = 30


def ew_index(C, ret, member):
    """Point-in-time equal-weight index of the covered universe."""
    live = ret.where(member & ret.notna())
    n = live.notna().sum(axis=1)
    r = live.mean(axis=1).where(n >= MIN_NAMES)
    return (1.0 + r.fillna(0.0)).cumprod(), n


def breadth(C, member):
    """Share of members trading above their own SMA, per lookback."""
    out = {}
    for n in ALL8:
        above = (C > C.rolling(n).mean()).where(member)
        out[n] = above.mean(axis=1)
    return pd.DataFrame(out)


def votes_from(level, lengths=ALL8):
    v = None
    for n in lengths:
        ma = level.rolling(n).mean()
        s = (level > ma).astype(float).where(ma.notna())
        v = s if v is None else v + s
    return v / float(len(lengths))


def run(args, votes, label):
    eq, info = EH.engine(*args, top_n=EF.TOP_N, max_name=V8.MAX_LEV / EF.TOP_N,
                         target_vol=0.50, regime_series=0.5 + 0.5 * votes)
    r = V8.sample_returns(eq)
    success, median, p10 = survival(r)
    m = V8.metrics(eq, label)
    return dict(label=label, cagr=m["cagr"], sharpe=m["sharpe"], max_dd=m["max_dd"],
                vol=m["vol"], avg_gross=info["avg_gross"], peak_lev=info["peak_lev"],
                survival=success, median_final=median, p10_final=p10,
                n_returns=len(r), rebalances=info["rebalances"])


def main():
    args, v_spy = EF.load_inputs()
    C, ret, member = args[0], args[11], args[6]

    ew, n_live = ew_index(C, ret, member)
    br = breadth(C, member)
    v_ew = votes_from(ew)
    v_br = sum((br[n] > 0.5).astype(float) for n in ALL8) / float(len(ALL8))
    v_mix = (v_spy + v_ew) / 2.0

    paths = {"spy": v_spy, "ew": v_ew, "br": v_br, "mix": v_mix}
    rows = []
    print("%-5s %7s %6s %7s %6s %7s %7s %8s" % (
        "sig", "cagr", "sharpe", "maxdd", "vol", "gross", "surv", "med_fin"))
    for label, v in paths.items():
        r = run(args, v, label)
        rows.append(r)
        print("%-5s %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%% %6.1f%% %8.0f" % (
            label, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100, r["vol"] * 100,
            r["avg_gross"] * 100, r["survival"] * 100, r["median_final"]))

    corr = pd.DataFrame(paths).corr()
    print("\nvote-path correlation")
    print(corr.round(3).to_string())
    print("\nmean live names: %.0f  min: %.0f" % (n_live.mean(), n_live.min()))

    with open(OUT, "w") as f:
        json.dump(dict(rows=rows, corr=corr.round(4).to_dict(),
                       mean_live_names=float(n_live.mean())), f, indent=1)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
