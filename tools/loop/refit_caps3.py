"""refit_caps3.py -- survival + halves for the two candidate refit points."""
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
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "refit_caps3.json")

CANDS = [
    ("P1 B0.900 F1.200 T0.750", 0.900, 1.20, 0.75),
    ("P2 B0.900 F1.250 T0.750", 0.900, 1.25, 0.75),
    ("P3 B0.950 F1.250 T0.750", 0.950, 1.25, 0.75),
]


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), 6)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)

    rows = []
    for name, b, f, t in CANDS:
        cs = [beta_cap(bp, b), beta_cap(fq, f), beta_cap(fh, t)]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        ok, med, p10 = HL.survival(r, 1000, 0)
        rr = r.dropna()
        h = len(rr) // 2
        s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
        row = dict(name=name, bcap=b, fcap=f, tcap=t,
                   cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                   maxdd=s["max_dd"] * 100, gross=float(info["avg_gross"]),
                   h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"],
                   h1_cagr=s1["cagr"] * 100, h2_cagr=s2["cagr"] * 100,
                   surv=ok * 100, median=med, p10=p10)
        rows.append(row)
        print(f"{name}: cagr {row['cagr']:6.2f}  sh {row['sharpe']:.3f}  "
              f"dd {row['maxdd']:7.2f}  gross {row['gross']:.3f}  "
              f"h1 {row['h1_sharpe']:.3f}/{row['h1_cagr']:.2f}  "
              f"h2 {row['h2_sharpe']:.3f}/{row['h2_cagr']:.2f}  "
              f"surv {row['surv']:5.1f}%  med ${med:,.0f}", flush=True)

    with open(OUT, "w") as fh_:
        json.dump(dict(rows=rows, secs=round(time.time() - t_all, 1)), fh_, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
