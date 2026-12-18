"""Can the strategy protect itself?

The bad years are 2018 (-19.05%) and 2021 (-13.35%) on the baseline, and they
are what caps Sharpe. Every regime tested so far reads the market (SPY SMA200,
vote counts). None reads the strategy's own equity curve.

A self-trend guard is causal: at each close, if the strategy's own equity is
below its own N-day moving average, cut gross. It uses no future information and
no market data, so it cannot leak. This tests whether the strategy's own
drawdowns are persistent enough to be worth stepping aside from.

Grid: MA length x off-level, applied to daily returns of base / dv1e8 / dv1e8@2x.
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lever_lab as LL
import v8_trend as V8
import edge_hunt as EH
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "dd_guard.json")
CONFIGS = (("base", 5e6, 1.0), ("dv1e8", 1e8, 1.0), ("dv1e8_2x", 1e8, 2.0))
MAS = (50, 100, 150, 200)
OFFS = (0.0, 0.25, 0.5)
N_BOOT = 3000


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


def guard(r, ma, off):
    """Causal self-trend overlay. Signal at t uses equity through t-1."""
    eq = (1.0 + r).cumprod()
    sig = (eq > eq.rolling(ma).mean()).astype(float)
    sig = sig.shift(1).fillna(1.0)          # decide today on yesterday's close
    mult = off + (1.0 - off) * sig
    return r * mult


def stats(r, label):
    eq = (1.0 + r).cumprod()
    n = len(r)
    cagr = float(eq.iloc[-1] ** (252.0 / n) - 1.0)
    vol = float(r.std() * np.sqrt(252))
    sharpe = float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0
    dd = float((eq / eq.cummax() - 1.0).min())
    surv = LL.survival(r, n_boot=N_BOOT)[0]
    return dict(label=label, cagr=cagr, vol=vol, sharpe=sharpe, max_dd=dd,
                survival=surv)


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))

    out = {}
    for tag, fl, lev in CONFIGS:
        r = rets_of(ctx, base, fl, lev)
        rows = [stats(r, "raw")]
        for ma in MAS:
            for off in OFFS:
                rows.append(stats(guard(r, ma, off), "ma%d_off%.2f" % (ma, off)))
        out[tag] = rows
        print("\n%s" % tag, flush=True)
        print("  %-14s %7s %7s %7s %7s %7s"
              % ("variant", "cagr", "vol", "sharpe", "maxdd", "surv"), flush=True)
        for x in rows:
            print("  %-14s %6.2f%% %6.1f%% %7.3f %6.2f%% %6.1f%%"
                  % (x["label"], x["cagr"] * 100, x["vol"] * 100, x["sharpe"],
                     x["max_dd"] * 100, x["survival"] * 100), flush=True)
        best = max(rows, key=lambda x: x["sharpe"])
        print("  best sharpe: %s %.3f (raw %.3f, delta %+.3f)"
              % (best["label"], best["sharpe"], rows[0]["sharpe"],
                 best["sharpe"] - rows[0]["sharpe"]), flush=True)

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("\nwrote %s" % OUT, flush=True)


if __name__ == "__main__":
    main()
