"""Does momentum select anything, or is the long-only book just beta?

ls_lab showed the dollar-neutral spread has ~zero Sharpe while long-only has
0.683. That is consistent with two very different worlds:

  (a) momentum has real selection alpha, but the short leg is unprofitable
      because losers rally; or
  (b) momentum has no alpha at all and the long-only book is simply beta,
      with the short leg subtracting the same beta.

The control that separates them is the equal-weight eligible universe. If
long-only momentum does not beat the universe average, there is no selection
alpha and every construction axis is dead on arrival.

Also decomposes the two legs and tests momentum restricted to low-beta names.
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
                   "results", "alpha_control.json")


def stats(r, label):
    r = pd.Series(r).dropna()
    if len(r) < 30:
        return {"label": label, "n": int(len(r))}
    eq = (1.0 + r).cumprod()
    yrs = len(r) / ANN
    return {"label": label,
            "cagr": round(float(eq.iloc[-1] ** (1.0 / yrs) - 1.0), 5),
            "vol": round(float(r.std() * np.sqrt(ANN)), 5),
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(ANN)), 4),
            "max_dd": round(float((eq / eq.cummax() - 1.0).min()), 5),
            "n": int(len(r))}


def run_sel(pick, ret, member, dvol, atrp, C, V, dates, i0, cost_bps=V8.COST_BPS):
    """pick(j, elig_index) -> list of names to hold equal-weight."""
    n = len(dates)
    daily = np.zeros(n)
    held = np.zeros(n, dtype=bool)
    cur, turn, nreb = [], 0.0, 0
    for i in range(i0, n):
        if (i - i0) % V8.REBAL == 0 and i > 0:
            j = i - 1
            elig = (dvol.iloc[j] > V8.MIN_DOLLAR_VOL) & (atrp.iloc[j] > 0) \
                   & (V.iloc[j] > 0) & (C.iloc[j] > 0)
            if member is not None:
                elig &= member.iloc[j]
            new = pick(j, elig)
            if new:
                turn += len(set(new) ^ set(cur)) / (2.0 * max(len(new), 1))
                nreb += 1
                cur = new
        if cur:
            r = ret.iloc[i][cur].to_numpy(dtype=float)
            if np.isfinite(r).any():
                daily[i] = np.nanmean(r)
                held[i] = True
    s = pd.Series(daily, index=dates)[held]
    if nreb and len(s):
        s = s - (turn * cost_bps / 1e4) / len(s)
    return s


def main():
    (C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret), _ = EF.load_inputs()
    dates = C.index
    i0 = int(np.searchsorted(dates.values, np.datetime64(V8.START)))
    out = {"start": str(dates[i0].date()), "end": str(dates[-1].date())}

    # rolling 252d beta vs SPY, lagged one day so it is tradeable.
    # `spy` is a price level, so it must be differenced before it can be
    # correlated with returns; the old cov path silently returned zeros and
    # made every low-beta filter a no-op.
    spy_ret = spy.pct_change(fill_method=None)
    corr = ret.rolling(252).corr(spy_ret)
    beta = (corr * ret.rolling(252).std()).div(spy_ret.rolling(252).std(), axis=0).shift(1)

    def top_by(score, k):
        def pick(j, elig):
            row = score.iloc[j]
            e = elig & row.notna()
            r = row[e].sort_values(ascending=False).index
            return list(r[:k])
        return pick

    def bottom_by(score, k):
        def pick(j, elig):
            row = score.iloc[j]
            e = elig & row.notna()
            r = row[e].sort_values(ascending=False).index
            return list(r[-k:])
        return pick

    def universe(j, elig):
        return list(comp.columns[elig & comp.iloc[j].notna()])

    def lowbeta_mom(j, elig):
        row = comp.iloc[j]
        b = beta.iloc[j]
        e = elig & row.notna() & b.notna() & (b < 1.0)
        r = row[e].sort_values(ascending=False).index
        return list(r[:EF.TOP_N])

    def highbeta_mom(j, elig):
        row = comp.iloc[j]
        b = beta.iloc[j]
        e = elig & row.notna() & b.notna() & (b > 1.5)
        r = row[e].sort_values(ascending=False).index
        return list(r[:EF.TOP_N])

    tests = [
        ("universe_ew", universe),
        ("mom_top6", top_by(comp, EF.TOP_N)),
        ("mom_top20", top_by(comp, 20)),
        ("mom_bottom6", bottom_by(comp, EF.TOP_N)),
        ("mom_bottom20", bottom_by(comp, 20)),
        ("mom_lowbeta", lowbeta_mom),
        ("mom_highbeta", highbeta_mom),
    ]
    series = {}
    for name, fn in tests:
        s = run_sel(fn, ret, member, dvol, atrp, C, V, dates, i0)
        series[name] = s
        out[name] = stats(s, name)

    spy_r = spy.pct_change().reindex(dates).loc[dates[i0]:]
    out["spy_bh"] = stats(spy_r, "SPY buy-and-hold")

    # excess over the universe average: the actual selection alpha
    for name in ("mom_top6", "mom_top20", "mom_lowbeta", "mom_highbeta"):
        a, b = series[name].align(series["universe_ew"], join="inner")
        out[name + "_excess"] = stats(a - b, name + " minus universe EW")

    out["corr_top6_vs_univ"] = round(float(series["mom_top6"].corr(series["universe_ew"])), 4)
    out["beta_top6"] = round(float(series["mom_top6"].cov(series["universe_ew"])
                                  / series["universe_ew"].var()), 3)

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    for k, v in out.items():
        if isinstance(v, dict):
            print("%-22s cagr=%7.2f%% sharpe=%6.3f dd=%7.2f%% vol=%6.2f%%"
                  % (k, 100 * v.get("cagr", 0), v.get("sharpe", 0),
                     100 * v.get("max_dd", 0), 100 * v.get("vol", 0)))
        else:
            print("%-22s %s" % (k, v))


if __name__ == "__main__":
    main()
