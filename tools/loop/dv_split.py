"""Is the 1e8 floor real, or a lucky point on a noisy curve?

dv_mono.py showed the curve is NOT monotone: it rises smoothly 5e7 -> 1e8
(17.76 / 20.14 / 23.23) then collapses at 1.5e8 (17.15) and rebounds at 2e8
(20.98). A collapse immediately after the peak is the signature of noise, not
of a liquidity premium.

This script asks the decisive question instead: does the floor's advantage hold
in BOTH halves of the sample? A fit lives in one half. A real effect lives in
both. Also prints year-by-year so the shape is visible.
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lever_lab as LL
import v8_trend as V8
import edge_hunt as EH
from signal_weights import make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "dv_split.json")
FLOORS = (5e6, 5e7, 7.5e7, 1e8, 1.5e8, 2e8)
N_BOOT = 3000
HALVES = (("2017-01-01", "2021-12-31"), ("2022-01-01", "2025-12-31"))


def curve(ctx, comp, min_dv):
    C, H, L, V, spy, member, S, votes = ctx
    old = V8.MIN_DOLLAR_VOL
    if min_dv is not None:
        V8.MIN_DOLLAR_VOL = min_dv
    try:
        rs = LL.regime_series("votes", C, member, S, votes)
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp,
                             S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"],
                             top_n=LL.TOP_N, max_name=V8.MAX_LEV / LL.TOP_N,
                             target_vol=LL.BASE_VOL, rebal=5,
                             regime_series=rs, weight_fn=None)
    finally:
        V8.MIN_DOLLAR_VOL = old
    return eq, info


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))

    rows = []
    for fl in FLOORS:
        eq, info = curve(ctx, base, fl)
        m = V8.metrics(eq, "dv%.0e" % fl)
        r = V8.sample_returns(eq)
        surv = LL.survival(r, n_boot=N_BOOT)[0]
        row = dict(label="dv%.0e" % fl, floor=fl, cagr=m["cagr"], vol=m["vol"],
                   sharpe=m["sharpe"], max_dd=m["max_dd"], survival=surv,
                   avg_gross=info["avg_gross"], turnover=info["turnover_per_rebal"])
        for tag, (a, b) in zip(("h1", "h2"), HALVES):
            sub = eq.loc[a:b]
            if len(sub) < 60:
                row[tag] = None
                continue
            mm = V8.metrics(sub, tag)
            row[tag] = dict(cagr=mm["cagr"], vol=mm["vol"],
                            sharpe=mm["sharpe"], max_dd=mm["max_dd"])
        yr = {}
        for y in range(2017, 2026):
            sub = eq.loc["%d-01-01" % y:"%d-12-31" % y]
            if len(sub) > 20:
                yr[str(y)] = float(sub.iloc[-1] / sub.iloc[0] - 1.0)
        row["years"] = yr
        rows.append(row)

        print("  %-8s cagr=%6.2f%% sh=%.3f dd=%7.2f%% surv=%5.1f%% | "
              "h1 %6.2f%%/%.3f  h2 %6.2f%%/%.3f"
              % (row["label"], row["cagr"] * 100, row["sharpe"],
                 row["max_dd"] * 100, row["survival"] * 100,
                 row["h1"]["cagr"] * 100, row["h1"]["sharpe"],
                 row["h2"]["cagr"] * 100, row["h2"]["sharpe"]), flush=True)

    print("\nyear-by-year (%)", flush=True)
    yrs = [str(y) for y in range(2017, 2026)]
    print("  %-8s " % "floor" + " ".join("%7s" % y for y in yrs), flush=True)
    for row in rows:
        print("  %-8s " % row["label"]
              + " ".join("%7.2f" % (row["years"].get(y, float("nan")) * 100)
                         for y in yrs), flush=True)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)
    print("\nwrote %s" % OUT, flush=True)


if __name__ == "__main__":
    main()
