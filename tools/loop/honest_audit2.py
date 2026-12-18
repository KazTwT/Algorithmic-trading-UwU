"""honest_audit2.py -- follow-ups from honest_audit.py.

 1. The determinism check used np.array_equal, which returns False whenever
    the series contains NaN. Re-check with NaN-aware comparison and report
    the actual max abs difference.
 2. cap6 came out at exactly 52.96 in every permutation shuffle, which
    suggests the cap never binds. Compare cap6 against a truly uncapped
    selection (cap = 1e9) to see whether "cap6" is a no-op.
 3. Report how often each cap actually binds, by counting selections where
    the cap truncated the ranked list.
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
    return dict(cagr=round(s["cagr"] * 100, 2), sharpe=round(s["sharpe"], 3),
                maxdd=round(s["max_dd"] * 100, 2),
                gross=round(float(info["avg_gross"]), 3)), r


def main():
    t0 = time.time()
    by = annual_px(0)
    f_src, h_src = resid("QQQ"), resid("HYG")
    out = {}

    print("--- 1. determinism, NaN-aware --------------------------------", flush=True)
    sel3 = sel_causal(by, 3)
    a, ra = headline(sel3, f_src, h_src)
    b, rb = headline(sel3, f_src, h_src)
    print(f"  build A {a}", flush=True)
    print(f"  build B {b}", flush=True)
    print(f"  len {len(ra)} vs {len(rb)}  index equal {ra.index.equals(rb.index)}",
          flush=True)
    print(f"  NaN counts {int(ra.isna().sum())} / {int(rb.isna().sum())}", flush=True)
    d = (ra - rb).abs()
    print(f"  max abs diff {float(d.max()):.3e}  days differing "
          f"{int((d > 0).sum())}", flush=True)
    print(f"  allclose(equal_nan) {bool(np.allclose(ra.values, rb.values, equal_nan=True))}",
          flush=True)
    out["determinism"] = dict(max_abs_diff=float(d.max()),
                              days_differing=int((d > 0).sum()),
                              nan_a=int(ra.isna().sum()),
                              nan_b=int(rb.isna().sum()))

    print("\n--- 2. is cap6 a no-op? -------------------------------------", flush=True)
    for cap in (6, 4, 3, 10 ** 9):
        row, r = headline(sel_causal(by, cap), f_src, h_src)
        tag = "uncapped" if cap == 10 ** 9 else f"cap{cap}"
        print(f"  {tag:<10} {row}", flush=True)
        out[tag] = row
        if cap == 10 ** 9:
            out["uncapped_vs_cap6_identical"] = bool(
                np.allclose(r.values, ra.values, equal_nan=True))

    print("\n--- 3. how often does the cap bind? -------------------------", flush=True)
    # instrument capped_select by wrapping it
    for cap in (6, 4, 3):
        stats_ = dict(calls=0, truncated=0, dropped=0)
        base = capped_select(by[max(by)], cap)

        def probe(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n,
                  _b=base, _s=stats_):
            got = _b(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n)
            _s["calls"] += 1
            row = comp.iloc[j]
            elig = (row.notna() & (C_.iloc[j] > sma200.iloc[j])
                    & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
                    & (atrp.iloc[j] > 0) & (V_.iloc[j] > 0))
            if member is not None:
                elig &= member.iloc[j]
            want = min(top_n, int(elig.sum()))
            if len(got) < want:
                _s["truncated"] += 1
                _s["dropped"] += want - len(got)
            return got

        build2(lev=LEV, sel=probe, fin_spread=FIN)
        print(f"  cap{cap}: {stats_['calls']} rebalances, "
              f"{stats_['truncated']} truncated "
              f"({100.0 * stats_['truncated'] / max(1, stats_['calls']):.1f}%), "
              f"{stats_['dropped']} names dropped", flush=True)
        out[f"bind_cap{cap}"] = stats_

    out["secs"] = round(time.time() - t0, 1)
    with open(os.path.join("results", "honest_audit2.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote results/honest_audit2.json ({out['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
