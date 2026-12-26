"""V9 research loop — iteration 3 (pre-registered 2026-12-26).

Hypotheses (docs/v9_research_decision.md, pre-registered before the results were read):

  H9  E5 vol estimator re-test: EWMA20 / EWMA40 / asymmetric max(EWMA20, 60d)
      at the base ``vol_look=60`` (iteration 1 ran all three at 120 — confounded)
  H10 E6 idiosyncratic-vol parity re-test: w ~ 1/sigma_i of the residual return
      vs SPY (beta over ``beta_look``, residual std over ``resid_look``),
      primary (60, 60) with neighbourhood (120, 60) and (60, 120)

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter3.json and appends every trial to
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
import v9_iter1 as I1  # noqa: E402
from sharpe_lab import RET, SPY  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter3.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")
DEV_END = I1.DEV_END

SPY_R = SPY.pct_change()


# --------------------------------------------------------------------------- #
# H10 — true idiosyncratic-vol parity
# --------------------------------------------------------------------------- #
def idio_w_true(beta_look=60, resid_look=60):
    """w ~ 1/sigma of the residual return vs SPY (true idiosyncratic vol).

    beta_i = cov(r_i, r_spy) / var(r_spy) over the trailing ``beta_look``
    sessions; e_i = r_i - beta_i * r_spy over the trailing ``resid_look``
    sessions; sigma_i = std(e_i); w_i = 1 / sigma_i.
    """

    def f(picks, j, atrp, C_, V_):
        n = len(picks)
        b0 = max(0, j - beta_look)
        x = SPY_R.iloc[b0:j].to_numpy(dtype=float)
        R = RET.iloc[b0:j][picks].to_numpy(dtype=float)
        beta = np.zeros(n)
        for k in range(n):
            y = R[:, k]
            ok = np.isfinite(x) & np.isfinite(y)
            if ok.sum() > 2:
                xm, ym = x[ok], y[ok]
                vx = float(np.var(xm, ddof=1))
                if vx > 0:
                    beta[k] = float(np.cov(xm, ym, ddof=1)[0, 1] / vx)
        r0 = max(0, j - resid_look)
        x2 = SPY_R.iloc[r0:j].to_numpy(dtype=float)
        R2 = RET.iloc[r0:j][picks].to_numpy(dtype=float)
        e = R2 - np.outer(x2, beta)
        sd = np.full(n, np.nan)
        for k in range(n):
            col = e[:, k]
            ok = np.isfinite(col)
            if ok.sum() > 1:
                sd[k] = float(np.std(col[ok], ddof=1))
        med = float(np.nanmedian(sd)) if np.isfinite(sd).any() else np.nan
        if not np.isfinite(med) or med <= 0:
            return pd.Series(1.0, index=picks)
        sd = np.where(np.isfinite(sd) & (sd > 0), sd, med)
        return pd.Series(1.0 / sd, index=picks)

    return f


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = I1.evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 3, "base": base_m, "runs": {}, "trials": []}
    dev_mask = base.index <= pd.Timestamp(DEV_END)

    def record(group, name, r, info=None, extra=None):
        m = I1.evaluate(r, base)
        m["bar"] = I1.bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if info is not None:
            m["turnover_per_rebal"] = round(float(info["turnover_per_rebal"]), 4)
            m["avg_gross"] = round(float(info["avg_gross"]), 4)
            m["avg_lev"] = round(float(info["avg_lev"]), 4)
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=3, source=f"v9_iter3_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:22s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  to {m.get('turnover_per_rebal', 0):.3f}  "
              f"pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the default path must be unchanged ----------------------------- #
    r0, _, _ = HB.headline()
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the default path changed"

    # ---- H9 vol estimator at the base vol_look=60 -------------------------- #
    for name, fn in (
        ("ewma20", I1.ewma_fn(20)),
        ("ewma40", I1.ewma_fn(40)),
        ("asym20_60", I1.asym_fn),
    ):
        r, _, info = HB.headline(vol_fn=fn, vol_look=60)
        record("H9", name, r, info, extra={"vol_look": 60})

    # ---- H10 true idiosyncratic-vol parity --------------------------------- #
    for bl, rl in ((60, 60), (120, 60), (60, 120)):
        r, _, info = HB.headline(weight_fn=idio_w_true(bl, rl))
        record("H10", f"idio_b{bl}_r{rl}", r, info,
               extra={"beta_look": bl, "resid_look": rl})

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
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 3]
    led["trials"].extend(out["trials"])
    led["iteration"] = 3
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
