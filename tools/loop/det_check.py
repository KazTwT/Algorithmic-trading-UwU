"""det_check.py -- is the published build reproducible within one process?"""
import hashlib
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from lookahead_lab import build2, sel_hist, LOOK
from lev50_dd import annual, resid, beta_to
from triple_plan import stats

FIN = 0.025
LEV = 5.00
CAP = 3
PUB = (0.95, 1.25, 0.75, 0.50)


def h(x):
    return hashlib.md5(repr(x).encode()).hexdigest()[:10]


def run(tag):
    sel = sel_hist(annual(0), CAP)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    fi = beta_to(r_full, resid("IWM")).replace([np.inf, -np.inf], np.nan)

    cs = [beta_cap(bp, PUB[0]), beta_cap(fq, PUB[1]),
          beta_cap(fh, PUB[2]), beta_cap(fi, PUB[3])]

    def expo(j, e, c=cs):
        return np.prod([c_(j, e) for c_ in c])

    r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    print(f"[{tag}] sel={h(sel)} rfull={h(np.round(r_full.fillna(-9).to_numpy(), 8))} "
          f"cagr={s['cagr']*100:.4f} sh={s['sharpe']:.4f} "
          f"dd={s['max_dd']*100:.4f} gross={info['avg_gross']:.4f}", flush=True)
    return r


r1 = run("first")
r2 = run("second")
print(f"max abs diff between the two return series: "
      f"{float(np.nanmax(np.abs(r1.to_numpy() - r2.to_numpy()))):.3e}")
