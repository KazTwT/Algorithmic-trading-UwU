"""walkforward_caps.py -- do the four caps generalise, or are they curve-fit?

Every cap in the headline (SPY 0.95, F 1.25, HYG 0.75, IWM 0.50) was chosen by
sweeping on the full 2017-2025 sample. That is in-sample selection, and it is
the single biggest remaining criticism of the result.

This script answers it directly. Split the sample in half:

    h1 = 2017-01 .. 2021-06      h2 = 2021-07 .. 2025-12

Then, by coordinate descent, fit the four caps on h1 ONLY (objective: h1
Sharpe), and report what those h1-fitted caps do on h2. Do the reverse too
(fit on h2, report h1). Compare both against the published caps.

If the caps are real, the h1-fitted set should land near the published set and
should not collapse out of sample. If they are curve-fit, the h1-fitted set
will be far from published and will lose to published on h2.

Grid (3 values per cap, centred on the published point):
    BCAP 0.85 / 0.95 / 1.05
    FCAP 1.15 / 1.25 / 1.35
    HCAP 0.65 / 0.75 / 0.85
    ICAP 0.40 / 0.50 / 0.60

Coordinate descent, 2 passes = 24 builds. Each build yields the full series,
so h1 and h2 stats come from the same run.

Writes results/walkforward_caps.json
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

FIN = 0.025
LEV = 5.00
CAP = 3
PUB = (0.95, 1.25, 0.75, 0.50)
GRID = {
    "b": [0.85, 0.95, 1.05],
    "f": [1.15, 1.25, 1.35],
    "h": [0.65, 0.75, 0.85],
    "i": [0.40, 0.50, 0.60],
}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "walkforward_caps.json")


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), CAP)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    fi = beta_to(r_full, resid("IWM")).replace([np.inf, -np.inf], np.nan)
    import hashlib
    _hs = hashlib.md5(repr(sorted((k, tuple(v)) for k, v in sel.items())).encode()).hexdigest()[:10]
    _hr = hashlib.md5(np.round(r_full.fillna(-9).to_numpy(), 8).tobytes()).hexdigest()[:10]
    print(f"base built ({time.time() - t_all:.1f}s) sel={_hs} rfull={_hr}", flush=True)

    cache = {}

    def build(caps):
        key = tuple(round(c, 4) for c in caps)
        if key in cache:
            return cache[key]
        b, f, h, i = caps
        cs = [beta_cap(bp, b), beta_cap(fq, f), beta_cap(fh, h),
              beta_cap(fi, i)]

        def expo(j, e, c=cs):
            return np.prod([c_(j, e) for c_ in c])

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        rr = r.dropna()
        n = len(rr)
        h1 = rr.iloc[:n // 2]
        h2 = rr.iloc[n // 2:]
        s1, s2 = stats(h1), stats(h2)
        row = dict(
            caps=[float(x) for x in caps],
            cagr=stats(rr)["cagr"] * 100,
            sharpe=stats(rr)["sharpe"],
            maxdd=stats(rr)["max_dd"] * 100,
            gross=float(info["avg_gross"]),
            h1_sharpe=s1["sharpe"], h1_cagr=s1["cagr"] * 100,
            h1_dd=s1["max_dd"] * 100,
            h2_sharpe=s2["sharpe"], h2_cagr=s2["cagr"] * 100,
            h2_dd=s2["max_dd"] * 100,
        )
        cache[key] = row
        print(f"  b{b:.2f} f{f:.2f} h{h:.2f} i{i:.2f} -> "
              f"h1 {row['h1_sharpe']:.3f} h2 {row['h2_sharpe']:.3f} "
              f"full {row['cagr']:.2f}/{row['sharpe']:.3f}", flush=True)
        return row

    def descend(start, objective, label):
        cur = list(start)
        for p in range(2):
            for k, name in enumerate("bfhi"):
                best = None
                for v in GRID[name]:
                    trial = list(cur)
                    trial[k] = v
                    row = build(trial)
                    if best is None or row[objective] > best[0]:
                        best = (row[objective], v)
                cur[k] = best[1]
            print(f"  [{label}] pass {p + 1}: {cur} "
                  f"{objective}={best[0]:.3f}", flush=True)
        return cur

    print("\n=== published caps ===", flush=True)
    pub = build(PUB)

    print("\n=== fit on h1, evaluate on h2 ===", flush=True)
    h1_fit = descend(PUB, "h1_sharpe", "h1")
    h1_row = build(h1_fit)

    print("\n=== fit on h2, evaluate on h1 ===", flush=True)
    h2_fit = descend(PUB, "h2_sharpe", "h2")
    h2_row = build(h2_fit)

    out = dict(
        published=pub,
        h1_fitted=dict(caps=h1_row["caps"], row=h1_row),
        h2_fitted=dict(caps=h2_row["caps"], row=h2_row),
        n_builds=len(cache),
        elapsed=round(time.time() - t_all, 1),
    )
    with open(OUT, "w") as fh_:
        json.dump(out, fh_, indent=1)

    print("\n=== VERDICT ===")
    print(f"published      caps {PUB}  h1 {pub['h1_sharpe']:.3f} "
          f"h2 {pub['h2_sharpe']:.3f}  full {pub['cagr']:.2f}/"
          f"{pub['sharpe']:.3f}/{pub['maxdd']:.2f}")
    print(f"h1-fitted      caps {tuple(h1_row['caps'])}  h1 "
          f"{h1_row['h1_sharpe']:.3f} h2 {h1_row['h2_sharpe']:.3f}  full "
          f"{h1_row['cagr']:.2f}/{h1_row['sharpe']:.3f}/{h1_row['maxdd']:.2f}")
    print(f"h2-fitted      caps {tuple(h2_row['caps'])}  h1 "
          f"{h2_row['h1_sharpe']:.3f} h2 {h2_row['h2_sharpe']:.3f}  full "
          f"{h2_row['cagr']:.2f}/{h2_row['sharpe']:.3f}/{h2_row['maxdd']:.2f}")
    print(f"\nOOS test 1: h1-fitted caps on h2 = {h1_row['h2_sharpe']:.3f} "
          f"vs published {pub['h2_sharpe']:.3f} "
          f"({h1_row['h2_sharpe'] - pub['h2_sharpe']:+.3f})")
    print(f"OOS test 2: h2-fitted caps on h1 = {h2_row['h1_sharpe']:.3f} "
          f"vs published {pub['h1_sharpe']:.3f} "
          f"({h2_row['h1_sharpe'] - pub['h1_sharpe']:+.3f})")
    print(f"\n{len(cache)} builds, {time.time() - t_all:.1f}s -> {OUT}")


if __name__ == "__main__":
    main()
