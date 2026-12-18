"""Refinement of the HYG third-factor result.

lev50_dd.py found SPY0.95 x F1.25 x HYG1.00 @5.00x = 50.83% / -38.90%, which is
the first config to clear BOTH user bars (CAGR >= 50, maxDD better than -39.21).
This walks leverage down to find the exact 50% crossing (minimum DD at the bar),
re-fits the HYG cap, then runs leave-one-year-out on the winner.

Writes results/lev50_dd2.json.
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
import triple_plan as TP

OUT = os.path.join("results", "lev50_dd2.json")
FIN = 0.025
DD_BAR = -39.21
CAGR_BAR = 50.0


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
    rows = []
    sel = sel_hist(annual(0), 6)
    _, eq_u = measure("cap6 2.50x unc", lev=2.50, sel=sel)
    r_u = eq_u.pct_change()
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)

    def run(name, lev, bcap, fcap, hcap):
        caps = [beta_cap(bp, bcap), beta_cap(f_res, fcap), beta_cap(h_res, hcap)]
        expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
        row, eq = measure(name, lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
        rows.append(row)
        return row, eq

    print("--- leverage walk at HYG1.00 ---", flush=True)
    for lev in (4.80, 4.85, 4.90, 4.95, 5.00):
        run(f"SPY0.95 x F1.25 x HYG1.00 @{lev:.2f}x", lev, 0.95, 1.25, 1.00)

    print("\n--- HYG cap re-fit at 5.00x ---", flush=True)
    for hcap in (0.85, 0.90, 0.95, 1.05, 1.10):
        run(f"SPY0.95 x F1.25 x HYG{hcap:.2f} @5.00x", 5.00, 0.95, 1.25, hcap)

    print("\n--- SPY cap x HYG at 5.00x ---", flush=True)
    for bcap in (0.92, 0.94, 0.96):
        run(f"SPY{bcap:.2f} x F1.25 x HYG1.00 @5.00x", 5.00, bcap, 1.25, 1.00)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)

    ok = [r for r in rows if r["cagr"] >= CAGR_BAR and r["maxdd"] >= DD_BAR]
    print(f"\n--- CAGR >= {CAGR_BAR} and maxDD better than {DD_BAR} ---")
    if ok:
        ok.sort(key=lambda r: -r["maxdd"])
        for r in ok:
            print(f"{r['name']:<38} cagr {r['cagr']:6.2f} sh {r['sharpe']:.3f} "
                  f"dd {r['maxdd']:7.2f} surv {r['surv']:5.1f} gross {r['gross']:.3f}")
    else:
        print("none")

    # leave-one-year-out on the best qualifying config
    if ok:
        best = ok[0]
        print(f"\n--- LOO on {best['name']} ---", flush=True)
        _, eq = run("loo refit", 5.00, 0.95, 1.25, 1.00)
        rr = eq.pct_change().dropna()
        loo = []
        for y in sorted({d.year for d in rr.index}):
            s = TP.stats(rr[rr.index.year != y])
            loo.append((y, s["cagr"], s["sharpe"], s["max_dd"]))
            print(f"  drop {y}: cagr {s['cagr']:6.2f} sh {s['sharpe']:.3f} "
                  f"dd {s['max_dd']:7.2f}")
        below = [y for y, c, _, _ in loo if c < CAGR_BAR]
        print(f"  drops below {CAGR_BAR}%: {len(below)}/{len(loo)} -> {below}")
        with open(OUT.replace(".json", "_loo.json"), "w") as f:
            json.dump([{"year": y, "cagr": c, "sharpe": s, "maxdd": d}
                       for y, c, s, d in loo], f, indent=2)

    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
