"""V9d -- corrected overlay: use only the half of the signal that works.

V9c showed the SUE effect splits by liquidity:
  liquid names   +6.81bps over 20 sessions (t=+2.04)  <- normal PEAD, tradeable
  mid            -13.80bps (t=-4.43)                  <- inverted, not tradeable
  illiquid       -13.74bps (t=-4.13)                  <- inverted, not tradeable

So the V9 overlay failed because it was dominated by the inverted illiquid half.
This version applies the bonus ONLY to names in the top liquidity tercile, and
only as a positive tilt (no short tilt), added to the V8 composite.

Writes results/v9d_liquid.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import v9_surprise as V9

OUT = os.path.join(V8.ROOT, "results", "v9d_liquid.json")


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
    shy = V8.load_series(os.path.join(V8.TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = V8.load_membership(C.index, C.columns)

    eps = V9.load_eps()
    sue = V9.build_sue(eps)

    bonus = V9.build_bonus(sue, C, spy, C.index)

    # liquidity gate: top tercile of trailing 60d dollar volume
    dvol = (C * V).rolling(60).mean()
    q = dvol.rank(axis=1, pct=True)
    liquid = q >= (2.0 / 3.0)

    out = {"runs": []}
    for universe, mem in (("fixed", None), ("screened", member)):
        for mode in ("pos_only", "both"):
            b = bonus.where(liquid, 0.0)
            if mode == "pos_only":
                b = b.clip(lower=0.0)
            for w in (0.0, 0.5, 1.0, 2.0):
                eq, info = V9.run_with_bonus(C, H, L, V, spy, rf, mem, b,
                                             w_bonus=w, top_n=10, max_name=0.10)
                m = V8.metrics(eq, f"{universe}|{mode}|w{w}")
                m.update(info)
                m.update(universe=universe, mode=mode, w_bonus=w)
                out["runs"].append(m)
                print(f"{universe:9s} {mode:9s} w={w:4.1f}  "
                      f"cagr={m.get('cagr',0)*100:6.2f}% sh={m.get('sharpe',0):5.2f} "
                      f"dd={m.get('max_dd',0)*100:6.1f}%")

    if spy is not None:
        out["spy"] = V8.metrics(spy, "SPY")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
