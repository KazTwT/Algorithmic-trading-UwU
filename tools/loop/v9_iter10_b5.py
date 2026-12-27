"""V9 iteration 10 — B5 cost/capacity/stress, the B1 financing clause, holdout read.

Evaluates B5 and the bill+1.5% financing half of B1 for the one trial that
clears B1-B4 + the bootstrap gate (H26 h1.1: c_ref 0.28, hi 1.10, vol_look 60)
and reads the holdout slice once for the correlation-conditioned gross family.

  B1b  CAGR at bill+1.5% financing (rf = bill path, fin_spread 0.015) > 52.50%
  B5a  turnover per rebalance <= V8 (0.652)  [from results/v9_iter10.json]
  B5b  CAGR at 2x cost_bps (V8.COST_BPS = 5.0) >= V8's
  B5c  stress windows covid_2020 / bear_2022 / momentum_crash no worse than V8

Writes results/v9_iter10_b5.json.
"""

from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import headline_book as HB  # noqa: E402
import v8_trend as V8  # noqa: E402
from sharpe_lab import ARGS, C, G  # noqa: E402
from strategy_program import WINDOWS  # noqa: E402
from v9_iter8 import m_series, rho_at_plans  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter10_b5.json")
HOLD_START = "2024-01-02"
B5_WINDOWS = ("covid_2020", "bear_2022", "momentum_crash")


def win_ret(r, a, b):
    x = r.loc[a:b]
    return round(float((1.0 + x).prod() - 1.0) * 100.0, 2)


def main():
    t0 = time.time()
    base = HB.cached()
    HB.caps_expo()
    plans0 = {}
    r0, _, info0 = HB.headline(plans=plans0)
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    assert d < 1e-12, "the default path changed"
    rho = rho_at_plans(plans0, ARGS[11], C.index)

    def h26(hi, c_ref=0.28):
        m = m_series(rho, G.index, c_ref, 0.5, hi)
        r, _, info = HB.headline(regime=G * m, lev=3.5 * hi, vol_look=60)
        return r.reindex(base.index), info

    cand, info = h26(1.1)
    out = {"iteration": 10, "candidate": "H26 h1.1 (c_ref 0.28, hi 1.10, vol_look 60)",
           "rebuild_max_abs_diff": d}

    # ---- B1b: bill+1.5% financing ------------------------------------------ #
    rf = HB.bill_rates(C.index)
    b_fin, _, _ = HB.headline(rf=rf, fin_spread=0.015)
    c_fin, _, _ = HB.headline(regime=G * m_series(rho, G.index, 0.28, 0.5, 1.1),
                              lev=3.5 * 1.1, vol_look=60, rf=rf, fin_spread=0.015)
    b_fin = b_fin.reindex(base.index)
    c_fin = c_fin.reindex(base.index)
    out["B1b_financing"] = {
        "base_cagr": HB.summary(b_fin)["cagr"],
        "cand_cagr": HB.summary(c_fin)["cagr"],
        "base_sharpe": HB.summary(b_fin)["sharpe"],
        "cand_sharpe": HB.summary(c_fin)["sharpe"],
        "pass": bool(HB.summary(c_fin)["cagr"] > HB.summary(b_fin)["cagr"]),
    }
    print("B1b bill+1.5% financing: base", out["B1b_financing"]["base_cagr"],
          "cand", out["B1b_financing"]["cand_cagr"], flush=True)

    # ---- B5b: 2x cost_bps --------------------------------------------------- #
    old_cost = V8.COST_BPS
    try:
        V8.COST_BPS = 2.0 * old_cost
        b2, _, _ = HB.headline()
        c2, _ = h26(1.1)
    finally:
        V8.COST_BPS = old_cost
    b2 = b2.reindex(base.index)
    out["B5b_cost2x"] = {
        "cost_bps": 2.0 * old_cost,
        "base_cagr": HB.summary(b2)["cagr"],
        "cand_cagr": HB.summary(c2)["cagr"],
        "base_sharpe": HB.summary(b2)["sharpe"],
        "cand_sharpe": HB.summary(c2)["sharpe"],
        "pass": bool(HB.summary(c2)["cagr"] >= HB.summary(b2)["cagr"]),
    }
    print("B5b 2x cost: base", out["B5b_cost2x"]["base_cagr"],
          "cand", out["B5b_cost2x"]["cand_cagr"], flush=True)

    # ---- B5c: stress windows ------------------------------------------------ #
    sw = {}
    for name, a, b in WINDOWS:
        if name not in B5_WINDOWS:
            continue
        br, cr = win_ret(base, a, b), win_ret(cand, a, b)
        sw[name] = {"start": a, "end": b, "base_pct": br, "cand_pct": cr,
                    "pass": bool(cr >= br)}
        print(f"B5c {name:16s} base {br:7.2f}%  cand {cr:7.2f}%  pass {cr >= br}",
              flush=True)
    out["B5c_stress"] = sw

    # ---- B5a: turnover (from the iteration-10 evidence) --------------------- #
    with open(os.path.join(HB.RESULTS, "v9_iter10.json")) as fh:
        it10 = json.load(fh)
    c_turn = it10["runs"]["H26:h1.1"]["turnover_per_rebal"]
    b_turn = round(float(info0["turnover_per_rebal"]), 4)
    out["B5a_turnover"] = {"base": b_turn, "cand": c_turn,
                           "pass": bool(c_turn <= b_turn)}

    # ---- holdout read (once per family, at the end of the iteration) -------- #
    hm = base.index >= HOLD_START
    hold = {"start": HOLD_START, "end": str(base.index[-1].date()),
            "n": int(hm.sum()), "base": HB.summary(base[hm]),
            "runs": {}}
    for hi in (1.1, 1.15, 1.2):
        r, _ = h26(hi)
        hold["runs"][f"H26:h{hi}"] = HB.summary(r[hm])
    for c_ref in (0.36, 0.38, 0.40):
        m = m_series(rho, G.index, c_ref, 0.5, 1.0)
        r, _, _ = HB.headline(regime=G * m, lev=3.5, vol_look=60)
        hold["runs"][f"H27:c{c_ref}"] = HB.summary(r.reindex(base.index)[hm])
    for c_ref in (0.26, 0.30):
        r, _ = h26(1.15, c_ref)
        hold["runs"][f"H28:c{c_ref}_h1.15"] = HB.summary(r[hm])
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
