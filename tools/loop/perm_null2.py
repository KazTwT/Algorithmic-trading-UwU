"""perm_null2.py -- bigger label-permutation null for the sector cap.

honest_audit.py ran 10 shuffles and got p(gap >= real) = 0.10 for cap3.
10 draws cannot resolve 0.05. This runs 40 shuffles for caps 3 and 4 and
records full-sample and half-sample stats, so the cap choice can be judged
on both the level and the stability of the edge.

Baseline is the uncapped book, which honest_audit2.py proved is bit-identical
to cap6 (52.96 / 1.200 / -38.70 / 2.122).
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import C, SPY, RET, beta_path, beta_cap, stats
from sector_lab import cluster_labels, capped_select
from lookahead_lab import build2

FIN = 0.025
LEV = 5.00
LOOK = 85
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
YEARS = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
N_SHUFFLE = 40


def annual_px(seed=0):
    px = C.pct_change()
    out = {}
    for y in YEARS:
        hist = px.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def sel_causal(by_year, cap):
    def sel(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        y = RET.index[j].year
        prior = [k for k in by_year if k <= y and by_year[k] is not None]
        if not prior:
            return capped_select({}, 10 ** 9)(C_, V, member, comp, sma200,
                                              dvol, atrp, pos, j, top_n)
        return capped_select(by_year[max(prior)], cap)(C_, V, member, comp,
                                                       sma200, dvol, atrp,
                                                       pos, j, top_n)
    return sel


def resid(ticker):
    px = V8.load_series(os.path.join(V8.TSMOM, f"{ticker}.csv"), C.index,
                        strict=True)
    r = px.pct_change()
    rs = SPY.pct_change()
    b = r.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (r - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def headline(sel, f_src, h_src, lev=LEV):
    r_u, _, _ = build2(lev=2.50, sel=sel, fin_spread=FIN)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, f_src).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, h_src).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
    r, eq, info = build2(lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    rr = r.dropna()
    h = len(rr) // 2
    s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
    return dict(cagr=round(s["cagr"] * 100, 2), sharpe=round(s["sharpe"], 3),
                maxdd=round(s["max_dd"] * 100, 2),
                gross=round(float(info["avg_gross"]), 3),
                h1_sharpe=round(s1["sharpe"], 3),
                h2_sharpe=round(s2["sharpe"], 3),
                h1_cagr=round(s1["cagr"] * 100, 2),
                h2_cagr=round(s2["cagr"] * 100, 2))


def main():
    t0 = time.time()
    by = annual_px(0)
    f_src, h_src = resid("QQQ"), resid("HYG")
    out = {"n_shuffle": N_SHUFFLE, "caps": {}}

    real = {}
    for cap in (3, 4):
        real[cap] = headline(sel_causal(by, cap), f_src, h_src)
        print(f"  real cap{cap} {real[cap]}", flush=True)
    out["real"] = {str(k): v for k, v in real.items()}

    rng = np.random.default_rng(2024)
    draws = {3: [], 4: []}
    for k in range(N_SHUFFLE):
        perm = {}
        for y in YEARS:
            lab = by[y]
            if lab is None:
                perm[y] = None
                continue
            keys = list(lab.keys())
            vals = np.array([lab[t] for t in keys])
            rng.shuffle(vals)
            perm[y] = dict(zip(keys, vals))
        for cap in (3, 4):
            row = headline(sel_causal(perm, cap), f_src, h_src)
            draws[cap].append(row)
        print(f"  shuffle {k + 1:>2}/{N_SHUFFLE}  cap3 {draws[3][-1]['cagr']:>6} "
              f"cap4 {draws[4][-1]['cagr']:>6}   ({time.time() - t0:.0f}s)",
              flush=True)

    for cap in (3, 4):
        c = np.array([d["cagr"] for d in draws[cap]])
        s = np.array([d["sharpe"] for d in draws[cap]])
        h2 = np.array([d["h2_sharpe"] for d in draws[cap]])
        gap = real[cap]["cagr"] - 52.96
        null_gap = c - 52.96
        p = float((null_gap >= gap).mean())
        out["caps"][str(cap)] = dict(
            real=real[cap], gap=round(gap, 2),
            null_mean=round(float(c.mean()), 2),
            null_sd=round(float(c.std(ddof=1)), 2),
            null_min=round(float(c.min()), 2),
            null_max=round(float(c.max()), 2),
            null_p10=round(float(np.percentile(c, 10)), 2),
            null_p90=round(float(np.percentile(c, 90)), 2),
            p_value=round(p, 3),
            n_beat=int((null_gap >= gap).sum()),
            null_sharpe_mean=round(float(s.mean()), 3),
            null_h2_mean=round(float(h2.mean()), 3),
            draws=[d["cagr"] for d in draws[cap]])
        print(f"\n  cap{cap}: real {real[cap]['cagr']} vs null mean "
              f"{c.mean():.2f} (sd {c.std(ddof=1):.2f}), "
              f"p = {p:.3f}, {int((null_gap >= gap).sum())}/{N_SHUFFLE} beat it",
              flush=True)

    out["secs"] = round(time.time() - t0, 1)
    with open(os.path.join("results", "perm_null2.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote results/perm_null2.json ({out['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
