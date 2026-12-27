"""V9 iteration 11 — B5 cost/capacity/stress, the B1 financing clause, holdout read.

Evaluates B5 and the bill+1.5% financing half of B1 for every trial that clears
B1-B4 + the bootstrap gate in results/v9_iter11.json (7 of 12), and reads the
holdout slice once per family at the end of the iteration.

  B1b  CAGR at bill+1.5% financing (rf = bill path, fin_spread 0.015) > 52.50%
  B5a  turnover per rebalance <= V8 (0.652)  [from results/v9_iter11.json]
  B5b  CAGR at 2x cost_bps (V8.COST_BPS = 5.0) >= V8's
  B5c  stress windows covid_2020 / bear_2022 / momentum_crash no worse than V8

Writes results/v9_iter11_b5.json.
"""

from __future__ import annotations

import json
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import headline_book as HB  # noqa: E402
import v8_trend as V8  # noqa: E402
from sharpe_lab import ARGS, C, G  # noqa: E402
from strategy_program import WINDOWS  # noqa: E402
from v9_iter8 import m_series, rho_at_plans  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter11_b5.json")
HOLD_START = "2024-01-02"
B5_WINDOWS = ("covid_2020", "bear_2022", "momentum_crash")

#: Every iteration-11 trial whose bar_check passed B1-B4 + the bootstrap gate.
#: ``kind`` selects the m series: "expo" = cap-respecting up-scale (H29/H30/H32),
#: "plain" = the un-scaled correlation overlay (H31).
CANDIDATES = {
    "H29:h1.1": dict(kind="expo", c_ref=0.28, lo=0.5, hi=1.10, vol_look=60,
                     scale=1.0, sweep=False),
    "H30:h1.1": dict(kind="expo", c_ref=0.28, lo=0.5, hi=1.10, vol_look=20,
                     scale=3.5, sweep=False),
    "H31:H26_h1.1_sw": dict(kind="plain", c_ref=0.28, lo=0.5, hi=1.10,
                            vol_look=60, scale=1.0, sweep=True),
    "H31:H25_h1.1_sw": dict(kind="plain", c_ref=0.28, lo=0.5, hi=1.10,
                            vol_look=20, scale=3.5, sweep=True),
    "H32:c0.3": dict(kind="expo", c_ref=0.30, lo=0.5, hi=1.10, vol_look=20,
                     scale=3.5, sweep=False),
    "H32:lo0.4": dict(kind="expo", c_ref=0.28, lo=0.4, hi=1.10, vol_look=20,
                      scale=3.5, sweep=False),
    "H32:lo0.6": dict(kind="expo", c_ref=0.28, lo=0.6, hi=1.10, vol_look=20,
                      scale=3.5, sweep=False),
}


def win_ret(r, a, b):
    x = r.loc[a:b]
    return round(float((1.0 + x).prod() - 1.0) * 100.0, 2)


