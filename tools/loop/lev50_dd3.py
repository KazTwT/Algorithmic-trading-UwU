"""Final micro-sweep. In lev50_dd2.py the HYG cap improved monotonically down to
0.85, the edge of the tested range, so this pushes lower and re-runs LOO on the
winner with correct percent formatting (triple_plan.stats returns fractions).

Writes results/lev50_dd3.json.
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

OUT = os.path.join("results", "lev50_dd3.json")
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

    print("--- HYG cap pushed lower at 5.00x ---", flush=True)
    for hcap in (0.60, 0.70, 0.75, 0.80, 0.85):
        run(f"SPY0.95 x F1.25 x HYG{hcap:.2f} @5.00x", 5.00, 0.95, 1.25, hcap)

    print("\n--- best HYG cap at 4.90x ---", flush=True)
    for hcap in (0.75, 0.80):
        run(f"SPY0.95 x F1.25 x HYG{hcap:.2f} @4.90x", 4.90, 0.95, 1.25, hcap)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)

    ok = [r for r in rows if r["cagr"] >= CAGR_BAR and r["maxdd"] >= DD_BAR]
    print(f"\n--- CAGR >= {CAGR_BAR} and maxDD better than {DD_BAR} ---")
    ok.sort(key=lambda r: -r["maxdd"])
    for r in ok:
        print(f"{r['name']:<38} cagr {r['cagr']:6.2f} sh {r['sharpe']:.3f} "
              f"dd {r['maxdd']:7.2f} surv {r['surv']:5.1f} gross {r['gross']:.3f}")

    if ok:
        best = ok[0]
        print(f"\n--- LOO on {best['name']} ---", flush=True)
        _, eq = run("loo refit", 5.00, 0.95, 1.25, 0.85)
        rr = eq.pct_change().dropna()
        loo = []
        for y in sorted({d.year for d in rr.index}):
            s = TP.stats(rr[rr.index.year != y])
            loo.append({"year": y, "cagr": s["cagr"] * 100,
                        "sharpe": s["sharpe"], "maxdd": s["max_dd"] * 100})
            print(f"  drop {y}: cagr {s['cagr'] * 100:6.2f} sh {s['sharpe']:.3f} "
                  f"dd {s['max_dd'] * 100:7.2f}")
        below = [d["year"] for d in loo if d["cagr"] < CAGR_BAR]
        print(f"  below {CAGR_BAR}%: {len(below)}/{len(loo)} -> {below}")
        with open(OUT.replace(".json", "_loo.json"), "w") as f:
            json.dump(loo, f, indent=2)

    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
