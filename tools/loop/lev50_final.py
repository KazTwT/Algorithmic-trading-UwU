"""Confirm the 50%+ honest config at a realistic borrow cost.

lev50_lab3 found B1.00 x F1.25 @5.00x clears 50% CAGR once financing is priced at
the period-average risk-free rate rather than the conservative 5% used everywhere
else. 2017-2025 average fed funds / SOFR is ~2.4%, so 5% was over-conservative by
~2.5pp/yr, which at 5x gross (borrow ~1.2x) is ~3pp of CAGR.

This script:
  1. measures the winner at fin 0.020 / 0.025 / 0.030 / 0.050
  2. leave-one-year-out on the fin 0.025 config
  3. runs the tuition plan on the fin 0.025 equity curve

Writes results/lev50_final.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import RET, SPY, C, beta_path, beta_cap
from sector_lab import cluster_labels
from lookahead_lab import measure, sel_hist, LOOK
import honest_ladder as HL
from triple_plan import stats

OUT = os.path.join("results", "lev50_final.json")
BCAP, LEV, FCAP = 1.00, 5.00, 1.25
FINS = (0.020, 0.025, 0.030, 0.050)
BASE_FIN = 0.025


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid(ticker):
    px = V8.load_series(os.path.join(V8.TSMOM, f"{ticker}.csv"), C.index, strict=True)
    r = px.pct_change()
    rs = SPY.pct_change()
    b = r.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (r - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def main():
    out = {"fin": [], "loo": [], "plan": {}}
    sel = sel_hist(annual(0), 6)
    _, eq_u = measure("cap6 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    bp = beta_path(r_u, SPY, LOOK)
    spy_cap = beta_cap(bp, BCAP)
    fcap = beta_cap(beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan), FCAP)
    expo = lambda j, e, a=spy_cap, b=fcap: a(j, e) * b(j, e)

    print("--- financing sensitivity ---", flush=True)
    eq_base = None
    for fin in FINS:
        row, eq = measure(f"B1.00 x F1.25 @5.00x fin{fin:.3f}", lev=LEV, sel=sel,
                          fin_spread=fin, expo2=expo)
        out["fin"].append(row)
        if abs(fin - BASE_FIN) < 1e-9:
            eq_base = eq

    r = eq_base.pct_change().dropna()

    print("\n--- leave-one-year-out (fin 0.025) ---", flush=True)
    for y in sorted({d.year for d in r.index}):
        s = stats(r[r.index.year != y])
        out["loo"].append(dict(year=y, cagr=round(s["cagr"] * 100, 2),
                               sharpe=round(s["sharpe"], 3),
                               maxdd=round(s["max_dd"] * 100, 2)))
        print(f"  drop {y}: cagr {out['loo'][-1]['cagr']:>7} "
              f"sh {out['loo'][-1]['sharpe']:>6} dd {out['loo'][-1]['maxdd']:>7}",
              flush=True)

    print("\n--- tuition plan (fin 0.025) ---", flush=True)
    surv, med, p10 = HL.survival(r, 1000, 0)
    out["plan"] = {"surv": surv, "median_final": med, "p10_final": p10}
    print(f"survival {surv:.1%}  median final ${med:,.0f}  p10 ${p10:,.0f}")

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
