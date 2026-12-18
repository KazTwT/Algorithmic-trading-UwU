"""New signal families, tested honestly.

The current best is mom12_mom6_tstat at top6/lev125/vol32 -> Sharpe 1.04.
At a fixed vol target CAGR = Sharpe * vol, so the ONLY way up is Sharpe.

Three ideas with real academic backing, none of which are in the current comp:

1. RESIDUAL momentum (Blitz/Huij/Martens 2011). Raw momentum is contaminated
   by market beta and sector drift. Strip beta out and the signal is cleaner
   and crashes less. This is the most promising because a 6-name book is
   exactly where beta contamination hurts most.

2. VOL-SCALED momentum. mom / realized vol. Rewards steady winners over
   violent ones.

3. LONG-HORIZON tstat. The current tstat is 60d. A 252d version is a
   Sharpe-like trend measure.

Every variant is scored full-period AND on both sub-periods. A variant that
only wins in one regime is overfit, not better, and gets called out as such.
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "new_signals.json")
SPLITS = [("full", None, None),
          ("2017_2020", "2017-01-01", "2020-12-31"),
          ("2021_2025", "2021-01-01", None)]


def build_new(C, H, L, V):
    """Raw (un-zscored) signal families."""
    ret = C.pct_change()
    mkt = ret.mean(axis=1)                      # equal-weight universe proxy

    # --- residual momentum: strip market beta over a 252d window ---
    win = 252
    cov = (ret.mul(mkt, axis=0)).rolling(win).mean() - \
        ret.rolling(win).mean().mul(mkt.rolling(win).mean(), axis=0)
    var_m = mkt.rolling(win).var()
    beta = cov.div(var_m, axis=0)
    resid = ret - beta.mul(mkt, axis=0)
    # cumulative residual over t-252 .. t-21 (skip the last month)
    resid_mom = resid.shift(21).rolling(231).sum()

    # --- vol-scaled momentum ---
    vol252 = ret.rolling(252).std()
    mom_12_1 = C.shift(21) / C.shift(252) - 1.0
    mom_6_1 = C.shift(21) / C.shift(126) - 1.0
    vs_mom12 = mom_12_1 / vol252.replace(0, np.nan)
    vs_mom6 = mom_6_1 / vol252.replace(0, np.nan)

    # --- long-horizon tstat (Sharpe-like trend) ---
    tstat252 = ret.rolling(252).mean() / ret.rolling(252).std().replace(0, np.nan)

    # --- existing best components, for blending ---
    tstat60 = ret.rolling(60).mean() / ret.rolling(60).std().replace(0, np.nan) * np.sqrt(60)

    raw = {
        "resid_mom": resid_mom,
        "vs_mom12": vs_mom12,
        "vs_mom6": vs_mom6,
        "tstat252": tstat252,
        "mom_12_1": mom_12_1,
        "mom_6_1": mom_6_1,
        "tstat60": tstat60,
    }
    return {k: V8.zscore(v) for k, v in raw.items()}, resid_mom, mom_12_1


VARIANTS = {
    # baseline: current champion
    "base_mom12_mom6_tstat": {"mom_12_1": 1, "mom_6_1": 1, "tstat60": 1},
    # residual momentum, alone and blended
    "resid_only":            {"resid_mom": 1},
    "resid_tstat":           {"resid_mom": 1, "tstat60": 1},
    "resid_mom12_tstat":     {"resid_mom": 1, "mom_12_1": 1, "tstat60": 1},
    "resid_mom12_mom6_tstat": {"resid_mom": 1, "mom_12_1": 1, "mom_6_1": 1, "tstat60": 1},
    # vol-scaled
    "vs_only":               {"vs_mom12": 1, "vs_mom6": 1},
    "vs_tstat":              {"vs_mom12": 1, "vs_mom6": 1, "tstat60": 1},
    # long-horizon tstat
    "tstat252_only":         {"tstat252": 1},
    "tstat252_tstat60":      {"tstat252": 1, "tstat60": 1},
    # kitchen sink
    "resid_vs_tstat":        {"resid_mom": 1, "vs_mom12": 1, "vs_mom6": 1, "tstat60": 1},
}


def make_comp(z, weights):
    tot = float(sum(weights.values()))
    acc = None
    for k, w in weights.items():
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

    z, resid_mom, mom_12_1 = build_new(C, H, L, V)

    # sanity: is residual momentum actually different from raw momentum?
    a = resid_mom.stack()
    b = mom_12_1.stack()
    both = pd.concat([a, b], axis=1).dropna()
    corr = float(both.iloc[:, 0].corr(both.iloc[:, 1]))
    print(f"corr(resid_mom, mom_12_1) = {corr:.3f}  "
          f"(n={len(both)})  -> {'distinct' if abs(corr) < 0.95 else 'TOO SIMILAR'}\n")

    out = {"resid_vs_raw_corr": round(corr, 4), "runs": []}
    for name, w in VARIANTS.items():
        comp = make_comp(z, w)
        eq, info = V8.run(C, H, L, V, spy, rf, member, comp_override=comp,
                          top_n=6, target_vol=0.32, max_name=1.25 / 6)
        row = {"label": name, "avg_gross": info.get("avg_gross")}
        for sl, s0, s1 in SPLITS:
            row[sl] = slice_metrics(eq, f"{name}|{sl}", s0, s1)
        out["runs"].append(row)
        f = row["full"]
        print(f"{name:24s} cagr={f['cagr']*100:6.2f}% sh={f['sharpe']:5.2f} "
              f"dd={f['max_dd']*100:6.1f}% | 17-20 {row['2017_2020']['sharpe']:5.2f} "
              f"21-25 {row['2021_2025']['sharpe']:5.2f}")

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
