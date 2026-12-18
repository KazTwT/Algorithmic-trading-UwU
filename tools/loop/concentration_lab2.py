"""Follow the concentration trend down, and sweep rebalance frequency.

concentration_lab showed Sharpe falling monotonically from n=6 (0.865) to n=25
(0.731), and inverse-ATR weighting beating equal weight (0.887 vs 0.865) while
also cutting maxDD from -36.1% to -31.5%. So the gradient points to fewer names.
Test n=3..7 crossed with rebalance frequency, keeping train/test split visible so
an in-sample artefact is distinguishable from a real gain.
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
from concentration_lab import inv_atr

SPLIT = pd.Timestamp("2022-01-01")
WEIGHTS = {"eq": None, "invATR": inv_atr}


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    rows = []
    for top_n in (3, 4, 5, 6, 7):
        for wname, wfn in WEIGHTS.items():
            for rebal in (5, 10, 21):
                tag = "n%d %s r%d" % (top_n, wname, rebal)
                eq, info = EH.engine(*args, top_n=top_n,
                                     max_name=V8.MAX_LEV / top_n,
                                     target_vol=0.50, regime_series=regime,
                                     weight_fn=wfn, rebal=rebal)
                r = V8.sample_returns(eq)
                if len(r) < 60:
                    continue
                m = V8.metrics(eq, tag)
                tr = V8.metrics(eq.loc[:SPLIT], tag)
                te = V8.metrics(eq.loc[SPLIT:], tag)
                row = dict(top_n=top_n, weight=wname, rebal=rebal,
                           cagr=m["cagr"], sharpe=m["sharpe"],
                           max_dd=m["max_dd"], vol=m["vol"],
                           train_sharpe=tr["sharpe"], test_sharpe=te["sharpe"],
                           turnover=info.get("turnover_per_rebal"))
                rows.append(row)
                print("%-14s cagr %6.2f%%  sh %5.3f  dd %6.2f%%  | tr %5.3f  te %5.3f"
                      % (tag, row["cagr"] * 100, row["sharpe"],
                         row["max_dd"] * 100, row["train_sharpe"],
                         row["test_sharpe"]))

    rows.sort(key=lambda x: -x["sharpe"])
    print("\ntop 8 by full-period Sharpe:")
    for r in rows[:8]:
        print("  n=%d %-6s r%-2d sh %.3f  cagr %.2f%%  dd %.2f%%  tr %.3f te %.3f"
              % (r["top_n"], r["weight"], r["rebal"], r["sharpe"],
                 r["cagr"] * 100, r["max_dd"] * 100,
                 r["train_sharpe"], r["test_sharpe"]))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "concentration_lab2.json")
    with open(path, "w") as f:
        json.dump(rows, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
