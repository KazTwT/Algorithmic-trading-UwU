"""Does a better regime SIGNAL beat the 8-SMA SPY vote?

The regime floor 0.0 was the first cleanly monotonic lever in the project: it
improved CAGR, Sharpe, DD, vol and survival all at once. That says the regime
multiplier is doing real work, so the next question is whether the thing being
voted on can be improved, not just its floor.

Everything else is held at the current best config: tstat-only composite,
cap2 selection, dv1e8 liquidity floor, gross pinned at 2.00x, floor 0.0 (fully
flat when the vote is zero). Only the regime signal changes.

Variants
  base8      the live signal: mean over SPY vs SMA 100..300
  fast10     base8 plus SMA 20 and 50 (faster reaction)
  fast4      SPY vs SMA 20/50/100/200 only
  slow6      SPY vs SMA 150..300 only (slower, fewer whipsaws)
  breadth    mean over 17 ETFs of (ETF > its own SMA200)
  mix        0.5*base8 + 0.5*breadth
  mix_fast   0.5*fast10 + 0.5*breadth
  strict     min(base8, breadth) - both must agree before risking capital
"""
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEV = 2.00
N_BOOT = 500
ETFS = ["DBC", "EEM", "EFA", "EWJ", "GLD", "HYG", "IEF", "IWM", "LQD",
        "MDY", "QQQ", "SHY", "SLV", "SPY", "TLT", "UUP", "VNQ"]


def sma_votes(spy, windows):
    vs = []
    for n in windows:
        ma = spy.rolling(n).mean()
        vs.append((spy > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def etf_breadth(C):
    vs = []
    for t in ETFS:
        p = os.path.join(V8.TSMOM, t + ".csv")
        if not os.path.exists(p):
            continue
        s = V8.load_series(p, C.index, strict=True)
        ma = s.rolling(200).mean()
        vs.append((s > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def main():
    args, _ = EF.load_inputs()
    C, H, L, V = args[0], args[1], args[2], args[3]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, H, L, V, member)["components"]

    base8 = sma_votes(spy, [100, 125, 150, 175, 200, 225, 250, 300])
    fast10 = sma_votes(spy, [20, 50, 100, 125, 150, 175, 200, 225, 250, 300])
    fast4 = sma_votes(spy, [20, 50, 100, 200])
    slow6 = sma_votes(spy, [150, 175, 200, 225, 250, 300])
    breadth = etf_breadth(C)

    variants = {
        "base8": base8,
        "fast10": fast10,
        "fast4": fast4,
        "slow6": slow6,
        "breadth": breadth,
        "mix": 0.5 * base8 + 0.5 * breadth,
        "mix_fast": 0.5 * fast10 + 0.5 * breadth,
        "strict": pd.concat([base8, breadth], axis=1).min(axis=1),
    }

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    out = {"floor": FLOOR, "cap": CAP, "weights": list(W), "lev": LEV,
           "n_boot": N_BOOT, "variants": {}}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV
        a = list(args)
        a[7] = make_comp(comps, W)
        for name, sig in variants.items():
            g = sig.fillna(0.0)
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            r = V8.sample_returns(eq)
            m = V8.metrics(eq, name)
            surv = survival(r, n_boot=N_BOOT)[0]
            out["variants"][name] = dict(
                cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                max_dd=m["max_dd"], survival=surv, avg_gross=info["avg_gross"],
                mean_vote=float(g.loc[V8.START:V8.END].mean()))
            print("  %-9s cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                  "surv=%5.1f%% gross=%.2f vote=%.2f"
                  % (name, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     m["vol"] * 100, surv * 100, info["avg_gross"],
                     out["variants"][name]["mean_vote"]), flush=True)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "regime_signal.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
