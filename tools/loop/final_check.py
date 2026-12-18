"""Validate the top6/1.25x config before trusting it.

Two questions:
1. Is top_n=6 a smooth hump or a lucky spike? Sweep 4..10.
2. Does it survive realistic costs? Sweep cost_bps.
"""
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "final_check.json")
BEST = (1, 1, 1, 0, 0, 0)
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
               "turnover": info.get("turnover_per_rebal")}
        for sl, a, b in SPLITS:
            row[sl] = slice_metrics(eq, f"{label}|{sl}", a, b)
        out["runs"].append(row)
        f = row["full"]
        print(f"{label:22s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% gross={row['avg_gross']*100:5.1f}% "
              f"turn={(row['turnover'] or 0):6.1f} | 17-20 {row['2017_2020']['sharpe']:5.2f} "
              f"21-25 {row['2021_2025']['sharpe']:5.2f}")
        return row

    print("--- top_n curve at lev125 / vol32 ---")
    for tn in (4, 5, 6, 7, 8, 9, 10):
        go(f"top{tn}", top_n=tn, max_name=V8.MAX_LEV / tn, target_vol=0.32)

    print("--- cost sensitivity at top6 / lev125 / vol32 ---")
    for cb in (5, 10, 20, 40, 80):
        go(f"top6_cost{cb}", top_n=6, max_name=V8.MAX_LEV / 6,
           target_vol=0.32, cost_bps=cb)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
