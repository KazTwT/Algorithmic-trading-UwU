"""refit_caps4.py -- fin sensitivity + LOO for the P1 candidate vs the headline."""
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

LEV = 5.00
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "refit_caps4.json")

CANDS = [
    ("P1 B0.900 F1.200 T0.750", 0.900, 1.20, 0.75),
    ("P3 B0.950 F1.250 T0.750", 0.950, 1.25, 0.75),
]
FINS = [0.020, 0.025, 0.030, 0.050]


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

    out = dict(fin=[], loo=[])
    for name, b, f, t in CANDS:
        cs = [beta_cap(bp, b), beta_cap(fq, f), beta_cap(fh, t)]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        print(f"\n== {name} ==", flush=True)
        base_r = None
        for fin in FINS:
            r, eq, info = build2(lev=LEV, sel=sel, fin_spread=fin, expo2=expo)
            s = stats(r)
            if fin == 0.025:
                base_r = r
            row = dict(name=name, fin=fin, cagr=s["cagr"] * 100,
                       sharpe=s["sharpe"], maxdd=s["max_dd"] * 100,
                       gross=float(info["avg_gross"]))
            out["fin"].append(row)
            print(f"  fin {fin*100:4.1f}%  cagr {row['cagr']:6.2f}  "
                  f"sh {row['sharpe']:.3f}  dd {row['maxdd']:7.2f}  "
                  f"gross {row['gross']:.3f}", flush=True)

        rr = base_r.dropna()
        yrs = sorted(set(rr.index.year))
        for y in yrs:
            sub = rr[rr.index.year != y]
            s = stats(sub)
            out["loo"].append(dict(name=name, drop=y, cagr=s["cagr"] * 100,
                                   sharpe=s["sharpe"], maxdd=s["max_dd"] * 100))
        lo = [x for x in out["loo"] if x["name"] == name]
        cs_ = [x["cagr"] for x in lo]
        print(f"  LOO drop-year: min {min(cs_):.2f}  max {max(cs_):.2f}  "
              f"n>=50 {sum(1 for c in cs_ if c >= 50)}/{len(cs_)}", flush=True)
        for x in lo:
            print(f"    drop {x['drop']}: {x['cagr']:6.2f}  "
                  f"sh {x['sharpe']:.3f}  dd {x['maxdd']:7.2f}", flush=True)

    with open(OUT, "w") as fh_:
        json.dump(dict(out, secs=round(time.time() - t_all, 1)), fh_, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
