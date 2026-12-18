"""V9c -- robustness of the INVERTED SUE effect found at h=20.

The SUE-sign spread at 20 sessions was -8.09bps (t=-4.35): names that just
reported a bad quarter OUTPERFORM names that just reported a good one. That is
post-earnings drift running backwards. Before believing it, check:

  1. stability across sub-periods (2017-2020 vs 2021-2025)
  2. liquidity dependence (is it only in names we cannot trade?)
  3. whether it survives a realistic cost of 5bps round trip
  4. whether it is just the extreme-negative tail (disaster bounce)

Writes results/v9_robust.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import v9_surprise as V9
import v9_info as I

OUT = os.path.join(V8.ROOT, "results", "v9_robust.json")
H = 20


def spread(sig, fwd, mask=None):
    f = fwd
    if mask is not None:
        f = f.where(mask)
    pos = f.where(sig > 0).stack().dropna()
    neg = f.where(sig < 0).stack().dropna()
    if len(pos) < 200 or len(neg) < 200:
        return None
    mp, mn = pos.mean(), neg.mean()
    se = np.sqrt(pos.var(ddof=1) / len(pos) + neg.var(ddof=1) / len(neg))
    return dict(n_pos=int(len(pos)), n_neg=int(len(neg)),
                pos_bps=float(mp * 1e4), neg_bps=float(mn * 1e4),
                spread_bps=float((mp - mn) * 1e4),
                t=float((mp - mn) / se) if se > 0 else 0.0)


def main():
    C, Hh, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)

    eps = V9.load_eps()
    sue = V9.build_sue(eps)
    dates = C.index
    fwd = I.fwd_rel(C, spy, H)
    sig = I.leg_matrix(sue, C, spy, dates, "sue")

    out = {}

    # 1. sub-periods
    print("SUB-PERIODS (h=20, SUE sign)")
    out["periods"] = {}
    for lo, hi in (("2017-01-01", "2020-12-31"), ("2021-01-01", "2026-12-31")):
        m = pd.DataFrame(True, index=dates, columns=C.columns)
        m.loc[(dates < lo) | (dates > hi), :] = False
        d = spread(sig, fwd, m)
        out["periods"][f"{lo[:4]}-{hi[:4]}"] = d
        if d:
            print(f"  {lo[:4]}-{hi[:4]}  spread={d['spread_bps']:7.2f}bps  t={d['t']:6.2f}")

    # 2. liquidity terciles by trailing 60d dollar volume
    dvol = (C * V8.load_panel()[3]).rolling(60).mean()
    print("\nLIQUIDITY TERCILES (h=20, SUE sign)")
    out["liquidity"] = {}
    q = dvol.rank(axis=1, pct=True)
    for name, lo, hi in (("illiquid", 0.0, 1/3), ("mid", 1/3, 2/3), ("liquid", 2/3, 1.01)):
        m = (q >= lo) & (q < hi)
        d = spread(sig, fwd, m)
        out["liquidity"][name] = d
        if d:
            print(f"  {name:9s} spread={d['spread_bps']:7.2f}bps  t={d['t']:6.2f}")

    # 3. exclude the extreme-negative tail (|SUE| > 3)
    print("\nEXCLUDING EXTREME SUE (|SUE|>3 dropped)")
    out["no_extremes"] = {}
    for t, g in sue.groupby("ticker", sort=False):
        pass
    # rebuild a mask of "moderate" filings
    moderate = pd.DataFrame(False, index=dates, columns=C.columns)
    idx = dates.values
    for t, g in sue.groupby("ticker", sort=False):
        if t not in C.columns:
            continue
        for _, r in g.iterrows():
            if abs(r["sue"]) > 3.0:
                continue
            j1 = int(np.searchsorted(idx, np.datetime64(r["filed"]), side="left"))
            if j1 >= len(idx):
                continue
            moderate.iloc[j1:min(j1 + V9.FRESH, len(idx)), moderate.columns.get_loc(t)] = True
    d = spread(sig, fwd, moderate)
    out["no_extremes"]["moderate"] = d
    if d:
        print(f"  moderate  spread={d['spread_bps']:7.2f}bps  t={d['t']:6.2f}")

    # 4. net of costs: 20-session hold, 5bps round trip
    print("\nNET OF COST (5bps round trip, 20-session hold)")
    base = out["periods"].get("2017-2020") or {}
    d = spread(sig, fwd)
    if d:
        net = d["spread_bps"] - 5.0
        out["net"] = dict(gross_bps=d["spread_bps"], cost_bps=5.0, net_bps=net,
                          annualised_pct=float(net * 1e-4 * 252 / H * 100))
        print(f"  gross={d['spread_bps']:.2f}bps  net={net:.2f}bps  "
              f"~{net*1e-4*252/H*100:.2f}%/yr if held continuously")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
