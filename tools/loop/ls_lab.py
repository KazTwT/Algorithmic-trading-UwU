"""Is there cross-sectional alpha, or only beta?

neutral_lab showed that stripping beta from the delivered book destroys it
(beta->0 gives -8.16% CAGR). But a post-hoc hedge is not a long-short book:
the short leg has its own returns, which a beta overlay does not capture.

This builds the actual dollar-neutral spread: long the top-N composite
momentum names, short the bottom-N, equal weight, identical eligibility
universe, same 5-day rebalance, same 2.5bp/side costs. If the spread has a
positive Sharpe the cross-section carries alpha and construction can rescue
the strategy. If it is flat or negative, the signal is a beta-timing device
and no amount of portfolio engineering will fix it.

Also tests short-term reversal as the negatively-correlated second alpha.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ens_final as EF
import v8_trend as V8

ANN = 252.0
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                   "results", "ls_lab.json")


def stats(r, label):
    r = pd.Series(r).dropna()
    if len(r) < 30:
        return {"label": label, "n": int(len(r))}
    eq = (1.0 + r).cumprod()
    yrs = len(r) / ANN
    cagr = eq.iloc[-1] ** (1.0 / yrs) - 1.0
    vol = r.std() * np.sqrt(ANN)
    sharpe = r.mean() / r.std() * np.sqrt(ANN) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1.0).min()
    return {"label": label, "cagr": round(float(cagr), 5),
            "vol": round(float(vol), 5), "sharpe": round(float(sharpe), 4),
            "max_dd": round(float(dd), 5), "n": int(len(r))}


def spread_series(score, ret, member, dvol, atrp, C, V, top_n, cost_bps, dates, i0,
                  long_only=False):
    """Daily spread return: long top_n by score, short bottom_n unless long_only."""
    n = len(dates)
    daily = np.zeros(n)
    held = np.zeros(n, dtype=bool)
    cur_l, cur_s = [], []
    turn = 0.0
    nreb = 0
    for i in range(i0, n):
        if (i - i0) % V8.REBAL == 0 and i > 0:
            j = i - 1
            row = score.iloc[j]
            elig = (row.notna() & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
                    & (atrp.iloc[j] > 0) & (V.iloc[j] > 0) & (C.iloc[j] > 0))
            if member is not None:
                elig &= member.iloc[j]
            ranked = row[elig].sort_values(ascending=False).index
            need = top_n if long_only else 2 * top_n
            if len(ranked) >= need:
                new_l = list(ranked[:top_n])
                new_s = [] if long_only else list(ranked[-top_n:])
                ch = len(set(new_l) ^ set(cur_l)) / (2.0 * top_n)
                if not long_only:
                    ch += len(set(new_s) ^ set(cur_s)) / (2.0 * top_n)
                turn += ch
                nreb += 1
                cur_l, cur_s = new_l, new_s
        if cur_l:
            rl = ret.iloc[i][cur_l].to_numpy(dtype=float)
            if np.isfinite(rl).any():
                daily[i] = np.nanmean(rl)
                if cur_s:
                    rs = ret.iloc[i][cur_s].to_numpy(dtype=float)
                    if np.isfinite(rs).any():
                        daily[i] -= np.nanmean(rs)
                held[i] = True
    s = pd.Series(daily, index=dates)[held]
    if nreb and len(s):
        s = s - (turn * cost_bps / 1e4) / len(s)
    return s, (turn / nreb if nreb else 0.0)


def main():
    (C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret), _ = EF.load_inputs()
    dates = C.index
    i0 = int(np.searchsorted(dates.values, np.datetime64(V8.START)))
    out = {"start": str(dates[i0].date()), "end": str(dates[-1].date())}

    # long-only reference on the same universe, no trend filter
    lo, _ = spread_series(comp, ret, member, dvol, atrp, C, V, EF.TOP_N,
                          V8.COST_BPS, dates, i0, long_only=True)
    out["long_only"] = stats(lo, "long-only top%d" % EF.TOP_N)

    for k in (6, 10, 20):
        ls, t = spread_series(comp, ret, member, dvol, atrp, C, V, k,
                              V8.COST_BPS, dates, i0)
        out["ls_mom_%d" % k] = stats(ls, "LS momentum top/bottom %d" % k)
        out["ls_mom_%d" % k]["turnover"] = round(float(t), 4)
        if k == EF.TOP_N:
            out["corr_ls_vs_lo"] = round(float(ls.corr(lo)), 4)

    # short-term reversal as a second alpha
    for look in (5, 21, 63):
        rev = -ret.rolling(look).sum()
        ls, t = spread_series(rev, ret, member, dvol, atrp, C, V, 10,
                              V8.COST_BPS, dates, i0)
        out["ls_rev_%d" % look] = stats(ls, "LS reversal %dd" % look)
        out["ls_rev_%d" % look]["turnover"] = round(float(t), 4)
        if look == 21:
            out["corr_rev_vs_mom"] = round(float(ls.corr(lo)), 4)

    # momentum + reversal blend, z-scored
    def z(df):
        return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, np.nan), axis=0)

    blend = z(comp) - z(ret.rolling(21).sum())
    ls, t = spread_series(blend, ret, member, dvol, atrp, C, V, 10,
                          V8.COST_BPS, dates, i0)
    out["ls_blend"] = stats(ls, "LS momentum - 21d reversal")
    out["ls_blend"]["turnover"] = round(float(t), 4)

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    for k, v in out.items():
        if isinstance(v, dict):
            print("%-14s cagr=%7.2f%% sharpe=%6.3f dd=%7.2f%% vol=%6.2f%%"
                  % (k, 100 * v.get("cagr", 0), v.get("sharpe", 0),
                     100 * v.get("max_dd", 0), 100 * v.get("vol", 0)))
        else:
            print("%-14s %s" % (k, v))


if __name__ == "__main__":
    main()
