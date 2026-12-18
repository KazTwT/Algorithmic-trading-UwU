"""Push concentration and leverage to the 1.25x gross cap.

vol_frontier.py showed top5 beats top10 on BOTH Sharpe and CAGR, and that
gross is still only ~96% at a 32% vol target. This finds where gross actually
saturates at MAX_LEV and what the CAGR/DD trade is there.
"""
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "concentration.json")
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
               "turnover": info.get("turnover")}
        for sl, a, b in SPLITS:
            row[sl] = slice_metrics(eq, f"{label}|{sl}", a, b)
        out["runs"].append(row)
        f = row["full"]
        print(f"{label:22s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% gross={row['avg_gross']*100:5.1f}% "
              f"| 17-20 {row['2017_2020']['sharpe']:5.2f} 21-25 {row['2021_2025']['sharpe']:5.2f}")
        return row

    for tn in (3, 4, 5, 6):
        for tv in (0.32, 0.45, 0.60, 0.80):
            go(f"top{tn}_vol{int(tv*100)}", top_n=tn, target_vol=tv)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT)

    ok = [r for r in out["runs"] if r["full"]["cagr"] == r["full"]["cagr"]]
    print("\nbest CAGR with DD better than -40%:")
    for r in sorted([r for r in ok if r["full"]["max_dd"] > -0.40],
                    key=lambda r: r["full"]["cagr"], reverse=True)[:5]:
        print(f"  {r['label']:22s} cagr={r['full']['cagr']*100:6.2f}% "
              f"sh={r['full']['sharpe']:5.2f} dd={r['full']['max_dd']*100:6.1f}% "
              f"gross={r['avg_gross']*100:5.1f}%")


if __name__ == "__main__":
    main()
