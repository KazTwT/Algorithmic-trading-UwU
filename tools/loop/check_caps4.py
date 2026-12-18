"""check_caps4.py -- one build, caps (0.95, 1.25, 0.75, 0.50), to settle
whether the 4-factor headline is 56.08 (factor4_lab3 / det_check / nan_check)
or 60.54 (walkforward_caps published row)."""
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

FIN = 0.025
LEV = 5.00
CAP = 3


def main():
    t0 = time.time()
    sel = sel_hist(annual(0), CAP)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    fi = beta_to(r_full, resid("IWM")).replace([np.inf, -np.inf], np.nan)
    print(f"base built ({time.time() - t0:.1f}s)", flush=True)

    cs = [beta_cap(bp, 0.95), beta_cap(fq, 1.25),
          beta_cap(fh, 0.75), beta_cap(fi, 0.50)]

    def expo(j, e, c=cs):
        return np.prod([c_(j, e) for c_ in c])

    r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
    rr = r.dropna()
    n = len(rr)
    h = n // 2
    s = stats(rr)
    s1 = stats(rr.iloc[:h])
    s2 = stats(rr.iloc[h:])
    print(f"4cap 0.95/1.25/0.75/0.50 -> {s['cagr'] * 100:.2f}/"
          f"{s['sharpe']:.3f}/{s['max_dd'] * 100:.2f} "
          f"gross {info['avg_gross']:.3f} "
          f"h1 {s1['sharpe']:.3f} h2 {s2['sharpe']:.3f} "
          f"n={n} ({time.time() - t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
