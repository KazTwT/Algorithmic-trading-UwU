"""Sharpe levers, round 2: push the one lever that worked (B, the beta cap).

Round 1 (results/sharpe_lab.json) at 2.50x:
  baseline            51.25 / 1.233 / -39.15
  A convex puts       all worse, ATM f1.0 -> 46.53 / 1.152 / -40.01
  B beta cap 1.5      39.48 / 1.301 / -31.24   <- beats the ladder at 40.79
  B beta cap 2.5      48.17 / 1.273 / -33.86
  C inv-sqrt vol      48.12 / 1.239 / -35.22
  D inv-corr weight   40.92 / 1.154 / -36.84

So B is the only lever that raises Sharpe. Round 2 asks the obvious follow-up:
if capping beta costs CAGR, can we buy the CAGR back with more leverage and
still land under -30% DD? Each leverage gets its OWN uncapped baseline run so
the beta path is the real one for that book, not a borrowed proxy.

Writes results/sharpe_lab2.json.
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sharpe_lab as SL
from triple_plan import stats
from honest_ladder import survival

N_BOOT = 1000
OUT = os.path.join("results", "sharpe_lab2.json")


def measure(name, **kw):
    t0 = time.time()
    try:
        r, eq, info = SL.build(**kw)
    except Exception as exc:  # data gaps are not strategy results
        print(f"{name:<26} SKIPPED: {exc}", flush=True)
        return None, None
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               med=round(med), p10=round(p10),
               gross=round(float(info["avg_gross"]), 3),
               secs=round(time.time() - t0, 1))
    print(f"{name:<26} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} "
          f"gross {row['gross']:>5} ({row['secs']}s)", flush=True)
    return row, eq


def capped(lev, cap, weight_fn=None, tag=None):
    """Uncapped run at `lev` -> its own beta path -> capped run at `lev`."""
    base, eq = measure(f"lev{lev:.2f} uncapped")
    if base is None:
        return None
    b = SL.beta_path(eq.pct_change(), SL.SPY, 15)
    print(f"  beta at {lev:.2f}x: med {b.median():.2f} p90 {b.quantile(0.9):.2f}",
          flush=True)
    name = tag or f"lev{lev:.2f} Bcap{cap:.1f}"
    row, _ = measure(name, lev=lev, expo2=SL.beta_cap(b, cap),
                     weight_fn=weight_fn)
    return row


def main():
    rows = []

    # tighter caps at the original leverage
    b25 = SL.beta_path(SL.build(lev=2.50)[1].pct_change(), SL.SPY, 15)
    for cap in (1.0, 1.2):
        row, _ = measure(f"lev2.50 Bcap{cap:.1f}", expo2=SL.beta_cap(b25, cap))
        if row:
            rows.append(row)

    # B + C together
    row, _ = measure("lev2.50 Bcap1.5 + invsqrt", expo2=SL.beta_cap(b25, 1.5),
                     weight_fn=SL.safe(SL.w_invsqrt))
    if row:
        rows.append(row)

    # buy the CAGR back with leverage, then cap beta
    for lev, cap in ((3.00, 2.0), (3.00, 2.5), (3.50, 2.5)):
        row = capped(lev, cap)
        if row:
            rows.append(row)

    # best guess at the frontier: more leverage, tighter cap, inv-sqrt weights
    row = capped(3.00, 2.0, weight_fn=SL.safe(SL.w_invsqrt),
                 tag="lev3.00 Bcap2.0 + invsqrt")
    if row:
        rows.append(row)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)

    print("\nrequired Sharpe at fixed CAGR: -30% -> 1.61, -25% -> 1.93", flush=True)
    ok = [r for r in rows if r["maxdd"] > -30.0]
    if ok:
        best = max(ok, key=lambda x: x["cagr"])
        print(f"under -30% DD: {best['name']} cagr {best['cagr']} "
              f"sh {best['sharpe']} dd {best['maxdd']}", flush=True)
    else:
        best = max(rows, key=lambda x: x["sharpe"])
        print(f"nothing under -30% DD. best Sharpe: {best['name']} "
              f"{best['sharpe']} (cagr {best['cagr']} dd {best['maxdd']})",
              flush=True)
    print(f"wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
