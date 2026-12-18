"""
V8 research Sharpe, approximate annual SE, block-bootstrap CI, sub-period
stability and a normal-null benchmark for the assumed number of trials.

Output: results/sharpe_ci.json
"""
import os
import sys
import json
import numpy as np
from statistics import NormalDist

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from ens_final import final_curve
from honest_ladder import stationary_idx

N_TRIALS = 60          # rough count of distinct configs evaluated to reach this one
N_BOOT = 2000
SEED = 11


def ann_sharpe(r):
    r = np.asarray(r, dtype=float)
    s = r.std(ddof=1)
    if s <= 0:
        return 0.0
    return float(r.mean() / s * np.sqrt(252.0))


def summarize(r):
    T = len(r) / 252.0
    sr = ann_sharpe(r.values)

    out = {"sharpe": sr, "years": T, "n_days": len(r)}

    # Original approximation treating years as independent Gaussian draws.
    se = float(np.sqrt((1.0 + sr ** 2 / 2.0) / T))
    out["se_analytic"] = se
    out["ci95_analytic"] = [sr - 1.96 * se, sr + 1.96 * se]

    # stationary block bootstrap CI
    rng = np.random.default_rng(SEED)
    arr = r.values
    boots = np.empty(N_BOOT)
    for b in range(N_BOOT):
        idx = stationary_idx(len(arr), rng)
        boots[b] = ann_sharpe(arr[idx])
    out["boot_median"] = float(np.median(boots))
    out["boot_p5"] = float(np.percentile(boots, 5))
    out["boot_p95"] = float(np.percentile(boots, 95))
    out["boot_pct_negative"] = float((boots <= 0).mean())

    # sub-period stability
    half = len(r) // 2
    out["h1"] = dict(start=str(r.index[0].date()), end=str(r.index[half - 1].date()),
                     sharpe=ann_sharpe(r.values[:half]))
    out["h2"] = dict(start=str(r.index[half].date()), end=str(r.index[-1].date()),
                     sharpe=ann_sharpe(r.values[half:]))
    yr = {}
    for y, g in r.groupby(r.index.year):
        if len(g) > 60:
            yr[int(y)] = round(ann_sharpe(g.values), 3)
    out["by_year"] = yr

    # Approximate standardized excess over the expected max of independent normals.
    q = NormalDist().inv_cdf
    g = 0.5772156649
    e_max = (1 - g) * q(1 - 1.0 / N_TRIALS) + g * q(1 - 1.0 / (N_TRIALS * np.e))
    out["n_trials"] = N_TRIALS
    out["expected_max_null_sharpe"] = float(e_max * se)
    out["null_max_z"] = float((sr - e_max * se) / se)
    return out


def main():
    eq, _ = final_curve()
    r = V8.sample_returns(eq)
    out = summarize(r)
    sr, T, se = out["sharpe"], out["years"], out["se_analytic"]

    print("sharpe            %.3f  over %.2f yrs (%d days)" % (sr, T, len(r)))
    print("analytic SE       %.3f   -> 95%% CI [%.2f, %.2f]" % (se, sr - 1.96 * se, sr + 1.96 * se))
    print("block bootstrap   median %.3f  [%.3f, %.3f]  P(SR<=0) = %.1f%%"
          % (out["boot_median"], out["boot_p5"], out["boot_p95"], out["boot_pct_negative"] * 100))
    print("half 1 %s..%s  %.3f" % (out["h1"]["start"], out["h1"]["end"], out["h1"]["sharpe"]))
    print("half 2 %s..%s  %.3f" % (out["h2"]["start"], out["h2"]["end"], out["h2"]["sharpe"]))
    print("by year:", " ".join("%d:%.2f" % (k, v) for k, v in sorted(out["by_year"].items())))
    print("expected max of %d null trials  %.3f" % (N_TRIALS, out["expected_max_null_sharpe"]))
    print("normal-null z score   %.3f" % out["null_max_z"])

    with open(os.path.join(os.path.dirname(HERE), "..", "results", "sharpe_ci.json"), "w") as fh:
        json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()
