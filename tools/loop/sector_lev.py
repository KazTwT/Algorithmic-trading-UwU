"""Leverage frontier for the sector-neutral config.

sector_lab.py showed cap=1 (one name per correlation cluster) is the only axis
that raised Sharpe: 0.761 vs 0.640 baseline. This asks the follow-up question
the goal actually cares about: at that Sharpe, what leverage is needed to print
35% CAGR, and what drawdown does it cost?

The vol target is set out of reach so gross is pinned at MAX_LEV, which makes
the leverage axis clean and monotone.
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
from sector_lab import capped_select, cluster_labels

LEVS = (1.25, 1.75, 2.25, 2.75, 3.25, 4.00)


def main():
    args, votes = EF.load_inputs()
    C = args[0]
    ret = args[11]
    labels = cluster_labels(ret.loc[V8.START:])

    base_select = V8.select_names
    base_lev = V8.MAX_LEV
    out = {"start": str(C.index[0].date()), "end": str(C.index[-1].date()), "grid": {}}
    try:
        for cap in (6, 1):
            V8.select_names = capped_select(labels, cap)
            for lev in LEVS:
                V8.MAX_LEV = lev
                try:
                    eq, info = EH.engine(*args, top_n=EF.TOP_N,
                                         max_name=lev / EF.TOP_N,
                                         target_vol=0.99,
                                         regime_series=0.5 + 0.5 * votes)
                    m = V8.metrics(eq, "cap=%d lev=%.2f" % (cap, lev))
                finally:
                    V8.MAX_LEV = base_lev
                key = "cap%d_lev%.2f" % (cap, lev)
                out["grid"][key] = m
                print("  cap=%d lev=%.2f  cagr=%6.2f%%  sharpe=%.3f  dd=%6.2f%%  vol=%.2f%%"
                      % (cap, lev, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                         m["vol"] * 100))
    finally:
        V8.select_names = base_select
        V8.MAX_LEV = base_lev

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "sector_lev.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
