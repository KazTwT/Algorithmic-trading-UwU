"""V9 research loop — iteration 9 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H24 E2 risk — correlation-conditioned gross, milder de-gross: H23's
      de-gross-only overlay with c_ref 0.30 / 0.32 / 0.34 keeps the bootstrap
      gate and clears B1 while keeping B2.
      HB.headline(regime=G*m, lev=3.5, vol_look=60), m = clip(c_ref/rho, 0.5, 1.0).
  H25 E2 risk — correlation-conditioned gross, smaller up-scale: H22's
      vol-target-free version with hi 1.10 / 1.15 / 1.20 at c_ref 0.28 keeps
      the bootstrap gate and clears B2 while keeping B1.
      HB.headline(lev=3.5*hi, regime=G*3.5*m, vol_look=20),
      m = clip(0.28/rho, 0.5, hi).

rho_j = mean pairwise correlation of the picks' 60-day returns
(ret.iloc[j-60:j], the vol target's own window) at the decision date j.  The
picks path is unchanged by the multiplier and the script asserts it.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter9.json and appends every trial to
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

OUT = os.path.join(HB.RESULTS, "v9_iter9.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 9, "base": base_m, "runs": {}, "trials": []}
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
            iteration=9, source=f"v9_iter9_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:12s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  gross {m.get('avg_gross', 0):.3f}  "
              f"pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the default path must be unchanged ----------------------------- #
    HB.caps_expo()
    plans0 = {}
    r0, _, _ = HB.headline(plans=plans0)
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the default path changed"

    # ---- the correlation state at every rebalance -------------------------- #
    rho = rho_at_plans(plans0, ARGS[11], C.index)
    out["rho"] = {
        "n": int(len(rho)),
        "n_plans": int(len(plans0)),
        "mean": round(float(rho.mean()), 4),
        "median": round(float(rho.median()), 4),
    }
    print(f"rho n={len(rho)}/{len(plans0)} mean {rho.mean():.4f} "
          f"median {rho.median():.4f}", flush=True)

    def picks_unchanged(plans):
        if set(plans) != set(plans0):
            return False
        return all(list(plans[k].index) == list(plans0[k].index) for k in plans0)

    # ---- H24 milder de-gross, vol target kept ------------------------------ #
    for c_ref in (0.30, 0.32, 0.34):
        m = m_series(rho, G.index, c_ref, 0.5, 1.0)
        plans = {}
        r, _, info = HB.headline(regime=G * m, lev=3.5, vol_look=60, plans=plans)
        assert picks_unchanged(plans), "the picks path changed"
        mv = m.loc[rho.index]
        record("H24", f"c{c_ref}", r, info, extra={
            "c_ref": c_ref, "lo": 0.5, "hi": 1.0,
            "mean_m": round(float(mv.mean()), 4),
            "share_lo": round(float((mv <= 0.5 + 1e-12).mean()), 3),
            "share_hi": round(float((mv >= 1.0 - 1e-12).mean()), 3),
        })

    # ---- H25 smaller up-scale, vol-target-free ------------------------------ #
    for hi in (1.10, 1.15, 1.20):
        m = m_series(rho, G.index, 0.28, 0.5, hi)
        plans = {}
        r, _, info = HB.headline(lev=3.5 * hi, regime=G * 3.5 * m,
                                 vol_look=20, plans=plans)
        assert picks_unchanged(plans), "the picks path changed"
        mv = m.loc[rho.index]
        record("H25", f"h{hi}", r, info, extra={
            "c_ref": 0.28, "lo": 0.5, "hi": hi,
            "mean_m": round(float(mv.mean()), 4),
            "share_lo": round(float((mv <= 0.5 + 1e-12).mean()), 3),
            "share_hi": round(float((mv >= hi - 1e-12).mean()), 3),
        })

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 9]
    led["trials"].extend(out["trials"])
    led["iteration"] = 9
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
