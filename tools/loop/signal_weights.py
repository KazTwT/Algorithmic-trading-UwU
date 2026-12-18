"""Test whether V8's equal-weight composite dilutes its strongest signals.

V8's `comp` = mean of zscores of 6 signals. Standalone decile Sharpes
(sharpe_lab.json) say mom_12_1 (0.96) and mom_6_1 are far stronger than
dist_high (0.45). If so, reweighting comp toward momentum should raise Sharpe.

Every variant is scored on the full period AND on two sub-periods, so a
variant that only wins in one regime is visibly overfit rather than "better".
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "signal_weights.json")

# weight vectors over (mom_12_1, mom_6_1, tstat, ker, dist_high, volcon)
VARIANTS = {
    "equal_baseline":   (1, 1, 1, 1, 1, 1),
    "mom_only":         (1, 1, 0, 0, 0, 0),
    "mom12_only":       (1, 0, 0, 0, 0, 0),
    "mom_heavy2":       (2, 2, 1, 1, 1, 1),
    "mom_heavy4":       (4, 2, 1, 1, 0, 0),
    "mom_heavy6":       (6, 3, 1, 1, 0, 0),
    "drop_dist_high":   (1, 1, 1, 1, 0, 1),
    "drop_volcon":      (1, 1, 1, 1, 1, 0),
    "drop_both":        (1, 1, 1, 1, 0, 0),
    "tstat_heavy":      (1, 1, 2, 1, 1, 1),
    "mom12_tstat":      (1, 0, 1, 0, 0, 0),
    "mom12_ker":        (1, 0, 0, 1, 0, 0),
    "mom12_mom6_tstat": (1, 1, 1, 0, 0, 0),
}

SPLITS = [("full", None, None),
          ("2017_2020", "2017-01-01", "2020-12-31"),
          ("2021_2025", "2021-01-01", None)]


def build_components(C, H, L, V, member=None):
    """Use the same trailing features and cross sections as the V8 engine."""
    return V8.build_signals(C, H, L, V, member)["components"]


def make_comp(z, weights):
    keys = ["mom_12_1", "mom_6_1", "tstat", "ker", "dist_high", "volcon"]
    tot = float(sum(weights))
    acc = None
    for k, w in zip(keys, weights):
        if w == 0:
            continue
        term = z[k] * (w / tot)
        acc = term if acc is None else acc + term
    return acc


def slice_metrics(eq, label, a, b):
    s = eq
    if a is not None:
        s = s[s.index >= pd.Timestamp(a)]
    if b is not None:
        s = s[s.index <= pd.Timestamp(b)]
    if len(s) < 60:
        return {"label": label, "sharpe": float("nan"), "cagr": float("nan"),
                "max_dd": float("nan")}
    m = V8.metrics(s, label)
    return {"label": label, "sharpe": m.get("sharpe", float("nan")),
            "cagr": m.get("cagr", float("nan")),
            "max_dd": m.get("max_dd", float("nan"))}


def main():
    print("loading panel...")
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    rf = None
    member = V8.load_membership(C.index, C.columns)
    print(f"panel {C.shape}, membership={member is not None}")

    z = build_components(C, H, L, V, member)

    out = {"panel": list(C.shape), "variants": []}
    for name, w in VARIANTS.items():
        comp = make_comp(z, w)
        eq, info = V8.run(C, H, L, V, spy, rf, member, comp_override=comp)
        row = {"name": name, "weights": list(w),
               "avg_gross": info.get("avg_gross"),
               "turnover": info["turnover_per_rebal"]}
        for slabel, a, b in SPLITS:
            row[slabel] = slice_metrics(eq, f"{name}|{slabel}", a, b)
        out["variants"].append(row)
        f, s1, s2 = row["full"], row["2017_2020"], row["2021_2025"]
        print(f"{name:18s} full sh={f['sharpe']:5.2f} cagr={f['cagr']*100:6.2f}% "
              f"dd={f['max_dd']*100:6.1f}% | 17-20 sh={s1['sharpe']:5.2f} "
              f"| 21-25 sh={s2['sharpe']:5.2f}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT)

    # rank by the weaker of the two sub-periods: robustness, not peak
    ranked = sorted(out["variants"],
                    key=lambda r: min(r["2017_2020"]["sharpe"], r["2021_2025"]["sharpe"]),
                    reverse=True)
    print("\nranked by worst sub-period Sharpe:")
    for r in ranked[:6]:
        print(f"  {r['name']:18s} worst={min(r['2017_2020']['sharpe'], r['2021_2025']['sharpe']):5.2f} "
              f"full={r['full']['sharpe']:5.2f} cagr={r['full']['cagr']*100:6.2f}%")


if __name__ == "__main__":
    main()
