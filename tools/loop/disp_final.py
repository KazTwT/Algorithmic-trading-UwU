"""Decisive test for the dispersion crash overlay.

crash_lab.py found that cutting gross to 0 when cross-sectional dispersion of
20d returns is >1.5 trailing sigma turns the 2.50x book from
51.25% / 1.233 / -39.15% / surv 81.8% into
55.44% / 1.326 / -29.96% / surv 86.5%.

The one soft spot is that 1.5 was picked in-sample. This replaces the fixed
threshold with an EXPANDING quantile of the z series (min 252 obs), so the
threshold at any date only uses data available at that date. If the overlay
still works, the level was not the source of the edge.

Also runs survival at n_boot=3000 (crash_lab used 1000) and the tuition plan.

Writes results/disp_final.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from crash_lab import build, signals, apply_mult, crash_dd
from honest_ladder import survival
from triple_plan import stats, run_plan

LEV = 2.50
N_BOOT = 3000


def expanding_hit(z, q):
    """True where z exceeds its own expanding q-quantile (no lookahead)."""
    th = z.expanding(min_periods=252).quantile(q)
    return (z > th).fillna(False)


def apply_hit(r, hit, floor):
    m = pd.Series(1.0, index=r.index)
    m[hit.reindex(r.index).fillna(False)] = floor
    m = m.shift(1).fillna(1.0)
    return r * m


def report(tag, rr, trig):
    s = stats(rr)
    h = len(rr) // 2
    s1, s2 = stats(rr.iloc[:h]), stats(rr.iloc[h:])
    loo = [stats(rr[rr.index.year != yr])["cagr"] * 100
           for yr in sorted(set(rr.index.year))]
    sv, med, p10 = survival(rr, n_boot=N_BOOT, seed=11)
    final, low, ok = run_plan(rr.to_numpy(dtype=float))
    print("  %-22s %6.2f%% / %.3f / %7.2f%%  crash %6.2f%%  trig %4.1f%%  surv %5.1f%%"
          % (tag, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
             crash_dd(rr) * 100, trig * 100, sv * 100))
    print("  %-22s h1 %6.2f%%/%.3f  h2 %6.2f%%/%.3f dd %7.2f%%  LOO %5.2f-%5.2f%%"
          % ("", s1["cagr"] * 100, s1["sharpe"], s2["cagr"] * 100,
             s2["sharpe"], s2["max_dd"] * 100, min(loo), max(loo)))
    print("  %-22s plan final $%s low $%s pays_all %s  med $%s p10 $%s"
          % ("", format(int(final), ","), format(int(low), ","), ok,
             format(int(med), ","), format(int(p10), ",")), flush=True)
    return dict(tag=tag, cagr=s["cagr"], sharpe=s["sharpe"], max_dd=s["max_dd"],
                crash_dd=crash_dd(rr), trig=trig, h1_cagr=s1["cagr"],
                h1_sharpe=s1["sharpe"], h2_cagr=s2["cagr"], h2_sharpe=s2["sharpe"],
                h2_dd=s2["max_dd"], loo_min=min(loo), loo_max=max(loo),
                surv=sv, surv_med=med, surv_p10=p10, plan_final=final,
                plan_low=low, plan_ok=ok)


def main():
    r0, spy, ret, member, info0 = build(LEV, 1.0)
    z = signals(r0, spy, ret, member)["dispersion"]
    base = stats(r0)
    print("baseline 2.50x p=1.0  %.2f%% / %.3f / %.2f%%  avg_gross %.3f"
          % (base["cagr"] * 100, base["sharpe"], base["max_dd"] * 100,
             info0["avg_gross"]))
    print("")

    rows = []
    print("FIXED THRESHOLD (in-sample level, for reference)")
    for th in (1.5,):
        for fl in (0.0, 0.25):
            rr = apply_mult(r0, z, th, fl, True)
            trig = float((z > th).reindex(r0.index).fillna(False).mean())
            rows.append(report("z>%.1f floor %.2f" % (th, fl), rr, trig))

    print("")
    print("EXPANDING QUANTILE (threshold uses only past data)")
    for q in (0.90, 0.95):
        for fl in (0.0, 0.25):
            hit = expanding_hit(z, q)
            rr = apply_hit(r0, hit, fl)
            trig = float(hit.reindex(r0.index).fillna(False).mean())
            rows.append(report("exp q%.2f floor %.2f" % (q, fl), rr, trig))

    out = dict(baseline=dict(cagr=base["cagr"], sharpe=base["sharpe"],
                             max_dd=base["max_dd"], crash_dd=crash_dd(r0)),
               n_boot=N_BOOT, rows=rows)
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "..", "results", "disp_final.json")
    with open(os.path.abspath(p), "w") as f:
        json.dump(out, f, indent=1, default=float)
    print("\nwrote results/disp_final.json")


if __name__ == "__main__":
    main()
