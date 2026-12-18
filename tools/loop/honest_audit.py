"""honest_audit.py -- are the cap3 tests honest?

Five checks, cheapest first:

 1. LABEL AVAILABILITY. `annual()` builds year-y labels from RET up to
    y-1-12-31 and returns None when there are <300 rows. RET starts
    2017-01-04, so 2017 and 2018 have no history. `sel_hist` then does
    `by_year.get(y) or by_year[max(by_year)]` -- i.e. it silently uses the
    2025 label set (built from 2017-2024 data) for 2017 and 2018. That is
    look-ahead on the first two years of the backtest.

 2. CAUSAL REBUILD. Rebuild cap3 and cap6 with labels built from the full
    price panel C.pct_change() strictly before each year (so 2017 gets
    2015-16 data, 2018 gets 2015-17, ...) and with a causal fallback that
    never reaches forward. Compare to the published headline.

 3. NESTED SPLIT. Pick the cap on h1, score it on h2, and vice versa.
    Uses the published per-cap halves, no rebuild.

 4. DETERMINISM. Build cap3 twice, compare returns bit-for-bit.

 5. LABEL PERMUTATION NULL. Permute the ticker->cluster map within each
    year and re-run caps 3/4/6. If the real cap3 edge over cap6 sits inside
    this null, the edge is not sector structure.

Writes results/honest_audit.json.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import C, SPY, RET, beta_path, beta_cap, stats, survival, N_BOOT
from sector_lab import cluster_labels, capped_select
from lookahead_lab import build2, sel_hist

FIN = 0.025
LEV = 5.00
LOOK = 85
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join("results", "honest_audit.json")
YEARS = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})


# ------------------------------------------------------------------ labels
def annual_ret(seed=0):
    """The published construction: labels from RET only."""
    out = {}
    for y in YEARS:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def annual_px(seed=0):
    """Honest construction: labels from the full price panel before year y."""
    px = C.pct_change()
    out = {}
    for y in YEARS:
        hist = px.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def sel_causal(by_year, cap):
    """Never reach forward: use the latest year <= y that has labels."""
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


# ------------------------------------------------------------------ helpers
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
    """Full pipeline for one selection rule. Returns (row, r)."""
    r_u, _, _ = build2(lev=2.50, sel=sel, fin_spread=FIN)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, f_src).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, h_src).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
    r, eq, info = build2(lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    h = len(r) // 2
    s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    row = dict(cagr=round(s["cagr"] * 100, 2), sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               gross=round(float(info["avg_gross"]), 3),
               h1_sharpe=round(s1["sharpe"], 3),
               h2_sharpe=round(s2["sharpe"], 3),
               h1_cagr=round(s1["cagr"] * 100, 2),
               h2_cagr=round(s2["cagr"] * 100, 2))
    return row, r


def show(tag, row):
    print(f"  {tag:<26} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} gross {row['gross']:>5} "
          f"| h1 {row['h1_sharpe']:>6} h2 {row['h2_sharpe']:>6}", flush=True)


def main():
    t_all = time.time()
    payload = {}

    # ---------------------------------------------------------- 1. availability
    print("--- 1. label availability ------------------------------------", flush=True)
    by_ret = annual_ret(0)
    by_px = annual_px(0)
    avail = {y: (by_ret[y] is not None, by_px[y] is not None) for y in YEARS}
    for y in YEARS:
        a, b = avail[y]
        print(f"  {y}: RET-labels {'yes' if a else 'NO ':<3}   "
              f"PX-labels {'yes' if b else 'NO '}", flush=True)
    missing = [y for y in YEARS if not avail[y][0]]
    print(f"  years with NO RET labels: {missing}", flush=True)
    if missing:
        print(f"  -> sel_hist falls back to by_year[{max(YEARS)}] for those "
              f"years: LOOK-AHEAD", flush=True)
    payload["label_availability"] = {str(y): avail[y] for y in YEARS}
    payload["lookahead_years"] = missing

    f_src = resid("QQQ")
    h_src = resid("HYG")

    # ---------------------------------------------------------- 2. causal rebuild
    print("\n--- 2. causal rebuild (PX labels, no forward fallback) -------",
          flush=True)
    causal = {}
    for cap in (6, 4, 3):
        row, r = headline(sel_causal(by_px, cap), f_src, h_src)
        show(f"cap{cap} causal", row)
        causal[cap] = row
        if cap == 3:
            r.to_csv(os.path.join("results", "cap3_causal_returns.csv"),
                     header=["ret"])
    payload["causal"] = {str(k): v for k, v in causal.items()}

    # ---------------------------------------------------------- 3. nested split
    print("\n--- 3. nested split (published halves) -----------------------", flush=True)
    pub = json.load(open(os.path.join("results", "sector_headline.json")))
    pub = {x["cap"]: x for x in pub}
    best_h1 = max(pub, key=lambda c: pub[c]["h1_sharpe"])
    best_h2 = max(pub, key=lambda c: pub[c]["h2_sharpe"])
    print(f"  best cap on h1 = cap{best_h1} -> h2 sharpe "
          f"{pub[best_h1]['h2_sharpe']} (cap6 {pub[6]['h2_sharpe']})", flush=True)
    print(f"  best cap on h2 = cap{best_h2} -> h1 sharpe "
          f"{pub[best_h2]['h1_sharpe']} (cap6 {pub[6]['h1_sharpe']})", flush=True)
    payload["nested"] = dict(best_h1=best_h1, best_h2=best_h2,
                             h1_of_best_h2=pub[best_h2]["h1_sharpe"],
                             h2_of_best_h1=pub[best_h1]["h2_sharpe"])

    # ---------------------------------------------------------- 4. determinism
    print("\n--- 4. determinism -------------------------------------------", flush=True)
    sel3 = sel_causal(by_px, 3)
    r_a, _ = headline(sel3, f_src, h_src)
    r_b, _ = headline(sel3, f_src, h_src)
    same = bool(np.array_equal(r_a.values, r_b.values))
    print(f"  two builds identical: {same}", flush=True)
    payload["determinism"] = same

    # ---------------------------------------------------------- 5. permutation null
    print("\n--- 5. label permutation null (10 shuffles) ------------------", flush=True)
    rng = np.random.default_rng(11)
    gaps, best_gaps = [], []
    base6 = causal[6]["cagr"]
    for k in range(10):
        perm = {}
        for y in YEARS:
            lab = by_px[y]
            if lab is None:
                perm[y] = None
                continue
            keys = list(lab.keys())
            vals = list(lab.values())
            rng.shuffle(vals)
            perm[y] = dict(zip(keys, vals))
        rows = {}
        for cap in (3, 4, 6):
            row, _ = headline(sel_causal(perm, cap), f_src, h_src)
            rows[cap] = row["cagr"]
        gaps.append(rows[3] - rows[6])
        best_gaps.append(max(rows.values()) - rows[6])
        print(f"  shuffle {k + 1:2d}: cap3 {rows[3]:6.2f} cap4 {rows[4]:6.2f} "
              f"cap6 {rows[6]:6.2f}  gap3-6 {gaps[-1]:+6.2f}", flush=True)
    real_gap = causal[3]["cagr"] - causal[6]["cagr"]
    p_gap = float(np.mean(np.array(gaps) >= real_gap))
    p_best = float(np.mean(np.array(best_gaps) >= real_gap))
    print(f"\n  real cap3-cap6 gap {real_gap:+.2f}pp", flush=True)
    print(f"  null gap3-6 mean {np.mean(gaps):+.2f} sd {np.std(gaps):.2f} "
          f"p(gap >= real) = {p_gap:.2f}", flush=True)
    print(f"  null best-of-3 mean {np.mean(best_gaps):+.2f} "
          f"p(best >= real) = {p_best:.2f}", flush=True)
    payload["permutation"] = dict(real_gap=real_gap, gaps=gaps,
                                  best_gaps=best_gaps, p_gap=p_gap,
                                  p_best=p_best, base6=base6)

    payload["secs"] = round(time.time() - t_all, 1)
    with open(OUT, "w") as f:
        json.dump(payload, f, indent=2)
    print(f"\nwrote {OUT}  ({payload['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
