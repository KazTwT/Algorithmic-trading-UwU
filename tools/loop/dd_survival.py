"""Survival check for the drawdown-sizing variants (Sharpe is worse; does the
smaller drawdown buy tuition survival?)."""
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

VOL_T = 0.50

args, votes = load_inputs()
regime = 0.5 + 0.5 * votes


def run(**kw):
    return EH.engine(*args,
                     top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N, target_vol=VOL_T,
                     regime_series=regime, **kw)


base_eq, _ = run()
dd = base_eq / base_eq.cummax() - 1.0

CASES = {"baseline": None,
         "dd_bin_t0.20_f0.25": (0.20, 0.25),
         "dd_bin_t0.20_f0.50": (0.20, 0.50),
         "dd_bin_t0.15_f0.50": (0.15, 0.50)}

out = {}
for name, cfg in CASES.items():
    if cfg is None:
        eq = base_eq
    else:
        t, f = cfg
        e = pd.Series(1.0, index=dd.index)
        e[dd < -t] = f
        eq = run(expo=lambda j, x=e: x.iat[j])[0]
    s, _, _ = survival(V8.sample_returns(eq))
    m = V8.metrics(eq, name)
    out[name] = dict(survival=float(s), cagr=m["cagr"], sharpe=m["sharpe"],
                     max_dd=m["max_dd"], vol=m["vol"])
    print("%-22s surv %5.1f%%  cagr %6.2f  sharpe %.3f  dd %6.2f  vol %5.2f"
          % (name, s * 100, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100, m["vol"] * 100))

with open(os.path.join(os.path.dirname(HERE), "..", "results", "dd_survival.json"), "w") as fh:
    json.dump(out, fh, indent=1)
