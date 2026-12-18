"""Do the only two confirmed wins stack?

Two levers have survived testing:
  - the liquidity floor dv1e8: 23.23% / 0.779 / -34.20% / surv 32.7%
  - sector cap=1 (one name per correlation cluster): 0.761 vs 0.640 Sharpe

They have never been run together. They act on different things -- the floor
changes which names are eligible, the cap changes which of the eligible names
get picked -- so there is a real chance they stack. If they do, this is the
first config to clear Sharpe 0.85 and the leverage needed for 35% CAGR drops.

Gross is pinned at MAX_LEV (target_vol out of reach) so the leverage axis is
clean and monotone, matching dv_frontier.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival
from sector_lab import capped_select, cluster_labels

LEVS = (1.25, 1.75, 2.25)
CAPS = (6, 1)
FLOORS = (5e6, 1e8)
N_BOOT = 3000


def main():
    args, votes = EF.load_inputs()
    C = args[0]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    labels = cluster_labels(ret.loc[V8.START:])

    base_select = V8.select_names
    base_lev = V8.MAX_LEV
    base_dv = V8.MIN_DOLLAR_VOL
    out = {"start": str(C.index[0].date()), "end": str(C.index[-1].date()),
           "grid": {}}
    try:
        for cap in CAPS:
            V8.select_names = capped_select(labels, cap)
            for fl in FLOORS:
                V8.MIN_DOLLAR_VOL = fl
                for lev in LEVS:
                    V8.MAX_LEV = lev
                    key = "cap%d_dv%.0e_lev%.2f" % (cap, fl, lev)
                    try:
                        eq, info = EH.engine(*args, top_n=EF.TOP_N,
                                             max_name=lev / EF.TOP_N,
                                             target_vol=0.99,
                                             regime_series=0.5 + 0.5 * votes)
                        m = V8.metrics(eq, key)
                        r = V8.sample_returns(eq)
                        surv = survival(r, n_boot=N_BOOT)[0]
                    except Exception as exc:  # noqa: BLE001
                        out["grid"][key] = {"error": "%s: %s"
                                            % (type(exc).__name__, exc)}
                        print("  %-22s ERROR %s" % (key, exc), flush=True)
                        continue
                    finally:
                        V8.MAX_LEV = base_lev
                    out["grid"][key] = dict(cagr=m["cagr"], vol=m["vol"],
                                            sharpe=m["sharpe"],
                                            max_dd=m["max_dd"], survival=surv,
                                            avg_gross=info["avg_gross"],
                                            turnover=info["turnover_per_rebal"])
                    print("  %-22s cagr=%6.2f%% sh=%.3f dd=%7.2f%% vol=%5.1f%% "
                          "surv=%5.1f%% g=%.3f"
                          % (key, m["cagr"] * 100, m["sharpe"],
                             m["max_dd"] * 100, m["vol"] * 100, surv * 100,
                             info["avg_gross"]), flush=True)
    finally:
        V8.select_names = base_select
        V8.MAX_LEV = base_lev
        V8.MIN_DOLLAR_VOL = base_dv

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "dv_sector.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
