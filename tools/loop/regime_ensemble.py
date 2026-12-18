"""
The sma_len surface is a smooth WAVE, not noise: 100 1.075, 125 1.062,
150 1.112, 175 1.090, 200 1.045, 225 1.063, 250 1.092, 300 1.053 -- and the
identical shape appears at vol32. Amplitude +-0.035 Sharpe, period ~100 days.

A wave with period ~100 in the parameter means the whole effect is driven by the
handful of dates where SPY crosses its average. Picking sma=150 is picking the
luckiest crossing dates in-sample. The honest fix is not to pick a peak but to
average the regime signal over many lengths, which removes the dependence on any
single crossing date entirely.

Tests: ensemble gross = 0.5 + 0.5 * mean(SPY > SMA_n over n in set), for several
sets, vs the single-length wave. If the ensemble lands near the top of the wave
it is a real, non-fitted improvement; if it lands at the mean (~1.074) then the
honest expectation is 1.07 and 200 was simply an unlucky draw.

Output: results/regime_ensemble.json
"""
import os
import sys
import json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import make_comp
import edge_hunt as EH

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "regime_ensemble.json")
BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
SETS = {
    "single150": [150],
    "single200": [200],
    "single250": [250],
    "ens2_150_250": [150, 250],
    "ens3_125_175_225": [125, 175, 225],
    "ens3_100_200_300": [100, 200, 300],
    "ens4_100_150_200_250": [100, 150, 200, 250],
    "ens5_100_150_200_250_300": [100, 150, 200, 250, 300],
    "ens8_all": [100, 125, 150, 175, 200, 225, 250, 300],
}


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    out = {"runs": []}
    print("%-26s %7s %6s %7s %6s %7s" % ("regime", "cagr", "sharpe", "maxdd", "vol", "gross"))
    for name, lens in SETS.items():
        votes = []
        for n in lens:
            ma = spy.rolling(n).mean()
            votes.append((spy > ma).astype(float).where(ma.notna()))
        v = sum(votes) / float(len(votes))
        g = 0.5 + 0.5 * v
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp, sma200, dvol, atrp, ret,
                             top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                             target_vol=0.50, regime_series=g)
        m = V8.metrics(eq, name)
        r = dict(name=name, lens=lens, cagr=round(m["cagr"], 4), sharpe=round(m["sharpe"], 4),
                 max_dd=round(m["max_dd"], 4), vol=round(m["vol"], 4),
                 avg_gross=round(info["avg_gross"], 4))
        out["runs"].append(r)
        print("%-26s %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%%" % (
            name, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
            m["vol"] * 100, info["avg_gross"] * 100))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
