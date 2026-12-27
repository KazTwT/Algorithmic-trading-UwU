"""V9 research loop — iteration 12 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H33 E2 risk — drawdown-gated up-scale: the correlation up-scale is switched off
      while the base book is in a drawdown deeper than ``thr``:
      m_eff = 1 + (m - 1) * expo(j) * gate(j), gate = 1{dd_base(j) >= -thr},
      m = clip(0.28/rho, 0.5, hi), regime = G * 3.5 * m_eff, lev = 3.5 * hi,
      vol_look = 20, thr in {0.15, 0.16, 0.18, 0.20} x hi in {1.10, 1.15, 1.20}.
  H34 E2 risk — c_ref / lo neighbourhood at the H33 centre: c_ref 0.26 / 0.30 and
      lo 0.4 / 0.6 at thr 0.18, hi 1.10.

dd_base(j) is the drawdown of the frozen four-cap headline book's equity at the close
of decision date j (equity / running max - 1, known at the decision date, no lookahead).
gate = 1 when dd_base(j) >= -thr, else 0: the up-scale (m > 1) is switched off in a
deep drawdown, the de-gross side (m < 1) is unchanged.  expo(j) is the four-cap
headroom of iteration 11 (HB.caps_expo()(j, 1.0)); the gate is applied after the expo
scaling.

Every build is one engine pass of the frozen four-cap headline recipe with a single
change.  Writes results/v9_iter12.json and appends every trial to
results/v9_trial_ledger.json.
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
from sharpe_lab import ARGS, C, G  # noqa: E402
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402
from v9_iter8 import m_series, rho_at_plans  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter12.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")

THRS = (0.15, 0.16, 0.18, 0.20)
HIS = (1.10, 1.15, 1.20)


def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 12, "base": base_m, "runs": {}, "trials": []}
    dev_mask = base.index <= pd.Timestamp(DEV_END)
    years = len(base) / 252.0

    def record(group, name, r, info=None, extra=None):
        m = evaluate(r, base)
        m["bar"] = bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if info is not None:
            m["turnover_per_rebal"] = round(float(info["turnover_per_rebal"]), 4)
            m["turnover_annual"] = round(
                float(info["turnover_per_rebal"]) * int(info["rebalances"]) / years, 3
            )
            m["avg_gross"] = round(float(info["avg_gross"]), 4)
            m["avg_lev"] = round(float(info["avg_lev"]), 4)
            m["rebalances"] = int(info["rebalances"])
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=12, source=f"v9_iter12_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:14s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  gross {m.get('avg_gross', 0):.3f}  "
              f"turn {m.get('turnover_per_rebal', 0):.4f}  "
              f"pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the default path must be unchanged ----------------------------- #
    expo = HB.caps_expo()
    plans0 = {}
    r0, _, _ = HB.headline(plans=plans0)
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the default path changed"

    # ---- the correlation state, the four-cap expo and the base drawdown ---- #
    rho = rho_at_plans(plans0, ARGS[11], C.index)
    dates = C.index
    ex = pd.Series({
        dt: float(expo(int(np.searchsorted(dates.values, np.datetime64(dt))), 1.0))
        for dt in plans0
    }).sort_index()
    exv = ex.reindex(rho.index).fillna(1.0)
    eqb = (1.0 + base).cumprod()
    ddb = eqb / eqb.cummax() - 1.0
    dd_at = ddb.reindex(rho.index).fillna(0.0)
    out["rho"] = {
        "n": int(len(rho)),
        "n_plans": int(len(plans0)),
        "mean": round(float(rho.mean()), 4),
        "median": round(float(rho.median()), 4),
    }
    out["expo"] = {
        "n": int(len(ex)),
        "mean": round(float(ex.mean()), 4),
        "share_lt1": round(float((ex < 1 - 1e-9).mean()), 3),
    }
    out["dd_base"] = {
        "n": int(len(dd_at)),
        "min": round(float(dd_at.min()), 4),
        "share_lt_015": round(float((dd_at < -0.15).mean()), 3),
        "share_lt_016": round(float((dd_at < -0.16).mean()), 3),
        "share_lt_018": round(float((dd_at < -0.18).mean()), 3),
        "share_lt_020": round(float((dd_at < -0.20).mean()), 3),
    }
    print(f"rho n={len(rho)}/{len(plans0)} mean {rho.mean():.4f} "
          f"median {rho.median():.4f}", flush=True)
    print(f"dd_base min {dd_at.min():.4f} share<-0.18 {(dd_at < -0.18).mean():.3f}",
          flush=True)

    def picks_unchanged(plans):
        if set(plans) != set(plans0):
            return False
        return all(list(plans[k].index) == list(plans0[k].index) for k in plans0)

    def m_gate(c_ref, hi, lo, thr):
        """m = clip(c_ref/rho, lo, hi), expo-scaled up-scale, then the drawdown gate."""
        m = m_series(rho, G.index, c_ref, lo, hi)
        mv = m.loc[rho.index].to_numpy()
        m.loc[rho.index] = 1.0 + (mv - 1.0) * exv.to_numpy()
        dd = dd_at.reindex(rho.index).to_numpy()
        gate = (dd >= -thr).astype(float)
        pre = m.loc[rho.index].to_numpy()
        m.loc[rho.index] = 1.0 + (pre - 1.0) * gate
        diag = {
            "share_gated": round(float((gate == 0).mean()), 3),
            "share_upscale_gated": round(float(((gate == 0) & (pre > 1.0)).mean()), 3),
            "n_gated": int((gate == 0).sum()),
        }
        return m, diag

    def run(group, name, m, hi, thr, c_ref, lo, diag):
        plans = {}
        r, _, info = HB.headline(regime=G * 3.5 * m, lev=3.5 * hi, vol_look=20,
                                 plans=plans)
        assert picks_unchanged(plans), "the picks path changed"
        mv = m.loc[rho.index]
        ex_ = {"hi": hi, "thr": thr, "c_ref": c_ref, "lo": lo, "vol_look": 20,
               "mean_m": round(float(mv.mean()), 4),
               "share_lo": round(float((mv <= lo + 1e-12).mean()), 3),
               "share_hi": round(float((mv >= hi - 1e-12).mean()), 3)}
        ex_.update(diag)
        return record(group, name, r, info, extra=ex_)

    # ---- H33 drawdown-gated up-scale: thr x hi grid ------------------------ #
    for thr in THRS:
        for hi in HIS:
            m, diag = m_gate(0.28, hi, 0.5, thr)
            run("H33", f"t{thr}_h{hi}", m, hi, thr, 0.28, 0.5, diag)

    # ---- H34 c_ref / lo neighbourhood at the H33 centre -------------------- #
    for c_ref in (0.26, 0.30):
        m, diag = m_gate(c_ref, 1.10, 0.5, 0.18)
        run("H34", f"c{c_ref}", m, 1.10, 0.18, c_ref, 0.5, diag)
    for lo in (0.4, 0.6):
        m, diag = m_gate(0.28, 1.10, lo, 0.18)
        run("H34", f"lo{lo}", m, 1.10, 0.18, 0.28, lo, diag)

    # ---- neighbourhood summary ---------------------------------------------- #
    out["neighbourhood"] = {
        k: {"cagr": m["cagr"], "sharpe": m["sharpe"], "maxdd": m["maxdd"],
            "p5": m["boot"]["p5"], "all_pass": m["bar"]["all_pass"]}
        for k, m in out["runs"].items()
    }

    # ---- dev-window screen (holdout NOT read) ------------------------------ #
    out["dev_window"] = {"end": DEV_END, "n": int(dev_mask.sum()),
                         "base": HB.summary(base[dev_mask])}
    out["elapsed_s"] = round(time.time() - t0, 1)

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT} ({time.time() - t0:.0f}s)", flush=True)

    # ---- ledger: append, never overwrite ----------------------------------- #
    if os.path.exists(LEDGER):
        with open(LEDGER) as fh:
            led = json.load(fh)
    else:
        led = {"iteration": 1, "trials": []}
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 12]
    led["trials"].extend(out["trials"])
    led["iteration"] = 12
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