def main():
    t0 = time.time()
    base = HB.cached()
    expo = HB.caps_expo()
    plans0 = {}
    r0, _, info0 = HB.headline(plans=plans0)
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    assert d < 1e-12, "the default path changed"
    rho = rho_at_plans(plans0, ARGS[11], C.index)
    dates = C.index
    ex = pd.Series({
        dt: float(expo(int(np.searchsorted(dates.values, np.datetime64(dt))), 1.0))
        for dt in plans0
    }).sort_index()
    exv = ex.reindex(rho.index).fillna(1.0)

    def m_expo(c_ref=0.28, hi=1.10, lo=0.5):
        m = m_series(rho, G.index, c_ref, lo, hi)
        mv = m.loc[rho.index].to_numpy()
        m.loc[rho.index] = 1.0 + (mv - 1.0) * exv.to_numpy()
        return m

    def build(spec, rf=None, fin_spread=HB.FIN):
        if spec["kind"] == "expo":
            m = m_expo(spec["c_ref"], spec["hi"], spec["lo"])
        else:
            m = m_series(rho, G.index, spec["c_ref"], spec["lo"], spec["hi"])
        kw = dict(regime=G * spec["scale"] * m, lev=3.5 * spec["hi"],
                  vol_look=spec["vol_look"], fin_spread=fin_spread)
        if spec["sweep"]:
            kw.update(rf=rf, rf_positive_only=True)
        elif rf is not None:
            kw.update(rf=rf)
        r, _, info = HB.headline(**kw)
        return r.reindex(base.index), info

    with open(os.path.join(HB.RESULTS, "v9_iter11.json")) as fh:
        it11 = json.load(fh)
    b_turn = round(float(info0["turnover_per_rebal"]), 4)

    out = {"iteration": 11, "rebuild_max_abs_diff": d,
           "base_turnover_per_rebal": b_turn, "candidates": {}}

    # ---- B1b: bill+1.5% financing (base once) ------------------------------- #
    rf = HB.bill_rates(C.index)
    b_fin, _, _ = HB.headline(rf=rf, fin_spread=0.015)
    b_fin = b_fin.reindex(base.index)
    b_fin_s = HB.summary(b_fin)
    print("B1b base bill+1.5% financing:", b_fin_s["cagr"], flush=True)

    # ---- B5b: 2x cost_bps (base once) --------------------------------------- #
    old_cost = V8.COST_BPS
    try:
        V8.COST_BPS = 2.0 * old_cost
        b2, _, _ = HB.headline()
    finally:
        V8.COST_BPS = old_cost
    b2 = b2.reindex(base.index)
    b2_s = HB.summary(b2)
    print("B5b base 2x cost:", b2_s["cagr"], flush=True)

    for name, spec in CANDIDATES.items():
        cand, _ = build(spec)
        res = {"spec": spec}

        # B1b
        c_fin, _ = build(spec, rf=rf, fin_spread=0.015)
        c_fin_s = HB.summary(c_fin)
        res["B1b_financing"] = {
            "base_cagr": b_fin_s["cagr"],
            "cand_cagr": c_fin_s["cagr"],
            "base_sharpe": b_fin_s["sharpe"],
            "cand_sharpe": c_fin_s["sharpe"],
            "pass": bool(c_fin_s["cagr"] > b_fin_s["cagr"]),
        }

        # B5a
        c_turn = it11["runs"][name]["turnover_per_rebal"]
        res["B5a_turnover"] = {"base": b_turn, "cand": c_turn,
                               "pass": bool(c_turn <= b_turn)}

        # B5b
        try:
            V8.COST_BPS = 2.0 * old_cost
            c2, _ = build(spec)
        finally:
            V8.COST_BPS = old_cost
        c2_s = HB.summary(c2)
        res["B5b_cost2x"] = {
            "cost_bps": 2.0 * old_cost,
            "base_cagr": b2_s["cagr"],
            "cand_cagr": c2_s["cagr"],
            "base_sharpe": b2_s["sharpe"],
            "cand_sharpe": c2_s["sharpe"],
            "pass": bool(c2_s["cagr"] >= b2_s["cagr"]),
        }

        # B5c
        sw = {}
        for wname, a, b in WINDOWS:
            if wname not in B5_WINDOWS:
                continue
            br, cr = win_ret(base, a, b), win_ret(cand, a, b)
            sw[wname] = {"start": a, "end": b, "base_pct": br, "cand_pct": cr,
                         "pass": bool(cr >= br)}
        res["B5c_stress"] = sw

        res["B5_pass"] = bool(
            res["B1b_financing"]["pass"]
            and res["B5a_turnover"]["pass"]
            and res["B5b_cost2x"]["pass"]
            and all(v["pass"] for v in sw.values())
        )
        out["candidates"][name] = res
        print(
            f"{name:18s} B1b {res['B1b_financing']['cand_cagr']:6.2f} "
            f"({res['B1b_financing']['pass']})  "
            f"B5a {c_turn:.4f} ({res['B5a_turnover']['pass']})  "
            f"B5b {res['B5b_cost2x']['cand_cagr']:6.2f} "
            f"({res['B5b_cost2x']['pass']})  "
            f"B5c " + " ".join(
                f"{k} {v['cand_pct']:.2f}/{v['base_pct']:.2f}"
                f"({v['pass']})" for k, v in sw.items()
            ) + f"  B5 {res['B5_pass']}",
            flush=True,
        )

    # ---- holdout read (once per family, at the end of the iteration) -------- #
    hm = base.index >= HOLD_START
    hold = {"start": HOLD_START, "end": str(base.index[-1].date()),
            "n": int(hm.sum()), "base": HB.summary(base[hm]),
            "runs": {}}
    for name, spec in CANDIDATES.items():
        r, _ = build(spec)
        hold["runs"][name] = HB.summary(r[hm])
    out["holdout"] = hold
    print("holdout base", hold["base"], flush=True)
    for k, v in hold["runs"].items():
        print("  ", k, v, flush=True)

    out["elapsed_s"] = round(time.time() - t0, 1)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT} ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
