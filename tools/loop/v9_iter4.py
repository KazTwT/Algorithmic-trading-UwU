"""V9 research loop — iteration 4 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H11 E5 execution — band fine grid: the iteration-2 band near-miss is a
      plateau, not a spike (band 3/4/5/6/7/8% of NAV).  Reopening rule: the
      axis reopens only if >=3 adjacent band values all clear B1/B2/B4 and the
      bootstrap gate; otherwise it is closed permanently.
  H12 E3 weighting — rank tilt: w_k ~ 1 + lambda*(n-1-k)/(n-1) in descending
      comp order at the decision date ("let winners run"), lambda 1/2/3.
  H13 E5 execution — partial rebalance: w_adj = w_cur + alpha*(w_target - w_cur)
      at each rebalance, alpha 0.5/0.75.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter4.json and appends every trial to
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
import v8_trend as V8  # noqa: E402
from sharpe_lab import COMP  # noqa: E402
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402
from v9_iter2 import band_build  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter4.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


# --------------------------------------------------------------------------- #
# H12 — rank-tilted weighting
# --------------------------------------------------------------------------- #
def rank_tilt(lam):
    """w_k ~ 1 + lam*(n-1-k)/(n-1), k = 0..n-1 in descending comp order."""

    def f(picks, j, atrp, C_, V_):
        n = len(picks)
        if n <= 1:
            return pd.Series(1.0, index=picks)
        row = COMP.iloc[j][picks].astype(float)
        order = list(row.sort_values(ascending=False).index)
        w = {t: 1.0 + lam * (n - 1 - k) / (n - 1) for k, t in enumerate(order)}
        return pd.Series(w, index=picks)

    return f


# --------------------------------------------------------------------------- #
# H13 — partial rebalance (patches V8.size_targets for one build)
# --------------------------------------------------------------------------- #
def partial_build(alpha):
    """Move only ``alpha`` of the way from the current weight to the target."""
    orig = V8.size_targets

    def f(pos, pv, weights, cost_bps, *, max_lev=None):
        limit = V8.MAX_LEV if max_lev is None else max_lev
        cur = {t: float(d) / pv for t, d in pos.items()}
        adj = {}
        for t in sorted(set(weights.index) | set(cur)):
            wt = float(weights.get(t, 0.0))
            wc = cur.get(t, 0.0)
            adj[t] = wc + alpha * (wt - wc)
        s = sum(adj.values())
        if s > limit:
            k = limit / s * (1.0 - 1e-12)
            adj = {t: v * k for t, v in adj.items()}
        return orig(pos, pv, pd.Series(adj, dtype=float), cost_bps, max_lev=max_lev)

    V8.size_targets = f
    try:
        return HB.headline()
    finally:
        V8.size_targets = orig


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 4, "base": base_m, "runs": {}, "trials": []}
    dev_mask = base.index <= pd.Timestamp(DEV_END)

    def record(group, name, r, info=None, extra=None):
        m = evaluate(r, base)
        m["bar"] = bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if info is not None:
            m["turnover_per_rebal"] = round(float(info["turnover_per_rebal"]), 4)
            m["avg_gross"] = round(float(info["avg_gross"]), 4)
            m["avg_lev"] = round(float(info["avg_lev"]), 4)
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=4, source=f"v9_iter4_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:14s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  to {m.get('turnover_per_rebal', 0):.3f}  "
              f"pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the default path must be unchanged ----------------------------- #
    HB.caps_expo()  # cache the unbanded caps before any size_targets patch
    r0, _, _ = HB.headline()
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the default path changed"

    # ---- H11 band fine grid ------------------------------------------------ #
    for b in (0.03, 0.04, 0.05, 0.06, 0.07, 0.08):
        r, _, info = band_build(b)
        record("H11", f"band{int(round(b * 100))}", r, info)

    # ---- H12 rank tilt ------------------------------------------------------ #
    for lam in (1, 2, 3):
        r, _, info = HB.headline(weight_fn=rank_tilt(lam))
        record("H12", f"tilt{lam}", r, info, extra={"lambda": lam})

    # ---- H13 partial rebalance --------------------------------------------- #
    for a in (0.5, 0.75):
        r, _, info = partial_build(a)
        record("H13", f"alpha{a}", r, info, extra={"alpha": a})

    # ---- neighbourhood summary --------------------------------------------- #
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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 4]
    led["trials"].extend(out["trials"])
    led["iteration"] = 4
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
