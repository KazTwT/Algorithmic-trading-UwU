"""Fair comparison: average each config over rebalance phase.

rebal is not a real parameter -- the surface is a sawtooth (spread 0.253) driven
by which calendar days the rebalances land on. So any single rebal value is one
draw from that noise. Comparing config A at r5 against config B at r10 compares
two different draws, which is not a comparison at all.

Instead: for each config, sweep rebal 5..16 and report the mean. That averages
out the phase luck and leaves the part of the difference that is real.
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
REBALS = range(5, 17)

CONFIGS = [
    ("n6 eq      (baseline)", 6, None),
    ("n7 eq", 7, None),
    ("n7 invATR (candidate)", 7, inv_atr),
    ("n6 invATR", 6, inv_atr),
]


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    out = {}
    print("mean over rebal 5..16 (phase-averaged)\n")
    print("%-24s %6s %6s %6s %7s %7s %7s"
          % ("config", "mean", "med", "min", "cagr", "dd", "tr/te"))
    for label, n, wf in CONFIGS:
        sh, cagr, dd, tr, te = [], [], [], [], []
        for rebal in REBALS:
            eq, _ = EH.engine(*args, top_n=n, max_name=V8.MAX_LEV / n,
                              target_vol=0.50, regime_series=regime,
                              weight_fn=wf, rebal=rebal, vol_look=60)
            m = V8.metrics(eq, "x")
            sh.append(m["sharpe"])
            cagr.append(m["cagr"])
            dd.append(m["max_dd"])
            tr.append(V8.metrics(eq.loc[:SPLIT], "tr")["sharpe"])
            te.append(V8.metrics(eq.loc[SPLIT:], "te")["sharpe"])
        sh = np.array(sh)
        out[label] = dict(mean=float(sh.mean()), median=float(np.median(sh)),
                          min=float(sh.min()), max=float(sh.max()),
                          std=float(sh.std()),
                          cagr=float(np.mean(cagr)),
                          max_dd=float(np.mean(dd)),
                          train=float(np.mean(tr)), test=float(np.mean(te)))
        print("%-24s %6.3f %6.3f %6.3f %6.2f%% %6.2f%% %5.3f/%5.3f"
              % (label, sh.mean(), np.median(sh), sh.min(),
                 np.mean(cagr) * 100, np.mean(dd) * 100,
                 np.mean(tr), np.mean(te)))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "phase_averaged.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote", path)


if __name__ == "__main__":
    main()
