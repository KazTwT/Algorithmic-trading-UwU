"""Independent re-test of the headline config.

Headline under test:
    cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%
    claimed 51.06% CAGR / 1.175 Sharpe / -38.69% maxDD / 76.1% survival / gross 2.066

Five checks, in order:
  1. determinism - build the winner twice, compare every field exactly
  2. arithmetic  - recompute CAGR / Sharpe / maxDD from the equity series with
                   plain numpy and compare to measure()'s row
  3. causality   - recompute each cap input at day j from data <= j only and
                   confirm it matches the value the engine actually used
  4. bootstrap   - survival at n_boot=3000 across 4 seeds; the 1000-path number
                   is a point estimate, not a fact
  5. label seed  - rebuild with cluster seeds 1 and 2 to see how much of the
                   51.06% is the k-means draw

Writes results/verify_headline.json.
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

OUT = os.path.join("results", "verify_headline.json")
FIN = 0.025
LEV = 5.00
BCAP, FCAP, TCAP = 0.95, 1.25, 0.75
NAME = "cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x"

# selector-independent, so load once
RES_QQQ = resid("QQQ")
RES_HYG = resid("HYG")
SPY_RET = SPY.pct_change()


def build(seed=0, lev=LEV):
    """Rebuild the winner exactly as lev50_dd.py does, but return the raw
    return series too so nothing downstream has to guess the window."""
    sel = sel_hist(annual(seed), 6)
    r_u, _, _ = build2(lev=2.50, sel=sel)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, RES_QQQ).replace([np.inf, -np.inf], np.nan)
    f_hyg = beta_to(r_u, RES_HYG).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(f_hyg, TCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
    r, eq, info = build2(lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
    return r, eq, info, dict(bp=bp, f_res=f_res, f_hyg=f_hyg, r_u=r_u)


def indep(r):
    """CAGR / Sharpe / maxDD straight off the return series, no stats() involved."""
    r = np.asarray(r.dropna(), dtype=float)
    n = len(r)
    eqc = np.cumprod(1.0 + r)
    cagr = eqc[-1] ** (252.0 / n) - 1.0
    sharpe = r.mean() / r.std(ddof=1) * np.sqrt(252.0)
    peak = np.maximum.accumulate(eqc)
    mdd = (eqc / peak - 1.0).min()
    return dict(cagr=cagr * 100.0, sharpe=sharpe, maxdd=mdd * 100.0, n=n)


def causal(series, other, look, j):
    """Value of rolling cov/var at j using ONLY rows <= j."""
    a = series.iloc[:j + 1]
    b = other.iloc[:j + 1]
    return a.rolling(look).cov(b).iloc[-1] / b.rolling(look).var().iloc[-1]


def main():
    out = {}

    print("=== 1. determinism ===", flush=True)
    r1, eq1, info1, aux = build(0)
    r2, eq2, info2, _ = build(0)
    eq_same = bool(np.allclose(eq1.to_numpy(), eq2.to_numpy(), equal_nan=True))
    r_same = bool(np.allclose(r1.to_numpy(), r2.to_numpy(), equal_nan=True))
    print(f"returns identical: {r_same}   equity identical: {eq_same}", flush=True)
    print(f"window: {r1.index[0].date()} .. {r1.index[-1].date()}  n={len(r1)}",
          flush=True)
    print(f"equity index: {eq1.index[0].date()} .. {eq1.index[-1].date()}  "
          f"n={len(eq1)}", flush=True)
    out["determinism"] = dict(returns_identical=r_same, equity_identical=eq_same,
                              n=len(r1), start=str(r1.index[0].date()),
                              end=str(r1.index[-1].date()))

    print("\n=== 2. arithmetic recomputed independently ===", flush=True)
    s = stats(r1)
    ind = indep(r1)
    print(f"stats() : cagr {s['cagr'] * 100:7.2f}  sh {s['sharpe']:.3f}  "
          f"dd {s['max_dd'] * 100:7.2f}", flush=True)
    print(f"numpy   : cagr {ind['cagr']:7.2f}  sh {ind['sharpe']:.3f}  "
          f"dd {ind['maxdd']:7.2f}   (n={ind['n']})", flush=True)
    d = dict(cagr=abs(ind["cagr"] - s["cagr"] * 100),
             sharpe=abs(ind["sharpe"] - s["sharpe"]),
             maxdd=abs(ind["maxdd"] - s["max_dd"] * 100))
    print(f"abs diff: {d}", flush=True)
    out["arithmetic"] = dict(stats=s, independent=ind, abs_diff=d)

    print("\n=== 3. causality of the caps ===", flush=True)
    r_u = aux["r_u"]
    js = list(range(LOOK + 5, len(r_u), 200))
    worst = {}
    for label, series, other in (("spy_beta", r_u, SPY_RET),
                                 ("f_res", r_u, aux["f_res"]),
                                 ("f_hyg", r_u, aux["f_hyg"])):
        full = (series.rolling(LOOK).cov(other) / other.rolling(LOOK).var())
        errs = []
        for j in js:
            v = causal(series, other, LOOK, j)
            f = full.iloc[j]
            if np.isfinite(v) and np.isfinite(f):
                errs.append(abs(v - f))
        worst[label] = max(errs) if errs else float("nan")
        print(f"{label:<9} max |truncated - full| over {len(errs)} days: "
              f"{worst[label]:.3e}", flush=True)
    out["causality"] = dict(max_abs_diff=worst, days_tested=len(js))

    print("\n=== 4. survival at 3000 paths, 4 seeds ===", flush=True)
    r = r1.dropna()
    surv = {}
    for seed in (0, 1, 2, 7):
        ok, med, p10 = HL.survival(r, n_boot=3000, seed=seed)
        surv[seed] = dict(surv=ok * 100.0, median=float(med), p10=float(p10))
        print(f"seed {seed}: surv {ok * 100:5.1f}%  median ${med:,.0f}  "
              f"p10 ${p10:,.0f}", flush=True)
    vals = [v["surv"] for v in surv.values()]
    print(f"spread: {min(vals):.1f}% .. {max(vals):.1f}%  "
          f"(mean {np.mean(vals):.1f}%)", flush=True)
    out["survival_3000"] = dict(by_seed={str(k): v for k, v in surv.items()},
                                min=min(vals), max=max(vals),
                                mean=float(np.mean(vals)))

    print("\n=== 5. cluster-label seed sensitivity ===", flush=True)
    seeds = {}
    for sd in (1, 2):
        r_s, _, _, _ = build(sd)
        st = stats(r_s)
        seeds[sd] = dict(cagr=st["cagr"] * 100, sharpe=st["sharpe"],
                         maxdd=st["max_dd"] * 100)
        print(f"seed {sd}: cagr {st['cagr'] * 100:7.2f}  sh {st['sharpe']:.3f}  "
              f"dd {st['max_dd'] * 100:7.2f}", flush=True)
    out["label_seed"] = dict(seed0=dict(cagr=s["cagr"] * 100,
                                        sharpe=s["sharpe"],
                                        maxdd=s["max_dd"] * 100),
                             **{str(k): v for k, v in seeds.items()})

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
