"""Portfolio-construction tests at fixed vol target.

Why this is the right thing to test now:

The engine sets gross so that the REALIZED vol of the actual book hits 32%.
That means portfolio vol is the binding constraint, not individual vol. If you
hold six names that are less correlated with each other, the book's realized
vol falls, the engine levers up to get back to 32%, and CAGR rises with no
increase in risk. This is the one lever that is mathematically guaranteed to
work if the correlation structure cooperates.

Signal work is exhausted: residual momentum, vol-scaled momentum and 252d
tstat all lost to the baseline (best alternative 29.21%/0.98 vs 31.82%/1.04).

Variants, all else identical to the champion (top6, lev125, vol32, weekly):
  select=top      baseline, top 6 by composite
  select=lowcorr  take top POOL by composite, greedily keep the 6 least
                  correlated with each other
  select=lowbeta  take top POOL, keep the 6 with lowest market beta
  weight=equal    baseline
  weight=invvol   inverse 60d vol
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "portfolio_construction.json")
SPLITS = [("full", None, None),
          ("2017_2020", "2017-01-01", "2020-12-31"),
          ("2021_2025", "2021-01-01", None)]


def run_pc(C, H, L, V, spy, rf, member, comp, top_n=6, pool=12,
           select="top", weight="equal", corr_win=120,
           target_vol=0.32, lag=1, cost_bps=V8.COST_BPS, start=V8.START):
    S = V8.build_signals(C, H, L, V)
    sma200 = S["sma200"]
    dvol, atrp, ret = S["dollar_vol"], S["atr_pct"], S["ret"]
    retf = ret.fillna(0.0)
    max_name = 1.25 / top_n

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))

    pos, cash = {}, 1.0
    equity = np.ones(n)
    turnover_total, n_rebal = 0.0, 0
    gross_hist, held_hist = [], []

    for i in range(n):
        if i > 0 and cash > 0 and rf is not None:
            r = rf.iat[i]
            if np.isfinite(r):
                cash *= (1.0 + r)
        if i > 0:
            for t in list(pos):
                pos[t] *= (1.0 + retf.iat[i, C.columns.get_loc(t)])
        pv = cash + sum(pos.values())
        equity[i] = pv

        if i < max(V8.WARMUP, i0) or i % V8.REBAL != 0:
            continue
        j = i - lag
        if j < V8.WARMUP:
            continue

        gross = 1.0
        if spy_sma is not None:
            s_now, s_ma = spy.iat[j], spy_sma.iat[j]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = 0.5

        row = comp.iloc[j]
        elig = row.notna() & (C.iloc[j] > sma200.iloc[j]) & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
        elig &= atrp.iloc[j].notna() & (atrp.iloc[j] > 0)
        if member is not None:
            elig &= member.iloc[j]

        cand = row[elig].sort_values(ascending=False)
        if len(cand) == 0:
            continue

        # ---- selection ----
        if select == "top":
            keep = [t for t in pos if t in cand.index[:V8.RANK_BUFFER]]
            new = [t for t in cand.index[:top_n] if t not in keep]
            picks = (keep + new)[:top_n]
        else:
            cand_pool = list(cand.index[:pool])
            if len(cand_pool) <= top_n:
                picks = cand_pool
            elif select == "lowcorr":
                look = retf.iloc[max(0, j - corr_win):j][cand_pool]
                cm = look.corr()
                picks = [cand_pool[0]]
                while len(picks) < top_n:
                    best, best_c = None, np.inf
                    for t in cand_pool:
                        if t in picks:
                            continue
                        c = float(cm.loc[t, picks].mean())
                        if np.isfinite(c) and c < best_c:
                            best, best_c = t, c
                    if best is None:
                        break
                    picks.append(best)
            elif select == "lowbeta":
                look = retf.iloc[max(0, j - corr_win):j]
                mkt = look.mean(axis=1)
                vm = float(mkt.var())
                betas = {}
                for t in cand_pool:
                    s = look[t]
                    betas[t] = float(s.cov(mkt) / vm) if vm > 0 else 1.0
                picks = sorted(cand_pool, key=lambda t: betas.get(t, 1.0))[:top_n]
            else:
                picks = cand_pool[:top_n]

        if not picks:
            continue

        # ---- weighting ----
        if weight == "equal":
            w = pd.Series(1.0 / len(picks), index=picks)
        else:
            look = retf.iloc[max(0, j - 60):j][picks]
            iv = 1.0 / look.std().replace(0, np.nan)
            iv = iv.fillna(iv.mean())
            w = iv / iv.sum()

        look = retf.iloc[max(0, j - 60):j][picks]
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, V8.MAX_LEV))
        gross = min(gross, V8.MAX_LEV)

        w = (w * gross).clip(upper=max_name)
        if w.sum() > 0:
            w = w / w.sum() * min(w.sum(), V8.MAX_LEV)

        target = {t: pv * float(w[t]) for t in w.index}
        traded = set(target) | set(pos)
        traded_notional = sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in traded)
        cost = traded_notional * cost_bps / 1e4
        turnover_total += traded_notional / max(pv, 1e-9)
        n_rebal += 1
        gross_hist.append(float(w.sum()))
        held_hist.append(len(picks))

        pos = target
        cash = pv - sum(pos.values()) - cost

    eq = pd.Series(equity, index=dates)
    return eq, dict(turnover_per_rebal=turnover_total / max(n_rebal, 1),
                    avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                    rebalances=n_rebal)


def slice_metrics(eq, label, a, b):
    s = eq
    if a is not None:
        s = s[s.index >= pd.Timestamp(a)]
    if b is not None:
        s = s[s.index <= pd.Timestamp(b)]
    if len(s) < 60:
        return {"sharpe": float("nan"), "cagr": float("nan"), "max_dd": float("nan")}
    m = V8.metrics(s, label)
    return {"sharpe": m.get("sharpe", float("nan")),
            "cagr": m.get("cagr", float("nan")),
            "max_dd": m.get("max_dd", float("nan"))}


VARIANTS = [
    ("base_top6_equal",      dict(select="top",     weight="equal")),
    ("top6_invvol",          dict(select="top",     weight="invvol")),
    ("lowcorr_pool12",       dict(select="lowcorr", weight="equal", pool=12)),
    ("lowcorr_pool12_invvol", dict(select="lowcorr", weight="invvol", pool=12)),
    ("lowcorr_pool20",       dict(select="lowcorr", weight="equal", pool=20)),
    ("lowbeta_pool12",       dict(select="lowbeta", weight="equal", pool=12)),
    ("lowcorr_pool12_w60",   dict(select="lowcorr", weight="equal", pool=12, corr_win=60)),
    ("lowcorr_pool12_w252",  dict(select="lowcorr", weight="equal", pool=12, corr_win=252)),
]


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.REFS, "spy.csv"), C.index)
    rf = V8.load_series(os.path.join(V8.REFS, "rf.csv"), C.index)
    member = V8.load_membership(C.index, C.columns)

    S = V8.build_signals(C, H, L, V)
    comp = S["comp"]

    out = {"runs": []}
    for name, kw in VARIANTS:
        eq, info = run_pc(C, H, L, V, spy, rf, member, comp, **kw)
        row = {"label": name, "avg_gross": info.get("avg_gross"),
               "turnover": info.get("turnover_per_rebal")}
        for sl, s0, s1 in SPLITS:
            row[sl] = slice_metrics(eq, f"{name}|{sl}", s0, s1)
        out["runs"].append(row)
        f = row["full"]
        print(f"{name:24s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% gross={info['avg_gross']:.2f} "
              f"| 17-20 {row['2017_2020']['sharpe']:5.2f} 21-25 {row['2021_2025']['sharpe']:5.2f}")

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
