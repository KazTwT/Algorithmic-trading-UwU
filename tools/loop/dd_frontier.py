"""Drawdown frontier: every DD lever measured end-to-end in the engine.

Why this file exists
--------------------
Earlier DD work (dd_brake_lab.py, dd_guard.json, dd_overlay.json) applied the
brake as a multiplier on the *realised* return series. That is invalid here:
`target_vol=0.99` scales gross off the realised equity path, so changing the
path changes the book. Addendum 11 measured the size of that error (18.4pp of
CAGR on the dispersion overlay). Every number in this file therefore comes from
a full `EH.engine` run, with the brake applied through the new path-aware
`expo2(j, equity[j])` hook at edge_hunt.py:116.

Levers swept
------------
  L1 leverage        1.00 / 1.50 / 2.00 / 2.50
  L2 dd brake        none / hard(trig, mult) / ramp(t0, t1, mmin)
  L3 dispersion floor 1.00 (off) / 0.50
  L4 regime exponent p 1.0 / 1.5

The brake is evaluated at rebalance frequency (V8.REBAL = 5 sessions), which is
what a live implementation would do, and it reads only equity already realised.

Writes results/dd_frontier.json.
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
from honest_ladder import survival
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

N_BOOT = 1000
OUT = os.path.join("results", "dd_frontier.json")


# ---------------------------------------------------------------- brake shapes
def hard(trig, mult):
    """Cut gross to `mult` once drawdown from peak reaches `trig`, else full."""
    state = {"peak": None}

    def f(j, eq):
        p = state["peak"]
        state["peak"] = eq if p is None else max(p, eq)
        dd = 1.0 - eq / state["peak"]
        return mult if dd >= trig else 1.0

    return f


def ramp(t0, t1, mmin):
    """Linear de-gross from full at dd<=t0 down to `mmin` at dd>=t1."""
    state = {"peak": None}

    def f(j, eq):
        p = state["peak"]
        state["peak"] = eq if p is None else max(p, eq)
        dd = 1.0 - eq / state["peak"]
        if dd <= t0:
            return 1.0
        if dd >= t1:
            return mmin
        return 1.0 - (1.0 - mmin) * (dd - t0) / (t1 - t0)

    return f


# ------------------------------------------------------------------- one build
def build(lev, p=1.0, expo2=None, floor=1.0, target_vol=0.99):
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0).clip(0.0, 1.0)

    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = lev
        a = list(args)
        a[7] = make_comp(comps, W)
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                             target_vol=target_vol, regime_series=g ** p,
                             expo2=expo2)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, eq, info


def measure(name, lev, p=1.0, expo2=None, floor=1.0):
    t0 = time.time()
    r, eq, info = build(lev, p=p, expo2=expo2, floor=floor)
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    row = dict(name=name, lev=lev, p=p, floor=floor,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               med=round(med), p10=round(p10),
               gross=round(float(info["avg_gross"]), 3),
               secs=round(time.time() - t0, 1))
    print(f"{row['name']:<26} lev {lev:<5} cagr {row['cagr']:>7} "
          f"sh {row['sharpe']:>6} dd {row['maxdd']:>7} surv {row['surv']:>5} "
          f"({row['secs']}s)", flush=True)
    return row


def main():
    rows = []

    # L1 - leverage ladder, no brake
    for lev in (1.0, 1.5, 2.0, 2.5):
        rows.append(measure(f"base lev{lev:.2f}", lev))

    # L2 - hard brake grid at 2.50x
    for trig in (0.08, 0.12, 0.16):
        for mult in (0.0, 0.25, 0.50):
            rows.append(measure(f"hard {trig:.2f}/{mult:.2f}", 2.5,
                                expo2=hard(trig, mult)))

    # L2b - ramp brake at 2.50x
    for t0, t1, mmin in ((0.05, 0.20, 0.25), (0.08, 0.25, 0.25),
                         (0.05, 0.15, 0.50)):
        rows.append(measure(f"ramp {t0:.2f}-{t1:.2f}/{mmin:.2f}", 2.5,
                            expo2=ramp(t0, t1, mmin)))

    # pick the best brake by maxDD among those still clearing 20% CAGR
    ok = [r for r in rows if r["cagr"] >= 20.0 and r["name"].startswith(("hard", "ramp"))]
    best = min(ok, key=lambda r: r["maxdd"]) if ok else None
    if best is None:
        print("no brake cleared 20% CAGR", flush=True)
        json.dump(rows, open(OUT, "w"), indent=1)
        return

    print(f"\nbest brake = {best['name']} (dd {best['maxdd']})\n", flush=True)
    bname = best["name"]
    if bname.startswith("hard"):
        _, spec = bname.split()
        trig, mult = (float(x) for x in spec.split("/"))
        mk = lambda: hard(trig, mult)
    else:
        _, spec = bname.split()
        a, b = spec.split("/")
        t0, t1 = (float(x) for x in a.split("-"))
        mk = lambda: ramp(t0, t1, float(b))

    # L1b - best brake at lower leverage
    for lev in (1.5, 2.0):
        rows.append(measure(f"{bname} lev{lev:.2f}", lev, expo2=mk()))

    # L3 - dispersion floor 0.50 on top of the best brake
    rows.append(measure(f"{bname} +disp0.50", 2.5, expo2=mk(), floor=0.50))

    # L4 - steeper regime gate on top of the best brake
    rows.append(measure(f"{bname} +p1.5", 2.5, p=1.5, expo2=mk()))

    json.dump(rows, open(OUT, "w"), indent=1)

    print("\n--- frontier, sorted by maxDD ---", flush=True)
    for r in sorted(rows, key=lambda r: r["maxdd"]):
        print(f"{r['name']:<26} cagr {r['cagr']:>7} sh {r['sharpe']:>6} "
              f"dd {r['maxdd']:>7} surv {r['surv']:>5}", flush=True)

    ok = [r for r in rows if r["cagr"] >= 20.0]
    if ok:
        w = min(ok, key=lambda r: r["maxdd"])
        print(f"\nlowest maxDD clearing 20% CAGR: {w['name']} -> "
              f"{w['cagr']}% / {w['sharpe']} / {w['maxdd']}% / surv {w['surv']}%",
              flush=True)
    print(f"\nwrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
