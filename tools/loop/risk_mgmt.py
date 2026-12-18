"""
Two risk-management levers that were never tested on the delivered config.

1. force_rebal: rebalance the day the regime flips instead of waiting up to
   REBAL=5 days. Pure latency fix, no new parameter.
2. drawdown-conditional sizing: scale gross down while the book is below its
   own high-water mark. Two-pass (expo built from the baseline equity path,
   which only uses past data) so there is no look-ahead.

Output: results/risk_mgmt.json
"""
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from ens_final import TOP_N, load_inputs
import edge_hunt as EH
from honest_ladder import survival

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "risk_mgmt.json")
VOL_T = 0.50


def main():
    args, votes = load_inputs()
    regime = 0.5 + 0.5 * votes

    def run(**kw):
        return EH.engine(*args,
                         top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N, target_vol=VOL_T,
                         regime_series=regime, **kw)

    def met(eq):
        m = V8.metrics(eq, "x")
        return m["cagr"], m["sharpe"], m["max_dd"], m["vol"]

    out = {"runs": []}
    curves = {}
    print("%-30s %7s %7s %7s %6s %6s" % ("variant", "cagr", "sharpe", "maxdd", "vol", "gross"))

    def rec(name, eq, info):
        curves[name] = eq
        c, s, d, vol = met(eq)
        out["runs"].append(dict(name=name, cagr=c, sharpe=s, max_dd=d, vol=vol,
                                avg_gross=info["avg_gross"]))
        print("%-30s %7.2f %7.3f %7.2f %6.2f %6.3f" % (name, c * 100, s, d * 100, vol * 100,
                                                       info["avg_gross"]))
        return eq

    base_eq, base_info = run()
    rec("baseline", base_eq, base_info)

    # ---- 1. rebalance on regime flip -------------------------------------
    state = (regime > 0.75).astype(float)
    flip = (state != state.shift(1)).fillna(False)
    eq, info = run(force_rebal=flip)
    rec("force_rebal_on_flip", eq, info)

    # ---- 2. drawdown-conditional sizing ----------------------------------
    dd = base_eq / base_eq.cummax() - 1.0
    for thresh in (0.05, 0.10, 0.15, 0.20, 0.25):
        for floor in (0.0, 0.25, 0.50, 0.75):
            expo = pd.Series(1.0, index=dd.index)
            expo[dd < -thresh] = floor
            eq, info = run(expo=lambda j, e=expo: e.iat[j])
            rec("dd_bin_t%.2f_f%.2f" % (thresh, floor), eq, info)

    # smooth linear ramp: expo hits floor at dd = -thresh
    for thresh in (0.10, 0.20, 0.30):
        for floor in (0.0, 0.25, 0.50):
            expo = (1.0 + dd / thresh).clip(lower=floor, upper=1.0)
            eq, info = run(expo=lambda j, e=expo: e.iat[j])
            rec("dd_lin_t%.2f_f%.2f" % (thresh, floor), eq, info)

    # ---- survival on the best few ----------------------------------------
    runs = sorted(out["runs"], key=lambda r: -r["sharpe"])
    surv = {}
    for r in runs[:4]:
        name = r["name"]
        surv[name], _, _ = survival(V8.sample_returns(curves[name]))
        print("survival %-24s %.1f%%" % (name, surv[name] * 100))
    out["survival"] = surv

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
