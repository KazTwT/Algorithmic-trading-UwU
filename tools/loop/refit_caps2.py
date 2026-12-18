"""refit_caps2.py -- refit the caps with the CORRECT objective.

refit_caps.py had a sign bug: maxdd is stored as a negative percent, so
`min(rows, key=maxdd)` selected the WORST drawdown and the descent walked to
-46.91%.  The objective the user actually stated is: CAGR >= 50, drawdown as
small as possible.  So the key is `max(maxdd)` among feasible rows.

Also quantifies the A-vs-C difference: A feeds warmup returns of exactly 0.0
into the beta estimator, which dilutes the rolling covariance and biases beta
down, so the cap binds less than it should for the first ~85 trading days.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from lookahead_lab import build2, sel_hist, LOOK
from lev50_dd import annual, resid, beta_to
from triple_plan import stats
import honest_ladder as HL

FIN = 0.025
LEV = 5.00
CAGR_BAR = 50.0
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "refit_caps2.json")

B0, F0, T0 = 0.95, 1.25, 0.75


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), 6)

    print("building 2.50x uncapped book ...", flush=True)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    # A = warmup zeros (original), C = warmup NaN (honest)
    bpA = beta_path(eq_u.pct_change(), SPY, LOOK)
    bpC = beta_path(r_full, SPY, LOOK)
    fqA = beta_to(eq_u.pct_change(), resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fqC = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fhA = beta_to(eq_u.pct_change(), resid("HYG")).replace([np.inf, -np.inf], np.nan)
    fhC = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)

    # ------------------------------------------------ how much do A and C differ
    print("\n--- A (warmup zeros) vs C (warmup NaN) -----------------------", flush=True)
    j0 = int(np.searchsorted(idx.values, np.datetime64(r_u.index[0])))
    for nm, a, c, cap in (("SPY", bpA, bpC, B0), ("QQQres", fqA, fqC, F0),
                          ("HYGres", fhA, fhC, T0)):
        fa, fc = beta_cap(a, cap), beta_cap(c, cap)
        diff = [j for j in range(j0, len(idx))
                if abs(fa(j, None) - fc(j, None)) > 1e-9]
        first = idx[diff[0]].date() if diff else None
        last = idx[diff[-1]].date() if diff else None
        print(f"  {nm:7s} cap {cap:.2f}: {len(diff):4d} engine days differ"
              f"  ({first} .. {last})", flush=True)

    # ------------------------------------------------------------- grid on path C
    cache = {}

    def ev(b, f, t):
        key = (round(b, 4), round(f, 4), round(t, 4))
        if key in cache:
            return cache[key]
        cs = [beta_cap(bpC, b), beta_cap(fqC, f), beta_cap(fhC, t)]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        row = dict(bcap=b, fcap=f, tcap=t, cagr=s["cagr"] * 100,
                   sharpe=s["sharpe"], maxdd=s["max_dd"] * 100,
                   gross=float(info["avg_gross"]))
        cache[key] = row
        flag = "" if row["cagr"] >= CAGR_BAR else "  <50"
        print(f"  B{b:.3f} F{f:.3f} T{t:.3f}  cagr {row['cagr']:6.2f}  "
              f"sh {row['sharpe']:.3f}  dd {row['maxdd']:7.2f}  "
              f"gross {row['gross']:.3f}{flag}", flush=True)
        return row

    print("\n--- grid on path C (objective: max DD subject to CAGR >= 50) --", flush=True)
    for b in (0.850, 0.875, 0.900, 0.925, 0.950):
        for f in (1.10, 1.20, 1.25):
            for t in (0.70, 0.75, 0.80):
                ev(b, f, t)

    feas = [x for x in cache.values() if x["cagr"] >= CAGR_BAR]
    feas.sort(key=lambda x: (-x["maxdd"], -x["sharpe"]))
    print(f"\n{len(feas)} of {len(cache)} points clear the 50% bar", flush=True)
    print("\n--- frontier: best drawdown subject to CAGR >= 50 ------------", flush=True)
    for x in feas[:8]:
        print(f"  B{x['bcap']:.3f} F{x['fcap']:.3f} T{x['tcap']:.3f}  "
              f"cagr {x['cagr']:6.2f}  sh {x['sharpe']:.3f}  "
              f"dd {x['maxdd']:7.2f}  gross {x['gross']:.3f}", flush=True)

    # ------------------------------------------------- survival on the top points
    print("\n--- survival (1000 paths) ------------------------------------", flush=True)
    surv_rows = []
    for row in feas[:3]:
        cs = [beta_cap(bpC, row["bcap"]), beta_cap(fqC, row["fcap"]),
              beta_cap(fhC, row["tcap"])]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        ok, med, p10 = HL.survival(r, 1000, 0)
        row = dict(row, surv=ok * 100, median=med, p10=p10)
        surv_rows.append(row)
        print(f"  B{row['bcap']:.3f} F{row['fcap']:.3f} T{row['tcap']:.3f}  "
              f"cagr {row['cagr']:6.2f}  dd {row['maxdd']:7.2f}  "
              f"surv {row['surv']:5.1f}%  median ${med:,.0f}", flush=True)

    payload = dict(frontier=feas, survival=surv_rows,
                   grid=list(cache.values()), secs=round(time.time() - t_all, 1))
    with open(OUT, "w") as fh:
        json.dump(payload, fh, indent=2)
    print(f"\nwrote {OUT}  ({payload['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
