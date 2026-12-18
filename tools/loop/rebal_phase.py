"""Is rebal=10 a plateau or a phase artifact?

The rebal sweep came out jagged (r6 .68, r7 .83, r8 .78, r10 .92, r12 .66,
r15 .85). A real parameter effect is smooth in the parameter; a sawtooth means
the result depends on which calendar days the rebalances happen to land on.
Fill in r9/r11/r13/r14 to tell the two apart.
"""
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


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    print("n=7 invATR vl60, every rebal 5..16")
    sh = {}
    for rebal in range(5, 17):
        eq, _ = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                          target_vol=0.50, regime_series=regime,
                          weight_fn=inv_atr, rebal=rebal, vol_look=60)
        m = V8.metrics(eq, "r%d" % rebal)
        sh[rebal] = m["sharpe"]
        print("  r%-2d sh %.3f  cagr %6.2f%%  dd %7.2f%%"
              % (rebal, m["sharpe"], m["cagr"] * 100, m["max_dd"] * 100))

    vals = np.array(list(sh.values()))
    print("\nmean %.3f  median %.3f  min %.3f  max %.3f  spread %.3f"
          % (vals.mean(), np.median(vals), vals.min(), vals.max(),
             vals.max() - vals.min()))

    # Neighbourhood test: a real effect survives averaging over adjacent values.
    print("\n3-point rolling mean (smooths calendar phase):")
    ks = sorted(sh)
    for i in range(1, len(ks) - 1):
        w = np.mean([sh[ks[i - 1]], sh[ks[i]], sh[ks[i + 1]]])
        print("  r%-2d %.3f" % (ks[i], w))


if __name__ == "__main__":
    main()
