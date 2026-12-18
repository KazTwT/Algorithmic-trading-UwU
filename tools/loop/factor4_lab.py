"""factor4_lab.py -- is there a fourth style factor at cap3?

The HYG residual cap was the third factor and the only one that worked
(Addendum 17). IWM and UUP were tried at cap6 and failed. cap6 is now known
to be a no-op, so those tests were effectively uncapped tests. This re-tests
IWM at cap3 and adds three genuinely new candidates: TLT (rates), GLD
(gold/real rates), EEM (EM equity).

Each candidate gets its own residual-vs-SPY factor and a cap sweep. A factor
is only useful if it raises Sharpe at equal or lower drawdown -- the BCAP
refit (Addendum 24) showed that trading CAGR for DD at constant Sharpe is
just leverage, and the user's bar needs both.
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
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "factor4_lab.json")

CANDS = ["TLT", "GLD", "EEM", "IWM"]
CAPS = [0.50, 0.60, 0.70, 0.80, 0.90, 1.00]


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
    print(f"base built ({time.time() - t_all:.1f}s)", flush=True)

    def build(f4, cap4):
        cs = [beta_cap(bp, BCAP), beta_cap(fq, FCAP), beta_cap(fh, HCAP)]
        if f4 is not None:
            cs.append(beta_cap(f4, cap4))

        def expo(j, e, c=cs):
            return np.prod([c_(j, e) for c_ in c])

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        rr = r.dropna()
        h = len(rr) // 2
        s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
        return dict(cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                    maxdd=s["max_dd"] * 100, gross=float(info["avg_gross"]),
                    h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"]), r

    base, _ = build(None, None)
    print(f"  {'BASE (3 factors)':22s} cagr {base['cagr']:6.2f}  "
          f"sh {base['sharpe']:.3f}  dd {base['maxdd']:7.2f}  "
          f"gross {base['gross']:.3f}  h1 {base['h1_sharpe']:.3f}  "
          f"h2 {base['h2_sharpe']:.3f}", flush=True)

    rows = []
    for t in CANDS:
        try:
            f4 = beta_to(r_full, resid(t)).replace([np.inf, -np.inf], np.nan)
        except Exception as exc:                      # missing series
            print(f"\n[{t}] SKIP: {exc}", flush=True)
            continue
        print(f"\n[{t}]", flush=True)
        for c in CAPS:
            row, _ = build(f4, c)
            row.update(ticker=t, cap4=c)
            rows.append(row)
            print(f"  cap {c:.2f}  cagr {row['cagr']:6.2f}  "
                  f"sh {row['sharpe']:.3f}  dd {row['maxdd']:7.2f}  "
                  f"gross {row['gross']:.3f}  h1 {row['h1_sharpe']:.3f}  "
                  f"h2 {row['h2_sharpe']:.3f}", flush=True)

    # a factor helps only if it raises Sharpe without giving up DD
    print("\n[verdict] vs base "
          f"{base['sharpe']:.3f} Sharpe / {base['maxdd']:.2f} DD", flush=True)
    best = {}
    for t in CANDS:
        sub = [r for r in rows if r["ticker"] == t]
        if not sub:
            continue
        ok = [r for r in sub if r["maxdd"] >= base["maxdd"]]
        pool = ok if ok else sub
        b = max(pool, key=lambda r: r["sharpe"])
        best[t] = b
        d_sh = b["sharpe"] - base["sharpe"]
        d_dd = b["maxdd"] - base["maxdd"]
        d_cg = b["cagr"] - base["cagr"]
        tag = "HELPS" if (d_sh > 0.01 and d_dd >= -0.01) else "no"
        print(f"  {t:4s} best cap {b['cap4']:.2f}  cagr {b['cagr']:6.2f} "
              f"({d_cg:+.2f})  sh {b['sharpe']:.3f} ({d_sh:+.3f})  "
              f"dd {b['maxdd']:7.2f} ({d_dd:+.2f})  -> {tag}", flush=True)

    with open(OUT, "w") as fh_:
        json.dump(dict(base=base, rows=rows, best=best,
                       secs=round(time.time() - t_all, 1)), fh_, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
