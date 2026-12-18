"""What actually closes the tuition gap: capital, payment size, or time.

Uses the audited delivered-config return series and a stationary block
bootstrap. Answers "how much capital / how small a payment / how many extra
years do I need for a 90% chance of paying all 8 semesters".
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ens_final as EF
import honest_ladder as HL
import v8_trend as V8

N_BOOT = 3000
SEED = 11
N_PAY = 8
STEP = 126


def surv(rets, capital, payment, growth_yrs, n_boot=N_BOOT, seed=SEED):
    r = np.asarray(rets, dtype=float)
    rng = np.random.default_rng(seed)
    n = len(r)
    grow = int(round(growth_yrs * 252))
    total = grow + STEP * N_PAY
    due = set(range(grow, total, STEP))
    ok = 0
    finals = np.empty(n_boot)
    for b in range(n_boot):
        idx = HL.stationary_idx(n, rng, length=total)
        path = r[idx]
        cap = capital
        alive = True
        for elapsed, dr in enumerate(path, 1):
            cap *= 1.0 + dr
            if elapsed in due:
                if cap < payment:
                    alive = False
                    break
                cap -= payment
        finals[b] = cap if alive else 0.0
        ok += int(alive)
    return ok / n_boot, float(np.median(finals))


def main():
    eq, info = EF.final_curve()
    r = V8.sample_returns(eq)
    m = V8.metrics(eq, "audited")
    print("audited: cagr=%.3f%% sharpe=%.3f dd=%.3f%% n=%d"
          % (m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100, len(r)))

    out = {"audited": {k: m[k] for k in ("cagr", "sharpe", "max_dd", "vol")},
           "n_returns": len(r), "capital": {}, "payment": {}, "delay": {}}

    print("\n-- starting capital, $50k x 8, 3.75y growth --")
    for cap in (100_000, 150_000, 200_000, 250_000, 300_000, 350_000, 400_000):
        s, med = surv(r, cap, 50_000, 3.75)
        out["capital"][cap] = s
        print("  $%7d  survival=%5.1f%%  median_final=$%9.0f" % (cap, s * 100, med))

    print("\n-- payment size, $100k start, 3.75y growth --")
    for pay in (50_000, 45_000, 40_000, 35_000, 30_000, 25_000, 20_000):
        s, med = surv(r, 100_000, pay, 3.75)
        out["payment"][pay] = s
        print("  $%7d  survival=%5.1f%%  median_final=$%9.0f" % (pay, s * 100, med))

    print("\n-- delay payments, $100k start, $50k x 8 --")
    for g in (3.75, 4.75, 5.75, 6.75, 7.75, 8.75):
        s, med = surv(r, 100_000, 50_000, g)
        out["delay"][g] = s
        print("  +%.2fy  survival=%5.1f%%  median_final=$%9.0f" % (g - 3.75, s * 100, med))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "capital_gap.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote", path)


if __name__ == "__main__":
    main()
