"""Separate turnover cost from vol-target feedback in the dispersion overlay.

disp_engine2 showed the engine overlay (38.98%) sits 18.4pp below the
return-series overlay (57.39%) on the identical signal. Two candidate causes:
  (a) real turnover cost of liquidating and re-entering at 2.50x gross
  (b) feedback: the overlay changes the equity path, which changes the
      target_vol=0.99 gross scaling, which changes the book

Run the engine overlay with V8.COST_BPS = 0. If it jumps back to ~57%, the gap
is pure cost. If it stays near 39%, the gap is feedback/path, and no cheaper
implementation will recover it.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

LEV = 2.50
Q = 0.90
MIN_OBS = 252


def disp_hit(ret, member):
    d20 = ret.rolling(20).sum()
    mask = member.reindex(index=d20.index, columns=d20.columns)
    mask = mask.fillna(False).astype(bool)
    disp = d20.where(mask).std(axis=1)
    z = (disp - disp.rolling(252).mean()) / disp.rolling(252).std()
    thr = z.expanding(min_periods=MIN_OBS).quantile(Q)
    return (z > thr).fillna(False)


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)
    hit = disp_hit(args[11], member)
    mult = np.where(hit.values, 0.0, 1.0)

    def run(expo, cost):
        bl, bd, bs, bc = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names, V8.COST_BPS
        try:
            V8.MIN_DOLLAR_VOL = FLOOR
            V8.select_names = capped_select(labels, CAP)
            V8.MAX_LEV = LEV
            V8.COST_BPS = cost
            a = list(args)
            a[7] = make_comp(comps, W)
            eq, _ = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                              target_vol=0.99, regime_series=g, expo=expo)
            return V8.sample_returns(eq)
        finally:
            V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names, V8.COST_BPS = bl, bd, bs, bc

    base = run(None, V8.COST_BPS)
    rows = [("baseline", base)]
    for cost in (0.0, V8.COST_BPS):
        rows.append(("overlay cost=%.1fbp" % cost, run(lambda j: mult[j], cost)))

    for name, r in rows:
        s = stats(r)
        h = len(r) // 2
        h1, h2 = stats(r.iloc[:h]), stats(r.iloc[h:])
        print("%-20s %6.2f%% %6.3f %7.2f%% | h1 %5.2f%%/%5.3f h2 %5.2f%%/%5.3f"
              % (name, 100 * s["cagr"], s["sharpe"], 100 * s["max_dd"],
                 100 * h1["cagr"], h1["sharpe"], 100 * h2["cagr"], h2["sharpe"]))


if __name__ == "__main__":
    main()
