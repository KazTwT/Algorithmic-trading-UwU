"""V9 research loop — iteration 6 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H17 E5 execution — leverage cadence: re-target gross every session (lev_daily)
      or every 2nd session (lev_2) while names change only on the 5-session grid.
      Off-grid sessions keep the current holdings and their relative weights, so
      only the gross (gate x vol target x caps) is re-targeted.
  H18 E3 weighting — equal risk contribution: weight the picks by the ERC fixed
      point on the 60-day (erc60) / 120-day (erc120) covariance.
  H19 E2 risk — vol-target window: vol_look 20 / 40 / 120 instead of 60.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter6.json and appends every trial to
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
from sharpe_lab import RET  # noqa: E402
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter6.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")

I0 = int(np.searchsorted(HB.C.index.values, np.datetime64(V8.START)))


# --------------------------------------------------------------------------- #
# H17 — leverage cadence
# --------------------------------------------------------------------------- #
def force_series(every):
    """force_rebal[j] = True every `every` sessions (j = i - 1 is the decision)."""
    idx = HB.C.index
    if every == 1:
        return pd.Series(True, index=idx)
    i = np.arange(len(idx))
    return pd.Series(((i - I0) % every) == 0, index=idx)


def lev_cadence(every=1, look=60):
    """Off-grid sessions keep the holdings and their relative weights."""
    state = {}
    base_sel = HB._sel()

    def sel(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        state["pos"] = dict(pos)
        i = j + 1
        on_grid = (i - I0 - 1) % V8.REBAL == 0
        if on_grid or not pos:
            state["grid"] = True
            return base_sel(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n)
        held = list(pos)
        win = RET.iloc[max(0, j - look):j][held]
        if not np.isfinite(win.to_numpy()).all():
            state["grid"] = True
            return base_sel(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n)
        state["grid"] = False
        return held

    def wfn(picks, j, atrp, C, V):
        if state.get("grid"):
            return pd.Series(1.0 / max(1, len(picks)), index=picks)
        pos = state["pos"]
        tot = sum(pos.values())
        if tot <= 0:
            return pd.Series(1.0 / max(1, len(picks)), index=picks)
        return pd.Series({t: pos[t] / tot for t in picks})

    return sel, wfn


# --------------------------------------------------------------------------- #
# H18 — equal risk contribution weights
# --------------------------------------------------------------------------- #
def erc_solve(cov, iters=100):
    """ERC weights: minimise 0.5 w'Sw - (1/n) sum log w_i (Newton, backtracking)."""
    n = len(cov)
    w = np.full(n, 1.0 / n)

    def f(x):
        return 0.5 * x @ cov @ x - np.mean(np.log(x))

    for _ in range(iters):
        g = cov @ w - (1.0 / n) / w
        if np.max(np.abs(g)) < 1e-14:
            break
        H = cov + np.diag((1.0 / n) / w ** 2)
        d = np.linalg.solve(H, -g)
        t = 1.0
        while t > 1e-12:
            wn = w + t * d
            if (wn > 0).all() and f(wn) <= f(w) + 1e-4 * t * (g @ d):
                break
            t *= 0.5
        w = wn
    return w


def erc_w(look=60):
    """w_i ~ 1/(Sigma w)_i fixed point on the trailing covariance of the picks."""
    def f(picks, j, atrp, C, V):
        n = len(picks)
        if n <= 1:
            return pd.Series(1.0, index=picks)
        win = RET.iloc[max(0, j - look):j][picks]
        cov = win.cov().to_numpy()
        return pd.Series(erc_solve(cov), index=picks)

    return f


def erc_check(look=60):
    """Max relative deviation of the risk contributions on a few sample dates."""
    worst = 0.0
    for j in (400, 900, 1400, 1900, 2300):
        win = RET.iloc[max(0, j - look):j]
        ok = [c for c in win.columns if np.isfinite(win[c].to_numpy()).all()][:4]
        cov = win[ok].cov().to_numpy()
        w = erc_solve(cov)
        rc = w * (cov @ w)
        rc = rc / rc.sum()
        worst = max(worst, float(np.max(np.abs(rc - 0.25)) / 0.25))
    return worst


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 6, "base": base_m, "runs": {}, "trials": []}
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
            iteration=6, source=f"v9_iter6_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:12s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  to {m.get('turnover_per_rebal', 0):.3f}  "
              f"to/yr {m.get('turnover_annual', 0):.1f}  "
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

    # ---- H17 leverage cadence ---------------------------------------------- #
    for every, name in ((1, "lev_daily"), (2, "lev_2")):
        sel, wfn = lev_cadence(every)
        fr = force_series(every)
        r, _, info = HB.headline(force_rebal=fr, sel=sel, weight_fn=wfn)
        record("H17", name, r, info,
               extra={"cadence": every, "forced_dates": int(fr.loc[base.index].sum())})

    # ---- H18 equal risk contribution --------------------------------------- #
    out["erc_check_max_rel_dev"] = round(erc_check(60), 6)
    print(f"erc fixed-point max rel dev = {out['erc_check_max_rel_dev']:.2e}", flush=True)
    for look in (60, 120):
        r, _, info = HB.headline(weight_fn=erc_w(look))
        record("H18", f"erc{look}", r, info, extra={"cov_look": look})

    # ---- H19 vol-target window --------------------------------------------- #
    for k in (20, 40, 120):
        r, _, info = HB.headline(vol_look=k)
        record("H19", f"vol{k}", r, info, extra={"vol_look": k})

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 6]
    led["trials"].extend(out["trials"])
    led["iteration"] = 6
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
