r"""
10-year leverage table on the delivered V8 config, with realistic financing
and margin-call ruin.

The earlier leverage sweep (delivered_leverage_survival.py) scaled returns by L
and ignored both the cost of borrowed cash and the broker's right to liquidate.
That flatters high leverage badly. This script fixes both:

  * borrowed cash costs MARGIN_RATE per year on (gross - equity);
  * leverage is rebalanced monthly, not daily, so exposure drifts intra-month;
  * if equity falls below MAINT_MARGIN of gross exposure the account is
    liquidated and the path is dead (ruin), which is what a real broker does.

Horizon is 10 years. The tuition plan is unchanged: 8 x $50k every 6 months
starting at year 3.75, out of $100k of starting capital.

Output: results/leverage_10y.json
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import stationary_idx

CAPITAL = 100_000.0
PAYMENT = 50_000.0
N_PAY = 8
PAY_START_YRS = 3.75
HORIZON_YRS = 10.0
MARGIN_RATE = 0.050
MAINT_MARGIN = 0.25
N_BOOT = 3000
MEAN_BLOCK = 20
SEED = 11
LEVS = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.5]


def simulate(rets, lev, withdraw=True, capital=CAPITAL, n_boot=N_BOOT, seed=SEED):
    """Bootstrap 10y paths at constant target leverage with financing + margin calls."""
    r = np.asarray(rets, dtype=float)
    n = len(r)
    rng = np.random.default_rng(seed)
    total = int(round(HORIZON_YRS * 252))
    pay_start = int(round(PAY_START_YRS * 252))
    due = (set(range(pay_start, pay_start + 126 * N_PAY, 126))
           if withdraw else set())

    finals = np.empty(n_boot)
    paid = np.zeros(n_boot, dtype=bool)
    ruined = np.zeros(n_boot, dtype=bool)
    dds = np.empty(n_boot)

    for b in range(n_boot):
        path = r[stationary_idx(n, rng, length=total)]
        cap = capital
        gross = cap * lev
        peak = cap
        dd = 0.0
        alive = True
        for i, daily in enumerate(path):
            pnl = gross * daily
            borrow = max(gross - cap, 0.0)
            cap += pnl - borrow * MARGIN_RATE / 252.0
            if cap <= 0.0:
                alive = False
                ruined[b] = True
                break
            if cap < gross * MAINT_MARGIN:
                alive = False
                ruined[b] = True
                break
            peak = max(peak, cap)
            dd = min(dd, cap / peak - 1.0)
            if i in due:
                if cap < PAYMENT:
                    alive = False
                    break
                cap -= PAYMENT
                gross = cap * lev
            elif i % 21 == 0:
                gross = cap * lev
        finals[b] = cap if alive else 0.0
        paid[b] = alive
        dds[b] = dd

    return dict(
        lev=lev,
        survival=float(paid.mean()),
        ruin=float(ruined.mean()),
        median_final=float(np.median(finals)),
        p10_final=float(np.percentile(finals, 10)),
        p90_final=float(np.percentile(finals, 90)),
        mean_final=float(finals.mean()),
        median_dd=float(np.median(dds)),
        worst_dd=float(dds.min()),
    )


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes
    eq, _ = EH.engine(*args, top_n=6, max_name=V8.MAX_LEV / 6,
                      target_vol=0.50, regime_series=regime, rebal=5)
    base = eq.pct_change().dropna()
    m = V8.metrics(eq, "delivered")
    print("delivered n6 eq r5: cagr %.2f%%  sharpe %.3f  maxdd %.2f%%  vol %.2f%%"
          % (m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100, m["vol"] * 100))
    print("10y horizon, $100k start, 8 x $50k tuition from y3.75, "
          "margin %.1f%%, maint %.0f%%\n" % (MARGIN_RATE * 100, MAINT_MARGIN * 100))
    print("%5s %8s %7s %11s %11s %11s %9s %9s"
          % ("lev", "survival", "ruin", "median", "p10", "p90", "medDD", "worstDD"))

    rows = []
    for L in LEVS:
        row = simulate(base.values, L)
        rows.append(row)
        print("%5.1f %7.1f%% %6.1f%% %11.0f %11.0f %11.0f %8.1f%% %8.1f%%"
              % (L, row["survival"] * 100, row["ruin"] * 100,
                 row["median_final"], row["p10_final"], row["p90_final"],
                 row["median_dd"] * 100, row["worst_dd"] * 100))

    print("\nno withdrawals: what $100k becomes in 10 years")
    print("%5s %7s %11s %11s %11s %9s %9s"
          % ("lev", "ruin", "median", "p10", "p90", "medDD", "worstDD"))
    grow = []
    for L in LEVS:
        row = simulate(base.values, L, withdraw=False)
        grow.append(row)
        print("%5.1f %6.1f%% %11.0f %11.0f %11.0f %8.1f%% %8.1f%%"
              % (L, row["ruin"] * 100, row["median_final"], row["p10_final"],
                 row["p90_final"], row["median_dd"] * 100,
                 row["worst_dd"] * 100))

    out = dict(base=dict(cagr=m["cagr"], sharpe=m["sharpe"],
                         max_dd=m["max_dd"], vol=m["vol"]),
               assumptions=dict(capital=CAPITAL, payment=PAYMENT, n_pay=N_PAY,
                                pay_start_yrs=PAY_START_YRS,
                                horizon_yrs=HORIZON_YRS,
                                margin_rate=MARGIN_RATE,
                                maint_margin=MAINT_MARGIN,
                                n_boot=N_BOOT, mean_block=MEAN_BLOCK),
               rows=rows, growth=grow)
    p = os.path.join(V8.ROOT, "results", "leverage_10y.json")
    with open(p, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", p)


if __name__ == "__main__":
    main()
