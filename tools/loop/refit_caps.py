"""refit_caps.py -- refit the three caps on a correctly aligned, causal beta path.

WHY THIS EXISTS
---------------
`expo2(j, equity[j])` is called at edge_hunt.py:128 with `j` = the position in
the FULL `C.index` (2015-01-02 start).  Proof: the same `j` indexes
`spy.iat[j]` (line 102) and `regime_series.iat[j]` (line 99), both of which are
loaded on the full `C.index`.  `beta_cap` then does `arr[j]`.

So any array handed to `beta_cap` MUST be indexed on the full `C.index`.
Three constructions are compared here:

  A  eq_u.pct_change()   full C.index, warmup returns are exactly 0.0
                         (what lev50_dd.py:59 actually did)
  B  r from build2       index starts 2017-01-04, length 2260
                         (the "fix" in verify_headline2.py)
  C  full C.index, NaN before START
                         (causal AND correctly aligned)

B is misaligned: arr[j] reads the beta from ~2 years in the FUTURE, and for
j >= 2260 it is out of bounds, so beta_cap returns 1.0 and the cap silently
switches off for the last ~505 trading days.  B is look-ahead.

C is the honest path: NaN warmup means the rolling window yields NaN until 85
trading days after START, beta_cap returns 1.0 there (cap off, no fake zeros),
and every later value uses only data up to that date.

Then the caps are refit on C by coordinate descent.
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
                   "..", "..", "results", "refit_caps.json")

# headline caps as fitted on the contaminated path
B0, F0, T0 = 0.95, 1.25, 0.75


def full_index_returns(r, index):
    """Re-index a trading-window return series onto the full C.index, NaN before."""
    out = pd.Series(np.nan, index=index, dtype=float)
    out.loc[r.index] = r.to_numpy(dtype=float)
    return out


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), 6)

    print("building 2.50x uncapped book ...", flush=True)
    r_u, eq_u, info_u = build2(lev=2.50, sel=sel)
    print(f"  r_u n={len(r_u)}  {r_u.index[0].date()}..{r_u.index[-1].date()}"
          f"  eq_u n={len(eq_u)}  {eq_u.index[0].date()}..{eq_u.index[-1].date()}",
          flush=True)

    idx = eq_u.index                      # full C.index
    r_full = full_index_returns(r_u, idx)

    # ---------------------------------------------------------------- three paths
    paths = {}
    paths["A"] = dict(
        bp=beta_path(eq_u.pct_change(), SPY, LOOK),
        fq=beta_to(eq_u.pct_change(), resid("QQQ")).replace([np.inf, -np.inf], np.nan),
        fh=beta_to(eq_u.pct_change(), resid("HYG")).replace([np.inf, -np.inf], np.nan),
    )
    paths["B"] = dict(
        bp=beta_path(r_u, SPY, LOOK),
        fq=beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan),
        fh=beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan),
    )
    paths["C"] = dict(
        bp=beta_path(r_full, SPY, LOOK),
        fq=beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan),
        fh=beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan),
    )

    print("\n--- alignment diagnostic -------------------------------------", flush=True)
    for k, p in paths.items():
        bp = p["bp"]
        n = len(bp)
        # how many engine days j land inside the array?
        j_lo = int(np.searchsorted(idx.values, np.datetime64(r_u.index[0])))
        j_hi = len(idx) - 1
        inside = max(0, min(j_hi + 1, n) - j_lo)
        total = j_hi + 1 - j_lo
        print(f"  {k}: len={n:5d}  first={bp.index[0].date()}  "
              f"engine days covered {inside}/{total} "
              f"({100.0 * inside / total:.1f}%)", flush=True)
        if n == len(idx):
            print(f"     aligned to C.index: YES", flush=True)
        else:
            print(f"     aligned to C.index: NO  -> arr[j] reads "
                  f"{idx[j_lo] .date()}..{idx[min(n - 1, j_hi)].date()} "
                  f"for engine days {idx[j_lo].date()}..{idx[j_hi].date()}", flush=True)

    # ------------------------------------------------------- headline on each path
    print("\n--- headline config on each path -----------------------------", flush=True)
    diag = {}
    for k, p in paths.items():
        cs = [beta_cap(p["bp"], B0), beta_cap(p["fq"], F0), beta_cap(p["fh"], T0)]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        s = stats(r)
        row = dict(path=k, cagr=s["cagr"] * 100, sharpe=s["sharpe"],
                   maxdd=s["max_dd"] * 100, gross=float(info["avg_gross"]))
        diag[k] = row
        print(f"  {k}: cagr {row['cagr']:6.2f}  sharpe {row['sharpe']:.3f}  "
              f"dd {row['maxdd']:7.2f}  gross {row['gross']:.3f}", flush=True)

    # ------------------------------------------------------------- refit on path C
    P = paths["C"]
    cache = {}

    def ev(b, f, t):
        key = (round(b, 4), round(f, 4), round(t, 4))
        if key in cache:
            return cache[key]
        cs = [beta_cap(P["bp"], b), beta_cap(P["fq"], f), beta_cap(P["fh"], t)]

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

    def best_of(rows):
        feas = [x for x in rows if x["cagr"] >= CAGR_BAR]
        if not feas:
            return None
        return min(feas, key=lambda x: (x["maxdd"], -x["sharpe"]))

    print("\n--- stage 1: one-dimensional sweeps on path C ----------------", flush=True)
    stage1 = []
    for b in (0.85, 0.90, 0.95, 1.00, 1.05):
        stage1.append(ev(b, F0, T0))
    for f in (1.10, 1.20, 1.25, 1.30, 1.40):
        stage1.append(ev(B0, f, T0))
    for t in (0.60, 0.70, 0.75, 0.80, 0.90):
        stage1.append(ev(B0, F0, t))

    cur = best_of(stage1)
    if cur is None:
        print("\nno feasible point in stage 1 -- widening", flush=True)
        cur = max(stage1, key=lambda x: x["cagr"])
    print(f"\nstage 1 best: B{cur['bcap']:.3f} F{cur['fcap']:.3f} "
          f"T{cur['tcap']:.3f}  cagr {cur['cagr']:.2f}  dd {cur['maxdd']:.2f}",
          flush=True)

    print("\n--- stage 2: coordinate descent ------------------------------", flush=True)
    b, f, t = cur["bcap"], cur["fcap"], cur["tcap"]
    for rnd in range(2):
        improved = False
        for name, lo, hi, step in (("b", b - 0.05, b + 0.05, 0.025),
                                   ("f", f - 0.10, f + 0.10, 0.05),
                                   ("t", t - 0.10, t + 0.10, 0.05)):
            grid = [round(x, 4) for x in np.arange(lo, hi + 1e-9, step)]
            rows = []
            for v in grid:
                if name == "b":
                    rows.append(ev(v, f, t))
                elif name == "f":
                    rows.append(ev(b, v, t))
                else:
                    rows.append(ev(b, f, v))
            cand = best_of(rows)
            if cand is None:
                continue
            if name == "b":
                nb, nf, nt = cand["bcap"], f, t
            elif name == "f":
                nb, nf, nt = b, cand["fcap"], t
            else:
                nb, nf, nt = b, f, cand["tcap"]
            if (nb, nf, nt) != (b, f, t):
                improved = True
                b, f, t = nb, nf, nt
                print(f"  round {rnd + 1}: moved to B{b:.3f} F{f:.3f} T{t:.3f}",
                      flush=True)
        if not improved:
            print(f"  round {rnd + 1}: no improvement, stopping", flush=True)
            break

    final = ev(b, f, t)
    print(f"\nREFIT: B{b:.3f} F{f:.3f} T{t:.3f}  cagr {final['cagr']:.2f}  "
          f"sharpe {final['sharpe']:.3f}  dd {final['maxdd']:.2f}  "
          f"gross {final['gross']:.3f}", flush=True)

    # ------------------------------------------------- survival on the top points
    print("\n--- survival (1000 paths) ------------------------------------", flush=True)
    ranked = sorted([x for x in cache.values() if x["cagr"] >= CAGR_BAR],
                    key=lambda x: x["maxdd"])[:3]
    if final not in ranked:
        ranked = [final] + ranked[:2]
    surv_rows = []
    for row in ranked:
        cs = [beta_cap(P["bp"], row["bcap"]), beta_cap(P["fq"], row["fcap"]),
              beta_cap(P["fh"], row["tcap"])]

        def expo(j, e, c=cs):
            return c[0](j, e) * c[1](j, e) * c[2](j, e)

        r, eq, info = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)
        ok, med, p10 = HL.survival(r, 1000, 0)
        row = dict(row, surv=ok * 100, median=med, p10=p10)
        surv_rows.append(row)
        print(f"  B{row['bcap']:.3f} F{row['fcap']:.3f} T{row['tcap']:.3f}  "
              f"cagr {row['cagr']:6.2f}  dd {row['maxdd']:7.2f}  "
              f"surv {row['surv']:5.1f}%  median ${med:,.0f}", flush=True)

    payload = dict(diagnostic=diag, stage1=stage1, final=final,
                   survival=surv_rows, grid=list(cache.values()),
                   secs=round(time.time() - t_all, 1))
    with open(OUT, "w") as fh:
        json.dump(payload, fh, indent=2)
    print(f"\nwrote {OUT}  ({payload['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
