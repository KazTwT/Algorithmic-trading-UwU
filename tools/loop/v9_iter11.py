"""V9 research loop — iteration 11 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H29 E2 risk — cap-respecting up-scale, vol target kept: the correlation
      up-scale is scaled by the four-cap headroom,
      m_eff = 1 + (m - 1) * expo(j), m = clip(0.28/rho, 0.5, hi),
      regime = G * m_eff, lev = 3.5 * hi, vol_look = 60, hi in {1.10, 1.15, 1.20}.
  H30 E2 risk — cap-respecting up-scale, vol-target-free: same with vol_look = 20.
  H31 E2 risk — combination rule (iteration 4): the idle-cash T-bill sweep on the
      two gate-clearing candidates of iterations 9 and 10 (H26 h1.1, H25 h1.1).
  H32 E2 risk — c_ref / lo neighbourhood at the H30 hi 1.10 point:
      c_ref 0.26 / 0.30 and lo 0.4 / 0.6.

expo(j) is the four-cap multiplier the headline book applies at decision date j
(HB.caps_expo()(j, 1.0), the product of the four beta caps on the 2.50x uncapped
book's beta path).  When no cap binds (expo = 1) the up-scale is unchanged; when
the caps bind the up-scale is proportionally reduced; the de-gross side (m < 1)
is unchanged.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter11.json and appends every trial to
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

OUT = os.path.join(HB.RESULTS, "v9_iter11.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 11, "base": base_m, "runs": {}, "trials": []}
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
            iteration=11, source=f"v9_iter11_{group}", name=name,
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

    # ---- the correlation state and the four-cap expo at every rebalance ---- #
    rho = rho_at_plans(plans0, ARGS[11], C.index)
    dates = C.index
    ex = pd.Series({
        dt: float(expo(int(np.searchsorted(dates.values, np.datetime64(dt))), 1.0))
        for dt in plans0
    }).sort_index()
    exv = ex.reindex(rho.index).fillna(1.0)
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
        "share_lt05": round(float((ex < 0.5).mean()), 3),
        "covid_2020_02_18": round(float(ex.get(pd.Timestamp("2020-02-18"), np.nan)), 4),
    }
    print(f"rho n={len(rho)}/{len(plans0)} mean {rho.mean():.4f} "
          f"median {rho.median():.4f}", flush=True)
    print(f"expo mean {ex.mean():.4f} share<1 {(ex < 1 - 1e-9).mean():.3f} "
          f"2020-02-18 {out['expo']['covid_2020_02_18']}", flush=True)

    def picks_unchanged(plans):
        if set(plans) != set(plans0):
            return False
        return all(list(plans[k].index) == list(plans0[k].index) for k in plans0)

    def m_expo(c_ref, hi, lo=0.5):
        """m = clip(c_ref/rho, lo, hi) with the up-scale scaled by the cap headroom."""
        m = m_series(rho, G.index, c_ref, lo, hi)
        mv = m.loc[rho.index].to_numpy()
        m.loc[rho.index] = 1.0 + (mv - 1.0) * exv.to_numpy()
        return m

    def run(group, name, m, hi, vol_look, sweep=False, extra=None, scale=1.0):
        plans = {}
        kw = dict(regime=G * scale * m, lev=3.5 * hi, vol_look=vol_look, plans=plans)
        if sweep:
            kw.update(rf=rf, rf_positive_only=True)
        r, _, info = HB.headline(**kw)
        assert picks_unchanged(plans), "the picks path changed"
        mv = m.loc[rho.index]
        ex_ = {"hi": hi, "vol_look": vol_look, "sweep": bool(sweep),
               "regime_scale": scale,
               "mean_m": round(float(mv.mean()), 4),
               "share_lo": round(float((mv <= 0.5 + 1e-12).mean()), 3),
               "share_hi": round(float((mv >= hi - 1e-12).mean()), 3)}
        if extra:
            ex_.update(extra)
        return record(group, name, r, info, extra=ex_)

    rf = HB.bill_rates(C.index)

    # ---- H29 cap-respecting up-scale, vol target kept ---------------------- #
    for hi in (1.10, 1.15, 1.20):
        run("H29", f"h{hi}", m_expo(0.28, hi), hi, 60)

    # ---- H30 cap-respecting up-scale, vol-target-free ---------------------- #
    for hi in (1.10, 1.15, 1.20):
        run("H30", f"h{hi}", m_expo(0.28, hi), hi, 20, scale=3.5)

    # ---- H31 combination rule: idle-cash sweep on the gate-clearing pair --- #
    run("H31", "H26_h1.1_sw", m_series(rho, G.index, 0.28, 0.5, 1.10), 1.10, 60,
        sweep=True, extra={"c_ref": 0.28, "lo": 0.5})
    run("H31", "H25_h1.1_sw", m_series(rho, G.index, 0.28, 0.5, 1.10), 1.10, 20,
        sweep=True, extra={"c_ref": 0.28, "lo": 0.5}, scale=3.5)

    # ---- H32 c_ref / lo neighbourhood at the H30 hi 1.10 point ------------- #
    for c_ref in (0.26, 0.30):
        run("H32", f"c{c_ref}", m_expo(c_ref, 1.10), 1.10, 20,
            extra={"c_ref": c_ref, "lo": 0.5}, scale=3.5)
    for lo in (0.4, 0.6):
        run("H32", f"lo{lo}", m_expo(0.28, 1.10, lo), 1.10, 20,
            extra={"c_ref": 0.28, "lo": lo}, scale=3.5)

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 11]
    led["trials"].extend(out["trials"])
    led["iteration"] = 11
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
