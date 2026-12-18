"""Leverage frontier on the 1e8 liquidity floor.

The floor cut maxDD from -41.42% to -34.20% and lifted CAGR to 23.23%. If the
drawdown is genuinely smaller, more leverage is affordable than the old
frontier allowed. This pins gross at each level (vol target set out of reach)
and reports the ladder survival, which is the number the plan actually needs.
"""
import os
import sys
import json

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import lever_lab as LL
import honest_ladder as HL
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "dv_frontier.json")
LEVS = (1.25, 1.50, 1.75, 2.00, 2.50, 3.00)
N_BOOT = 3000


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))
    rs = LL.regime_series("votes", C, member, S, votes)

    base_lev = V8.MAX_LEV
    base_dv = V8.MIN_DOLLAR_VOL
    rows = []
    try:
        for lev in LEVS:
            V8.MAX_LEV = lev
            V8.MIN_DOLLAR_VOL = 1e8
            eq, info = LL.EH.engine(C, H, L, V, spy, None, member, base,
                                    S["sma200"], S["dollar_vol"], S["atr_pct"],
                                    S["ret"], top_n=LL.TOP_N,
                                    max_name=lev / LL.TOP_N,
                                    target_vol=10.0, rebal=5,
                                    regime_series=rs, weight_fn=None)
            m = V8.metrics(eq, "lev=%.2f" % lev)
            r = V8.sample_returns(eq)
            surv, med, p10 = HL.survival(r, n_boot=N_BOOT)
            row = dict(lev=lev, cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                       max_dd=m["max_dd"], survival=surv, median_final=med,
                       p10_final=p10, avg_gross=info["avg_gross"])
            rows.append(row)
            print("  lev=%.2f  cagr=%6.2f%%  sh=%.3f  dd=%7.2f%%  vol=%5.1f%%  "
                  "surv=%5.1f%%  med=$%s  p10=$%s"
                  % (lev, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     m["vol"] * 100, surv * 100, f"{med:,.0f}", f"{p10:,.0f}"),
                  flush=True)
    finally:
        V8.MAX_LEV = base_lev
        V8.MIN_DOLLAR_VOL = base_dv

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print("\nwrote %s" % OUT, flush=True)


if __name__ == "__main__":
    main()
