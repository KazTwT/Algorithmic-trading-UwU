"""nan_check.py -- why does stats(r) differ from stats(r.dropna())?"""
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
BCAP, FCAP, HCAP, ICAP = 0.95, 1.25, 0.75, 0.50

sel = sel_hist(annual(0), CAP)
r_u, eq_u, _ = build2(lev=2.50, sel=sel)
idx = eq_u.index
r_full = pd.Series(np.nan, index=idx, dtype=float)
r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

bp = beta_path(r_full, SPY, LOOK)
fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
fi = beta_to(r_full, resid("IWM")).replace([np.inf, -np.inf], np.nan)

cs = [beta_cap(bp, BCAP), beta_cap(fq, FCAP), beta_cap(fh, HCAP),
      beta_cap(fi, ICAP)]


def expo(j, e, c=cs):
    return np.prod([c_(j, e) for c_ in c])


r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
rr = r.dropna()
print(f"len(r)={len(r)}  nans={int(r.isna().sum())}  len(rr)={len(rr)}")
print(f"first index {r.index[0].date()}  last {r.index[-1].date()}")
if r.isna().any():
    nanpos = np.where(r.isna().to_numpy())[0]
    print(f"nan positions: first {nanpos[:5]} last {nanpos[-5:]}")
print(f"stats(r)          cagr={stats(r)['cagr']*100:.4f} sharpe={stats(r)['sharpe']:.4f} dd={stats(r)['max_dd']*100:.4f}")
print(f"stats(r.dropna()) cagr={stats(rr)['cagr']*100:.4f} sharpe={stats(rr)['sharpe']:.4f} dd={stats(rr)['max_dd']*100:.4f}")
print(f"gross={info['avg_gross']:.4f}")
