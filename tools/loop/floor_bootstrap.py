"""Last principled knob: the bear-market exposure floor. Then bootstrap the winner.

The 2017-2021 drag is the problem: the delivered config scores 0.694 there and
1.05 in 2022-2025. The regime overlay is gross = floor + (1-floor)*votes, with
floor=0.5, so in a confirmed downtrend the book still holds half exposure. If the
drag is bear-market damage, a lower floor should fix it. If it is not, the floor
will do nothing and the honest answer is that 0.92 is the ceiling.

Then a stationary block bootstrap on the best config, because a point estimate
from a 9-year sample is not a Sharpe.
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


def block_bootstrap(r, n_boot=2000, block=20, seed=7):
    """Stationary block bootstrap of the Sharpe ratio."""
    x = np.asarray(r, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    rng = np.random.default_rng(seed)
    out = np.empty(n_boot)
    n_blocks = int(np.ceil(n / block))
    for b in range(n_boot):
        starts = rng.integers(0, n - block, n_blocks)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()[:n]
        s = x[idx]
        sd = s.std()
        out[b] = s.mean() / sd * np.sqrt(252) if sd > 0 else 0.0
    return out


def main():
    args, votes = EF.load_inputs()

    print("=== bear-market exposure floor (n=7 invATR rebal=10) ===")
    floors = {}
    for floor in (0.0, 0.2, 0.35, 0.5, 0.65, 0.8):
        regime = floor + (1.0 - floor) * votes
        eq, info = EH.engine(*args, top_n=7, max_name=V8.MAX_LEV / 7,
                             target_vol=0.50, regime_series=regime,
                             weight_fn=inv_atr, rebal=10)
        m = V8.metrics(eq, "floor%.2f" % floor)
        tr = V8.metrics(eq.loc[:SPLIT], "tr")
        te = V8.metrics(eq.loc[SPLIT:], "te")
        floors[floor] = dict(cagr=m["cagr"], sharpe=m["sharpe"],
                             max_dd=m["max_dd"], vol=m["vol"],
                             train_sharpe=tr["sharpe"], test_sharpe=te["sharpe"])
        print("floor %.2f  cagr %6.2f%%  sh %5.3f  dd %6.2f%%  | tr %5.3f  te %5.3f"
              % (floor, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                 tr["sharpe"], te["sharpe"]))

    best_floor = max(floors, key=lambda f: floors[f]["sharpe"])
    print("\nbest floor by Sharpe: %.2f (sh %.3f)"
          % (best_floor, floors[best_floor]["sharpe"]))

    # bootstrap the delivered baseline and the best candidate
    print("\n=== block bootstrap (2000 resamples, 20-day blocks) ===")
    out = {"floors": {str(k): v for k, v in floors.items()},
           "best_floor": best_floor}

    for label, kw in (
        ("baseline n6 eq r5 floor0.5",
         dict(top_n=6, max_name=V8.MAX_LEV / 6, target_vol=0.50,
              regime_series=0.5 + 0.5 * votes, weight_fn=None, rebal=5)),
        ("candidate n7 invATR r10 floor%.2f" % best_floor,
         dict(top_n=7, max_name=V8.MAX_LEV / 7, target_vol=0.50,
              regime_series=best_floor + (1.0 - best_floor) * votes,
              weight_fn=inv_atr, rebal=10)),
    ):
        eq, info = EH.engine(*args, **kw)
        r = V8.sample_returns(eq)
        m = V8.metrics(eq, label)
        bs = block_bootstrap(r)
        lo, hi = np.percentile(bs, [2.5, 97.5])
        p_ge1 = float((bs >= 1.0).mean())
        print("%-34s sh %.3f  CI [%.3f, %.3f]  P(sh>=1) %.2f"
              % (label, m["sharpe"], lo, hi, p_ge1))
        out[label] = dict(sharpe=m["sharpe"], cagr=m["cagr"],
                          max_dd=m["max_dd"], vol=m["vol"],
                          ci_lo=float(lo), ci_hi=float(hi), p_ge_1=p_ge1)

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "floor_bootstrap.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
