"""CAGR/DD frontier at the 1.25x gross cap, using the best composite found.

signal_weights.py showed mom12_mom6_tstat (mom_12_1, mom_6_1, tstat only)
beats V8's 6-signal equal-weight comp in both sub-periods. This maps what
that buys at the leverage cap: sweep vol target, then concentration.
"""
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "vol_frontier.json")

BEST = (1, 1, 1, 0, 0, 0)          # mom12_mom6_tstat
SPLITS = [("full", None, None),
          ("2017_2020", "2017-01-01", "2020-12-31"),
          ("2021_2025", "2021-01-01", None)]


def slice_metrics(eq, label, a, b):
    s = eq
    if a is not None:
        s = s[s.index >= pd.Timestamp(a)]
    if b is not None:
        s = s[s.index <= pd.Timestamp(b)]
    if len(s) < 60:
        return {"sharpe": float("nan"), "cagr": float("nan"), "max_dd": float("nan")}
    m = V8.metrics(s, label)
    return {"sharpe": m.get("sharpe", float("nan")),
            "cagr": m.get("cagr", float("nan")),
            "max_dd": m.get("max_dd", float("nan"))}


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.REFS, "spy.csv"), C.index)
    rf = V8.load_series(os.path.join(V8.REFS, "rf.csv"), C.index)
    member = V8.load_membership(C.index, C.columns)
    comp = make_comp(build_components(C, H, L, V), BEST)

    out = {"comp": "mom12_mom6_tstat", "runs": []}

    def go(label, **kw):
        eq, info = V8.run(C, H, L, V, spy, rf, member, comp_override=comp, **kw)
        row = {"label": label, "avg_gross": info.get("avg_gross"),
               "turnover": info.get("turnover")}
        for sl, a, b in SPLITS:
            row[sl] = slice_metrics(eq, f"{label}|{sl}", a, b)
        out["runs"].append(row)
        f = row["full"]
        print(f"{label:26s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% gross={row['avg_gross']*100:5.1f}% "
              f"| 17-20 {row['2017_2020']['sharpe']:5.2f} 21-25 {row['2021_2025']['sharpe']:5.2f}")
        return row

    print("--- vol target sweep (top_n=10) ---")
    for tv in (0.16, 0.20, 0.24, 0.28, 0.32, 0.40, 0.55):
        go(f"vol{int(tv*100)}", target_vol=tv)

    print("--- concentration sweep (vol target 0.32) ---")
    for tn in (5, 8, 10, 15, 20):
        go(f"top{tn}_vol32", top_n=tn, target_vol=0.32)

    print("--- concentration sweep (vol target 0.24) ---")
    for tn in (5, 8, 10, 15):
        go(f"top{tn}_vol24", top_n=tn, target_vol=0.24)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
