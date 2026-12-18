"""Round 3: is the 3.00x/Bcap2.0 win actually the beta cap, or the per-name cap?

`sharpe_lab.build` hardcodes `max_name = lev / EF.TOP_N`. So 2.50x gives
max_name 0.4167 and 3.00x gives 0.50. Uncapped, both produce the identical
51.25% book (target_vol=0.99 caps gross at ~1.99, so MAX_LEV never binds).
But once the beta cap frees risk budget, the per-name cap starts to bind - so
the 44.85 -> 53.83 jump may be `max_name`, not leverage at all.

This script decouples the two and re-tests the beta cap at a fixed 2.50x.
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
import sharpe_lab as SL
from sharpe_lab import (ARGS, C, SPY, G, COMP, LABELS, FLOOR, CAP,
                        capped_select, beta_path, beta_cap, stats, survival,
                        N_BOOT, LEV)

OUT = os.path.join("results", "sharpe_lab3.json")


def build2(lev=LEV, max_name=None, weight_fn=None, cashflow=None, expo2=None,
           cap=CAP, sel=None, fin_spread=0.0):
    """Same as sharpe_lab.build but with an explicit per-name cap."""
    mn = lev / EF.TOP_N if max_name is None else max_name
    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = sel if sel is not None else capped_select(LABELS, cap)
        V8.MAX_LEV = lev
        a = list(ARGS)
        a[7] = COMP
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=mn,
                             target_vol=0.99, regime_series=G,
                             weight_fn=weight_fn, cashflow=cashflow, expo2=expo2,
                             fin_spread=fin_spread)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, eq, info


def measure2(name, **kw):
    t0 = time.time()
    r, eq, info = build2(**kw)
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
    print(f"{name:<30} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} "
          f"gross {row['gross']:>5} ({row['secs']}s)", flush=True)
    return row, eq


def main():
    rows = []

    # --- reference: uncapped 2.50x, and its beta path
    base, eq_base = measure2("2.50x uncapped mn0.4167")
    rows.append(base)
    b15 = beta_path(eq_base.pct_change(), SPY, 15)
    b30 = beta_path(eq_base.pct_change(), SPY, 30)
    b60 = beta_path(eq_base.pct_change(), SPY, 60)

    # --- the confound: same beta cap, different per-name cap
    for mn in (None, 0.50, 0.60, 0.75):
        tag = "mn0.4167" if mn is None else f"mn{mn:.2f}"
        row, _ = measure2(f"2.50x Bcap2.0 {tag}", max_name=mn,
                          expo2=beta_cap(b15, 2.0))
        rows.append(row)

    # --- control: per-name cap alone, no beta cap
    row, _ = measure2("2.50x uncapped mn0.50", max_name=0.50)
    rows.append(row)

    # --- beta cap level, at the good per-name cap
    for cap in (1.75, 2.25):
        row, _ = measure2(f"2.50x Bcap{cap:.2f} mn0.50", max_name=0.50,
                          expo2=beta_cap(b15, cap))
        rows.append(row)

    # --- beta lookback
    for look, bb in ((30, b30), (60, b60)):
        row, _ = measure2(f"2.50x Bcap2.0 mn0.50 look{look}", max_name=0.50,
                          expo2=beta_cap(bb, 2.0))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
