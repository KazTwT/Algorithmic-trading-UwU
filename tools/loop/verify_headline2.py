"""Follow-up: confirm the warmup-contamination diagnosis and re-measure clean.

Finding from verify_headline.py:
  lev50_dd.py builds the beta path from `eq_u.pct_change()`, where eq_u spans
  2015-01-02 .. 2025-12-30 (n=2765). The backtest window is 2017-01-04 ..
  2025-12-30 (n=2260). The engine does not trade before V8.START, so the 2015-16
  returns are exactly zero. A rolling 85-day cov of zeros against SPY gives
  beta ~ 0, so beta_cap() returns 1.0 and the cap silently does not bind.

This script:
  A. rebuilds the OLD way (warmup in the beta path) and checks it reproduces 51.06
  B. rebuilds the CLEAN way (beta from trading-window returns only)
  C. re-runs the causality check with correct index alignment
  D. survival at 1000 (default seed) and 3000 paths on the clean series
  E. leave-one-year-out on the clean series
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import SPY, C, beta_path, beta_cap
from lookahead_lab import build2, sel_hist, LOOK
from lev50_dd import annual, resid, beta_to
from triple_plan import stats
import honest_ladder as HL

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "results", "verify_headline2.json")
FIN = 0.025
LEV = 5.00
BCAP, FCAP, TCAP = 0.95, 1.25, 0.75

RES_QQQ = resid("QQQ")
RES_HYG = resid("HYG")
SPY_RET = SPY.pct_change()


def caps_from(r_u):
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, RES_QQQ).replace([np.inf, -np.inf], np.nan)
    f_hyg = beta_to(r_u, RES_HYG).replace([np.inf, -np.inf], np.nan)
    cs = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(f_hyg, TCAP)]
    return (lambda j, e, c=cs: np.prod([f(j, e) for f in c])), bp, f_res, f_hyg


def run(sel, warm):
    """warm=True reproduces lev50_dd.py; warm=False uses trading-window returns."""
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    r_u_used = eq_u.pct_change() if warm else r_u
    expo, bp, f_res, f_hyg = caps_from(r_u_used)
    r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
    return r, eq, info, dict(bp=bp, f_res=f_res, f_hyg=f_hyg, r_u=r_u_used)


def causal(series, other, look, j):
    a = series.iloc[:j + 1]
    b = other.reindex(series.index).iloc[:j + 1]
    return a.rolling(look).cov(b).iloc[-1] / b.rolling(look).var().iloc[-1]


def main():
    out = {}
    sel = sel_hist(annual(0), 6)

    print("=== A. old way (warmup in beta path) ===", flush=True)
    r_old, _, _, _ = run(sel, warm=True)
    s_old = stats(r_old)
    print(f"cagr {s_old['cagr'] * 100:7.2f}  sh {s_old['sharpe']:.3f}  "
          f"dd {s_old['max_dd'] * 100:7.2f}  n={len(r_old)}", flush=True)
    out["old_warm"] = dict(cagr=s_old["cagr"] * 100, sharpe=s_old["sharpe"],
                           maxdd=s_old["max_dd"] * 100, n=len(r_old))

    print("\n=== B. clean way (trading-window beta) ===", flush=True)
    r_new, eq_new, info, aux = run(sel, warm=False)
    s_new = stats(r_new)
    print(f"cagr {s_new['cagr'] * 100:7.2f}  sh {s_new['sharpe']:.3f}  "
          f"dd {s_new['max_dd'] * 100:7.2f}  n={len(r_new)}  "
          f"gross {info['avg_gross']:.3f}", flush=True)
    out["clean"] = dict(cagr=s_new["cagr"] * 100, sharpe=s_new["sharpe"],
                        maxdd=s_new["max_dd"] * 100, n=len(r_new),
                        gross=float(info["avg_gross"]))

    rr = r_new.dropna()
    h = len(rr) // 2
    s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
    print(f"h1 {s1['sharpe']:.3f} / {s1['cagr'] * 100:.2f}%   "
          f"h2 {s2['sharpe']:.3f} / {s2['cagr'] * 100:.2f}%", flush=True)
    out["halves"] = dict(h1_sharpe=s1["sharpe"], h1_cagr=s1["cagr"] * 100,
                         h2_sharpe=s2["sharpe"], h2_cagr=s2["cagr"] * 100)
    rr.to_csv(os.path.join(ROOT, "results", "headline_returns.csv"),
              header=["ret"])

    print("\n=== C. causality, aligned ===", flush=True)
    js = list(range(LOOK + 5, len(aux["r_u"]), 150))
    worst = {}
    for label, other in (("spy_beta", SPY_RET), ("f_res", aux["f_res"]),
                         ("f_hyg", aux["f_hyg"])):
        ser = aux["r_u"]
        oth = other.reindex(ser.index)
        full = ser.rolling(LOOK).cov(oth) / oth.rolling(LOOK).var()
        errs = []
        for j in js:
            v = causal(ser, other, LOOK, j)
            f = full.iloc[j]
            if np.isfinite(v) and np.isfinite(f):
                errs.append(abs(v - f))
        worst[label] = max(errs) if errs else float("nan")
        print(f"{label:<9} tested {len(errs):>3} days  max diff "
              f"{worst[label]:.3e}", flush=True)
    out["causality"] = dict(max_abs_diff=worst, days=len(js))

    print("\n=== D. survival on the clean series ===", flush=True)
    r = rr
    ok1, med1, _ = HL.survival(r, n_boot=1000)
    print(f"1000 paths (default seed): {ok1 * 100:5.1f}%  median ${med1:,.0f}",
          flush=True)
    surv = {}
    for seed in (0, 1, 2, 7):
        ok, med, _ = HL.survival(r, n_boot=3000, seed=seed)
        surv[seed] = ok * 100
        print(f"3000 paths seed {seed}: {ok * 100:5.1f}%  median ${med:,.0f}",
              flush=True)
    out["survival"] = dict(n1000=ok1 * 100, median1000=float(med1),
                           n3000={str(k): v for k, v in surv.items()},
                           n3000_mean=float(np.mean(list(surv.values()))))

    print("\n=== E. leave-one-year-out, clean ===", flush=True)
    loo = {}
    for y in sorted({d.year for d in r.index}):
        rr = r[r.index.year != y]
        st = stats(rr)
        loo[y] = st["cagr"] * 100
        print(f"drop {y}: cagr {st['cagr'] * 100:7.2f}  sh {st['sharpe']:.3f}  "
              f"dd {st['max_dd'] * 100:7.2f}", flush=True)
    vals = list(loo.values())
    print(f"LOO range: {min(vals):.2f} .. {max(vals):.2f}", flush=True)
    out["loo"] = {str(k): v for k, v in loo.items()}

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
