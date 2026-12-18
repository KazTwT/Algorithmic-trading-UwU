"""Liability-driven sizing: the tuition dates are known, so should the risk be?

Every lever tested so far optimises the return series. But the objective is not
Sharpe, it is paying 8 dated $50k bills. That is a liability-matching problem,
and the standard answer is a glide path: as a payment approaches, move the money
that payment needs into cash so a drawdown cannot eat it.

This takes the audited delivered return series and runs the same stationary
block bootstrap under three families of policy:

  base       100% strategy throughout
  glide_H    liability-driven de-risk: capital locked for any payment due within
             H months ramps linearly into cash (0% return)
  bucket_b   always hold b semesters of tuition in cash

It also solves for the constant CAGR that exactly funds the plan, and sweeps the
payment size to show what the strategy can actually support.

Writes results/liability.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ens_final as EF
from honest_ladder import stationary_idx, CAPITAL, PAYMENT, N_PAY, GROWTH_YRS

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "liability.json")
STEP = 126
N_BOOT = 2000
SEED = 11


def schedule():
    grow = int(round(GROWTH_YRS * 252))
    total = grow + STEP * N_PAY
    return grow, total, list(range(grow, total, STEP))


def simulate(r, policy, payment=PAYMENT, n_boot=N_BOOT, seed=SEED):
    """Return (survival, median_final, p10_final, mean_strategy_weight)."""
    grow, total, due = schedule()
    due_set = set(due)
    n = len(r)
    rng = np.random.default_rng(seed)
    ok = 0
    finals = np.empty(n_boot)
    wsum = 0.0
    for b in range(n_boot):
        path = r[stationary_idx(n, rng, length=total)]
        cap = CAPITAL
        alive = True
        for t in range(1, total + 1):
            if policy == "base":
                w = 1.0
            elif policy.startswith("glide"):
                hd = int(policy.split("_")[1]) * 21
                locked = 0.0
                for d in due:
                    if t <= d <= t + hd:
                        locked += payment * (1.0 - (d - t) / hd)
                w = min(1.0, max(0.0, 1.0 - locked / cap)) if cap > 0 else 0.0
            else:  # bucket_b
                b_sem = int(policy.split("_")[1])
                w = min(1.0, max(0.0, 1.0 - b_sem * payment / cap)) if cap > 0 else 0.0
            wsum += w
            cap *= 1.0 + w * path[t - 1]
            if t in due_set:
                if cap < payment:
                    alive = False
                    break
                cap -= payment
        finals[b] = cap if alive else 0.0
        ok += int(alive)
    return (ok / n_boot, float(np.median(finals)), float(np.percentile(finals, 10)),
            wsum / (n_boot * total))


def breakeven_cagr(payment=PAYMENT):
    """Constant annual return that exactly funds the plan."""
    grow, total, due = schedule()
    due_set = set(due)

    def ends_ok(g):
        d = (1.0 + g) ** (1.0 / 252.0) - 1.0
        cap = CAPITAL
        for t in range(1, total + 1):
            cap *= 1.0 + d
            if t in due_set:
                cap -= payment
        return cap >= 0

    lo, hi = -0.5, 3.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if ends_ok(mid):
            hi = mid
        else:
            lo = mid
    return hi


def main():
    eq, _ = EF.final_curve()
    r = np.asarray(EF.V8.sample_returns(eq), dtype=float)
    print("returns: %d  mean %.5f  sd %.5f" % (len(r), r.mean(), r.std()))

    policies = ["base", "glide_6", "glide_12", "glide_18", "glide_24", "glide_36",
                "bucket_1", "bucket_2"]
    rows = []
    print("\n%-9s %7s %9s %9s %7s" % ("policy", "surv", "med_final", "p10_final", "avg_w"))
    for p in policies:
        s, med, p10, w = simulate(r, p)
        rows.append(dict(policy=p, survival=s, median_final=med, p10_final=p10, avg_w=w))
        print("%-9s %6.1f%% %9.0f %9.0f %6.1f%%" % (p, s * 100, med, p10, w * 100))

    print("\npayment sweep (survival)")
    sizes = [25_000, 30_000, 35_000, 40_000, 45_000, 50_000]
    sweep = []
    print("%-8s %8s %8s" % ("payment", "base", "glide_24"))
    for pay in sizes:
        sb = simulate(r, "base", payment=pay)[0]
        sg = simulate(r, "glide_24", payment=pay)[0]
        sweep.append(dict(payment=pay, base=sb, glide_24=sg))
        print("%-8d %7.1f%% %7.1f%%" % (pay, sb * 100, sg * 100))

    be = breakeven_cagr()
    print("\nbreakeven constant CAGR: %.2f%%" % (be * 100))

    with open(OUT, "w") as f:
        json.dump(dict(policies=rows, sweep=sweep, breakeven_cagr=be,
                       n_boot=N_BOOT, growth_yrs=GROWTH_YRS), f, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
