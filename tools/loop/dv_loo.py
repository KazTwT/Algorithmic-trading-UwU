"""How much of the record is one year?

dv_split.py showed 2024 = +77.98% for the baseline while 2017-2021 averages
4.09% CAGR at 0.288 Sharpe. If one year carries the headline, every CAGR and
Sharpe quoted so far is a statement about 2024, not about a strategy.

Works on daily returns, not on the equity curve, so the window is unambiguous.
  1. leave-one-year-out CAGR (drop each year's returns, recompute the record)
  2. each year's share of total log return
  3. same for dv1e8 and dv1e8 at 2.0x, so the leverage story is checked too
"""
import os
import sys
import json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lever_lab as LL
import v8_trend as V8
import edge_hunt as EH
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "dv_loo.json")
YEARS = list(range(2017, 2026))
CONFIGS = (("base", 5e6, 1.0), ("dv1e8", 1e8, 1.0), ("dv1e8_2x", 1e8, 2.0))


def rets_of(ctx, comp, min_dv, lev):
    C, H, L, V, spy, member, S, votes = ctx
    old = V8.MIN_DOLLAR_VOL
    if min_dv is not None:
        V8.MIN_DOLLAR_VOL = min_dv
    try:
        rs = LL.regime_series("votes", C, member, S, votes)
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp,
                             S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"],
                             top_n=LL.TOP_N, max_name=V8.MAX_LEV / LL.TOP_N,
                             target_vol=LL.BASE_VOL, rebal=5,
                             regime_series=rs, weight_fn=None)
    finally:
        V8.MIN_DOLLAR_VOL = old
    r = V8.sample_returns(eq)
    if lev != 1.0:
        r = lev * r
    return r


def cagr(r):
    if len(r) < 2:
        return float("nan")
    return float((1.0 + r).prod() ** (252.0 / len(r)) - 1.0)


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))

    out = {}
    for tag, fl, lev in CONFIGS:
        r = rets_of(ctx, base, fl, lev)
        full = cagr(r)
        yr, share, loo = {}, {}, {}
        tot_log = float(np.log1p(r).sum())
        for y in YEARS:
            m = (r.index.year == y)
            if m.sum() < 20:
                continue
            seg = r[m]
            yr[y] = float((1.0 + seg).prod() - 1.0)
            share[y] = float(np.log1p(seg).sum() / tot_log)
            loo[y] = cagr(r[~m])

        out[tag] = dict(cagr=full, years=yr, share=share, loo=loo)
        print("\n%s  full CAGR = %.2f%%  (%d days)" % (tag, full * 100, len(r)),
              flush=True)
        print("  year   ret%    share of total log ret   CAGR if year dropped",
              flush=True)
        for y in YEARS:
            if y not in yr:
                continue
            print("  %d  %7.2f%%   %7.1f%%                %7.2f%%"
                  % (y, yr[y] * 100, share[y] * 100, loo[y] * 100), flush=True)
        worst = min(loo, key=lambda k: loo[k])
        print("  worst leave-one-out: drop %d -> %.2f%% (headline %.2f%%, "
              "cost %.2fpp)" % (worst, loo[worst] * 100, full * 100,
                                (full - loo[worst]) * 100), flush=True)

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("\nwrote %s" % OUT, flush=True)


if __name__ == "__main__":
    main()
