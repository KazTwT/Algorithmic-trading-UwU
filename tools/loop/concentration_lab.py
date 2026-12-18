"""Untested levers: concentration (top_n) and position weighting (equal vs inverse-ATR).

Everything else in the construction space has been tested and rejected. These two
were never swept. Both are principled rather than curve-fit: if idiosyncratic vol
is uncompensated, spreading from 6 names to 20 should raise Sharpe; if low-vol
names carry better risk-adjusted momentum, inverse-ATR should beat equal weight.

Split at 2022-01-01 so a gain that only exists in-sample is visible as such.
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

SPLIT = pd.Timestamp("2022-01-01")


def slice_metrics(eq, label):
    r = V8.sample_returns(eq)
    if len(r) < 60:
        return None
    m = V8.metrics(eq, label)
    return m


def inv_atr(picks, j, atrp, C, V):
    """Risk-parity-ish: weight inversely to average true range percent."""
    a = atrp.iloc[j][picks].astype(float)
    a = a.replace([np.inf, -np.inf], np.nan).fillna(a.median())
    a = a.clip(lower=1e-4)
    return 1.0 / a


WEIGHTS = {"eq": None, "invATR": inv_atr}


def main():
    args, votes = EF.load_inputs()
    regime = 0.5 + 0.5 * votes

    rows = []
    for top_n in (6, 8, 10, 12, 15, 20, 25):
        for wname, wfn in WEIGHTS.items():
            tag = "n%-2d %s" % (top_n, wname)
            eq, info = EH.engine(*args, top_n=top_n,
                                 max_name=V8.MAX_LEV / top_n,
                                 target_vol=0.50, regime_series=regime,
                                 weight_fn=wfn)
            full = slice_metrics(eq, tag)
            tr = slice_metrics(eq.loc[:SPLIT], tag + " train")
            te = slice_metrics(eq.loc[SPLIT:], tag + " test")
            row = dict(top_n=top_n, weight=wname,
                       cagr=full["cagr"], sharpe=full["sharpe"],
                       max_dd=full["max_dd"], vol=full["vol"],
                       train_sharpe=tr["sharpe"] if tr else None,
                       test_sharpe=te["sharpe"] if te else None,
                       train_cagr=tr["cagr"] if tr else None,
                       test_cagr=te["cagr"] if te else None)
            rows.append(row)
            print("%-12s cagr %6.2f%%  sh %5.3f  dd %6.2f%%  | train sh %5.3f  test sh %5.3f"
                  % (tag, row["cagr"] * 100, row["sharpe"], row["max_dd"] * 100,
                     row["train_sharpe"] or 0, row["test_sharpe"] or 0))

    rows.sort(key=lambda x: -x["sharpe"])
    print("\nbest by full-period Sharpe:")
    for r in rows[:6]:
        print("  n=%-2d %-6s sh %.3f  cagr %.2f%%  dd %.2f%%  train %.3f test %.3f"
              % (r["top_n"], r["weight"], r["sharpe"],
                 r["cagr"] * 100, r["max_dd"] * 100,
                 r["train_sharpe"] or 0, r["test_sharpe"] or 0))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "concentration_lab.json")
    with open(path, "w") as f:
        json.dump(rows, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
