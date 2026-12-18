"""Actually deploy the 1.25x gross cap.

v8_trend.run() sets max_name = 1.0/top_n, so `w.clip(upper=max_name)` caps
total gross at 100% no matter what target_vol says. The user's constraint is
1.25x max gross, so 25% of allowed leverage is currently unused.

Setting max_name = MAX_LEV/top_n lets gross actually reach 1.25.
"""
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "leverage.json")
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

    out = {"comp": "mom12_mom6_tstat", "max_lev": V8.MAX_LEV, "runs": []}

    def go(label, **kw):
        eq, info = V8.run(C, H, L, V, spy, rf, member, comp_override=comp, **kw)
        row = {"label": label, "avg_gross": info.get("avg_gross"),
               "turnover": info.get("turnover")}
        for sl, a, b in SPLITS:
            row[sl] = slice_metrics(eq, f"{label}|{sl}", a, b)
        out["runs"].append(row)
        f = row["full"]
        print(f"{label:24s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% gross={row['avg_gross']*100:5.1f}% "
              f"| 17-20 {row['2017_2020']['sharpe']:5.2f} 21-25 {row['2021_2025']['sharpe']:5.2f}")
        return row

    for tn in (5, 6, 8):
        cap = V8.MAX_LEV / tn
        for tv in (0.32, 0.45, 0.60, 0.80):
            go(f"top{tn}_lev125_vol{int(tv*100)}", top_n=tn, max_name=cap, target_vol=tv)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT)

    ok = [r for r in out["runs"] if r["full"]["cagr"] == r["full"]["cagr"]]
    print("\nbest CAGR with DD better than -45%:")
    for r in sorted([r for r in ok if r["full"]["max_dd"] > -0.45],
                    key=lambda r: r["full"]["cagr"], reverse=True)[:6]:
        print(f"  {r['label']:24s} cagr={r['full']['cagr']*100:6.2f}% "
              f"sh={r['full']['sharpe']:5.2f} dd={r['full']['max_dd']*100:6.1f}% "
              f"gross={r['avg_gross']*100:5.1f}%")


if __name__ == "__main__":
    main()
