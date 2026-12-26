"""V9 research loop — iteration 7 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H20 E5 leverage — constant leverage (vol-target-free): the vol target's rare
      de-lever is worth nothing.  A constant multiplier k on the gate x caps
      book at matched risk beats the vol-targeted book.
      HB.headline(lev=k*3.5, regime=G*k, vol_look=20): vol_look=20 skips the
      vol target (the len(look) > 20 guard), regime=G*k sets gross = k*G, and
      lev=k*3.5 raises the ceiling and the per-name cap so the constant
      multiplier is not clipped.  k in {3.3, 3.5, 3.7} brackets the matched-risk
      point k = 1.485 / 0.4315 = 3.44.
  H21 E4 leverage — gate power: the linear gate ramp mis-allocates leverage
      across the vote states.  HB.headline(regime=G**p) for p in {0.5, 2.0};
      the vol target, caps, ceiling and grid are unchanged.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter7.json and appends every trial to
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
from sharpe_lab import G  # noqa: E402
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter7.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 7, "base": base_m, "runs": {}, "trials": []}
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
            iteration=7, source=f"v9_iter7_{group}", name=name,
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
    r0, _, _ = HB.headline()
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the default path changed"

    # ---- H20 constant leverage (vol-target-free) --------------------------- #
    for k in (3.3, 3.5, 3.7):
        r, _, info = HB.headline(lev=k * 3.5, regime=G * k, vol_look=20)
        record("H20", f"k{k}", r, info, extra={"k": k, "lev": k * 3.5})

    # ---- H21 gate power ----------------------------------------------------- #
    for p in (0.5, 2.0):
        r, _, info = HB.headline(regime=G ** p)
        record("H21", f"p{p}", r, info, extra={"p": p})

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 7]
    led["trials"].extend(out["trials"])
    led["iteration"] = 7
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
