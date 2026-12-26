"""V9 research loop — iteration 5 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H14 E5 execution — gate-crossing rebalance trigger: rebalance off-grid when
      the regime vote crosses 0.5 (de-risk on the way down, re-risk on the way
      up) instead of waiting for the 5-session grid.  Variants: down / up / both.
  H15 E3 selection — correlation-aware selection: skip a candidate whose 60-day
      return correlation with an already-picked name exceeds rho (0.8 / 0.9),
      filling from the next-ranked name.
  H16 E4 regime — smoothed gate: replace the 11-window vote G with its 5-day /
      10-day mean to cut whipsaw.

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter5.json and appends every trial to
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
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter5.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


# --------------------------------------------------------------------------- #
# H14 — gate-crossing rebalance trigger
# --------------------------------------------------------------------------- #
def gate_crossings(kind):
    """force_rebal series: True on the decision date where G crosses 0.5."""
    g = HB.G
    prev = g.shift(1)
    down = (prev >= 0.5) & (g < 0.5)
    up = (prev < 0.5) & (g >= 0.5)
    if kind == "down":
        fr = down
    elif kind == "up":
        fr = up
    elif kind == "both":
        fr = down | up
    else:  # pragma: no cover
        raise ValueError(kind)
    return fr.fillna(False).astype(bool)


# --------------------------------------------------------------------------- #
# H15 — correlation-aware selection
# --------------------------------------------------------------------------- #
def corr_sel(rho, look=60):
    """select_names with a 60-day correlation filter on the new names."""
    cache = {}

    def f(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        if not (C.iloc[j].gt(0) & V.iloc[j].gt(0)).any():
            raise ValueError(f"No market data on {C.index[j].date()}")
        row = comp.iloc[j]
        elig = row.notna() & (C.iloc[j] > sma200.iloc[j]) & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
        elig &= (atrp.iloc[j] > 0) & (V.iloc[j] > 0)
        if member is not None:
            elig &= member.iloc[j]
        ranked = row[elig].sort_values(ascending=False).index
        keep = [t for t in pos if t in ranked[:V8.RANK_BUFFER]]
        chosen = list(keep)
        if len(chosen) < top_n:
            if "ret" not in cache:
                cache["ret"] = C.pct_change()
            win = cache["ret"].iloc[max(0, j - look):j]
            for t in ranked:
                if len(chosen) >= top_n:
                    break
                if t in chosen:
                    continue
                ok = True
                for u in chosen:
                    c = win[t].corr(win[u])
                    if np.isfinite(c) and c > rho:
                        ok = False
                        break
                if ok:
                    chosen.append(t)
        return chosen[:top_n]

    return f


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 5, "base": base_m, "runs": {}, "trials": []}
    dev_mask = base.index <= pd.Timestamp(DEV_END)

    def record(group, name, r, info=None, extra=None):
        m = evaluate(r, base)
        m["bar"] = bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if info is not None:
            m["turnover_per_rebal"] = round(float(info["turnover_per_rebal"]), 4)
            m["avg_gross"] = round(float(info["avg_gross"]), 4)
            m["avg_lev"] = round(float(info["avg_lev"]), 4)
            m["rebalances"] = int(info["rebalances"])
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=5, source=f"v9_iter5_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:12s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  to {m.get('turnover_per_rebal', 0):.3f}  "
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

    # ---- H14 gate-crossing rebalance trigger ------------------------------- #
    for kind in ("down", "up", "both"):
        fr = gate_crossings(kind)
        r, _, info = HB.headline(force_rebal=fr)
        record("H14", f"gate_{kind}", r, info,
               extra={"forced_dates": int(fr.loc[base.index].sum())})

    # ---- H15 correlation-aware selection ----------------------------------- #
    for rho in (0.8, 0.9):
        r, _, info = HB.headline(sel=corr_sel(rho))
        record("H15", f"corr{int(round(rho * 100))}", r, info, extra={"rho": rho})

    # ---- H16 smoothed gate -------------------------------------------------- #
    for k in (5, 10):
        r, _, info = HB.headline(regime=HB.G.rolling(k).mean())
        record("H16", f"gate_ma{k}", r, info, extra={"ma": k})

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 5]
    led["trials"].extend(out["trials"])
    led["iteration"] = 5
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
