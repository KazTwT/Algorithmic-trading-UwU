"""V9 iteration 11 — B5 cost/capacity/stress, the B1 financing clause, holdout read.

Evaluates B5 and the bill+1.5% financing half of B1 for the trial that clears
B1-B4 + the bootstrap gate (H30 h1.10: cap-respecting up-scale, vol-target-free,
c_ref 0.28, lo 0.5, hi 1.10) and reads the holdout slice once for the family.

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

    def h30(hi=1.10, c_ref=0.28, lo=0.5, sweep=False, rf=None, fin_spread=HB.FIN):
        kw = dict(regime=G * 3.5 * m_expo(c_ref, hi, lo), lev=3.5 * hi,
                  vol_look=20, fin_spread=fin_spread)
        if sweep:
            kw.update(rf=rf, rf_positive_only=True)
        r, _, info = HB.headline(**kw)
        return r.reindex(base.index), info

    cand, info = h30()
    out = {"iteration": 11,
           "candidate": "H30 h1.10 (cap-respecting up-scale, vol-target-free, "
                        "c_ref 0.28, lo 0.5, hi 1.10)",
           "rebuild_max_abs_diff": d}

    # ---- B1b: bill+1.5% financing ------------------------------------------ #
    rf = HB.bill_rates(C.index)
    b_fin, _, _ = HB.headline(rf=rf, fin_spread=0.015)
    c_fin, _ = h30(rf=rf, fin_spread=0.015)
    b_fin = b_fin.reindex(base.index)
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
        c2, _ = h30()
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

    # ---- B5a: turnover (from the iteration-11 evidence) --------------------- #
    with open(os.path.join(HB.RESULTS, "v9_iter11.json")) as fh:
        it11 = json.load(fh)
    c_turn = it11["runs"]["H30:h1.1"]["turnover_per_rebal"]
    b_turn = round(float(info0["turnover_per_rebal"]), 4)
    out["B5a_turnover"] = {"base": b_turn, "cand": c_turn,
                           "pass": bool(c_turn <= b_turn)}

    # ---- the sweep variant (combination rule) ------------------------------- #
    c_sw, _ = h30(sweep=True, rf=rf)
    out["sweep_variant"] = {
        "cagr": HB.summary(c_sw)["cagr"], "sharpe": HB.summary(c_sw)["sharpe"],
        "maxdd": HB.summary(c_sw)["maxdd"],
        "covid_pct": win_ret(c_sw, *[w[1:] for w in WINDOWS if w[0] == "covid_2020"][0]),
    }

    # ---- holdout read (once per family, at the end of the iteration) -------- #
    hm = base.index >= HOLD_START
    hold = {"start": HOLD_START, "end": str(base.index[-1].date()),
            "n": int(hm.sum()), "base": HB.summary(base[hm]),
            "runs": {}}
    for hi in (1.10, 1.15, 1.20):
        r, _ = h30(hi=hi)
        hold["runs"][f"H30:h{hi}"] = HB.summary(r[hm])
    for c_ref in (0.26, 0.30):
        r, _ = h30(c_ref=c_ref)
        hold["runs"][f"H32:c{c_ref}"] = HB.summary(r[hm])
    for lo in (0.4, 0.6):
        r, _ = h30(lo=lo)
        hold["runs"][f"H32:lo{lo}"] = HB.summary(r[hm])
    r, _ = h30(sweep=True, rf=rf)
    hold["runs"]["H30:h1.1_sweep"] = HB.summary(r[hm])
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
