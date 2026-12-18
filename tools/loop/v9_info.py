"""V9b -- does the earnings-surprise signal carry ANY forward information?

No portfolio construction. For every (date, ticker) where the bonus is nonzero,
measure the forward relative return vs SPY at 1/5/20/60 sessions, split by the
sign of the bonus. If +1 names do not beat -1 names, the signal is dead.

Also decomposes the two legs (SUE alone, reaction alone) so we know which half
fails.

Writes results/v9_info.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import v9_surprise as V9

OUT = os.path.join(V8.ROOT, "results", "v9_info.json")
HORIZONS = (1, 5, 20, 60)


def fwd_rel(C, spy, h):
    """Forward h-session return of each name minus SPY, aligned to date t."""
    r = C.pct_change()
    rs = spy.pct_change()
    fwd = (C.shift(-h) / C - 1.0)
    fs = (spy.shift(-h) / spy - 1.0)
    return fwd.sub(fs, axis=0)


def leg_matrix(sue, C, spy, dates, kind):
    """kind='sue' -> sign of SUE only; 'react' -> sign of reaction only."""
    m = pd.DataFrame(0.0, index=dates, columns=C.columns)
    idx = dates.values
    for t, g in sue.groupby("ticker", sort=False):
        if t not in C.columns:
            continue
        px = C[t]
        for _, r in g.iterrows():
            filed = r["filed"]
            j0 = int(np.searchsorted(idx, np.datetime64(filed), side="left")) - 1
            j1 = int(np.searchsorted(idx, np.datetime64(filed), side="left"))
            if j0 < 1 or j1 >= len(idx):
                continue
            if kind == "sue":
                v = 1.0 if r["sue"] > 0 else -1.0
            else:
                p0, p1 = px.iat[j0], px.iat[j1]
                s0, s1 = spy.iat[j0], spy.iat[j1]
                if not all(np.isfinite(x) and x > 0 for x in (p0, p1, s0, s1)):
                    continue
                react = (p1 / p0 - 1.0) - (s1 / s0 - 1.0)
                v = 1.0 if react > 0 else -1.0
            lo, hi = j1, min(j1 + V9.FRESH, len(idx))
            m.iloc[lo:hi, m.columns.get_loc(t)] = v
    return m


def bucket_stats(sig, fwd, label):
    """Mean forward relative return for sig=+1 vs sig=-1, per horizon."""
    res = {}
    for h in HORIZONS:
        f = fwd[h]
        pos = f.where(sig > 0).stack()
        neg = f.where(sig < 0).stack()
        pos, neg = pos.dropna(), neg.dropna()
        if len(pos) < 100 or len(neg) < 100:
            continue
        mp, mn = pos.mean(), neg.mean()
        # Welch t on the spread
        se = np.sqrt(pos.var(ddof=1) / len(pos) + neg.var(ddof=1) / len(neg))
        res[h] = dict(n_pos=int(len(pos)), n_neg=int(len(neg)),
                      mean_pos_bps=float(mp * 1e4), mean_neg_bps=float(mn * 1e4),
                      spread_bps=float((mp - mn) * 1e4),
                      t=float((mp - mn) / se) if se > 0 else 0.0)
    print(f"\n{label}")
    for h, d in res.items():
        print(f"  h={h:3d}  +1={d['mean_pos_bps']:7.2f}bps  -1={d['mean_neg_bps']:7.2f}bps"
              f"  spread={d['spread_bps']:7.2f}bps  t={d['t']:6.2f}"
              f"  n={d['n_pos']}/{d['n_neg']}")
    return res


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)

    eps = V9.load_eps()
    sue = V9.build_sue(eps)
    dates = C.index

    fwd = {h: fwd_rel(C, spy, h) for h in HORIZONS}

    out = {}
    bonus = V9.build_bonus(sue, C, spy, dates)
    out["combined"] = bucket_stats(bonus, fwd, "COMBINED (SUE>0 & react>0 vs SUE<0 & react<0)")

    s = leg_matrix(sue, C, spy, dates, "sue")
    out["sue_only"] = bucket_stats(s, fwd, "SUE SIGN ONLY")

    r = leg_matrix(sue, C, spy, dates, "react")
    out["react_only"] = bucket_stats(r, fwd, "ANNOUNCEMENT REACTION SIGN ONLY")

    # how often do the two legs agree?
    both = (s != 0) & (r != 0)
    agree = float(((s == r) & both).sum().sum() / max(both.sum().sum(), 1))
    out["leg_agreement"] = agree
    print(f"\nleg agreement = {agree:.3f}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
