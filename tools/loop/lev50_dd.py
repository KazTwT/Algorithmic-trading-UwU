"""Goal from the user, in plain terms: CAGR must stay >= 50% AND maxDD must come
down. The current headline (SPY0.95 x F1.25 @5.00x, fin 2.5%) is 50.18% / -39.21%.
Nothing on the BCAP x lev grid does both, so this tests the two levers that could:

  A. a third style factor (IWM / HYG residual cap) on top of SPY x F. It added
     ~1.5pp CAGR at 6x with DD unchanged, so at lower leverage it should let us
     hold 50% CAGR at a smaller drawdown.
  B. the F cap itself, re-fitted at 5.00x (1.25 was fitted at 3.50x).
  C. a finer BCAP sweep to nail the exact 50% crossing.

All at fin 2.5%. Picks the best CAGR subject to CAGR >= 50 and maxDD better than
the current -39.21%. Writes results/lev50_dd.json.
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

OUT = os.path.join("results", "lev50_dd.json")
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
    third = {t: beta_to(r_u, resid(t)).replace([np.inf, -np.inf], np.nan)
             for t in ("IWM", "HYG")}

    def run(name, lev, bcap, fcap, t=None, tcap=None):
        caps = [beta_cap(bp, bcap), beta_cap(f_res, fcap)]
        if t is not None:
            caps.append(beta_cap(third[t], tcap))
        expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
        row, _ = measure(name, lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
        rows.append(row)
        return row

    print("--- A: third style factor ---", flush=True)
    for t in ("IWM", "HYG"):
        for tcap in (1.00, 1.25):
            for lev in (4.50, 4.75, 5.00, 5.25):
                run(f"SPY0.95 x F1.25 x {t}{tcap:.2f} @{lev:.2f}x", lev, 0.95, 1.25,
                    t, tcap)

    print("\n--- B: F cap re-fitted at 5.00x ---", flush=True)
    for fcap in (1.00, 1.25, 1.50):
        for bcap in (0.90, 0.95, 1.00):
            run(f"SPY{bcap:.2f} x F{fcap:.2f} @5.00x", 5.00, bcap, fcap)

    print("\n--- C: finer BCAP at 5.00x ---", flush=True)
    for bcap in (0.92, 0.94, 0.96, 0.98):
        run(f"SPY{bcap:.2f} x F1.25 @5.00x", 5.00, bcap, 1.25)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)

    ok = [r for r in rows if r["cagr"] >= CAGR_BAR and r["maxdd"] >= DD_BAR]
    print(f"\n--- CAGR >= {CAGR_BAR} and maxDD better than {DD_BAR} ---")
    if ok:
        ok.sort(key=lambda r: -r["cagr"])
        for r in ok[:6]:
            print(f"{r['name']:<34} cagr {r['cagr']:6.2f} sh {r['sharpe']:.3f} "
                  f"dd {r['maxdd']:7.2f} surv {r['surv']:5.1f} gross {r['gross']:.3f}")
    else:
        print("none")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
