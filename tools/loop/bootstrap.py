"""Is top_n=6 a real edge or a lucky spike?

Paired stationary block bootstrap on daily returns for top_n 5,6,7,8 at
lev125/vol32. Same resampled day-indices applied to every config, so the
comparison is paired and preserves cross-config correlation.

Also reports after-tax CAGR for the chosen config under both account types.
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "bootstrap.json")
BEST = (1, 1, 1, 0, 0, 0)
TOPS = [5, 6, 7, 8]
N_BOOT = 2000
MEAN_BLOCK = 20
SEED = 7


def sharpe(r):
    s = r.std()
    if s == 0 or not np.isfinite(s):
        return float("nan")
    return float(r.mean() / s * np.sqrt(252))


def stationary_idx(n, rng, mean_block=MEAN_BLOCK):
    """Politis-Romano stationary bootstrap index."""
    p = 1.0 / mean_block
    idx = np.empty(n, dtype=np.int64)
    i = rng.integers(0, n)
    for k in range(n):
        if k == 0 or rng.random() < p:
            i = rng.integers(0, n)
        else:
            i = (i + 1) % n
        idx[k] = i
    return idx


def after_tax_cagr(eq, tau):
    """Liquidate at the end: tax only the cumulative gain."""
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    terminal = float(eq.iloc[-1] / eq.iloc[0])
    after = 1.0 + (1.0 - tau) * (terminal - 1.0)
    return after ** (1.0 / yrs) - 1.0


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.REFS, "spy.csv"), C.index)
    rf = V8.load_series(os.path.join(V8.REFS, "rf.csv"), C.index)
    member = V8.load_membership(C.index, C.columns)
    comp = make_comp(build_components(C, H, L, V), BEST)

    rets = {}
    eqs = {}
    for t in TOPS:
        eq, info = V8.run(C, H, L, V, spy, rf, member, comp_override=comp,
                          top_n=t, target_vol=0.32, max_name=1.25 / t)
        eqs[t] = eq
        rets[t] = eq.pct_change().dropna()
        m = V8.metrics(eq, f"top{t}")
        print(f"top{t}: cagr={m['cagr']*100:6.2f}% sh={m['sharpe']:5.2f} "
              f"dd={m['max_dd']*100:6.1f}% gross={info['avg_gross']*100:5.1f}%")

    # align on common dates, and drop the pre-START warmup so the bootstrap
    # matches the headline metrics() numbers
    df = pd.DataFrame({t: rets[t] for t in TOPS}).dropna()
    df = df[df.index >= pd.Timestamp(V8.START)]
    n = len(df)
    print(f"\naligned {n} days")

    rng = np.random.default_rng(SEED)
    boot = {t: np.empty(N_BOOT) for t in TOPS}
    arr = {t: df[t].to_numpy() for t in TOPS}
    for b in range(N_BOOT):
        idx = stationary_idx(n, rng)
        for t in TOPS:
            boot[t][b] = sharpe(arr[t][idx])

    out = {"n_days": int(n), "n_boot": N_BOOT, "mean_block": MEAN_BLOCK,
           "configs": {}}
    print("\nSharpe distribution (block bootstrap):")
    for t in TOPS:
        d = boot[t]
        out["configs"][f"top{t}"] = {
            "point": round(sharpe(arr[t]), 4),
            "boot_mean": round(float(d.mean()), 4),
            "p05": round(float(np.percentile(d, 5)), 4),
            "p50": round(float(np.percentile(d, 50)), 4),
            "p95": round(float(np.percentile(d, 95)), 4),
        }
        print(f"  top{t}: point {sharpe(arr[t]):.2f}  boot mean {d.mean():.2f}  "
              f"5% {np.percentile(d,5):.2f}  95% {np.percentile(d,95):.2f}")

    print("\nPaired: P(top6 Sharpe > other):")
    out["paired"] = {}
    for t in TOPS:
        if t == 6:
            continue
        p = float((boot[6] > boot[t]).mean())
        out["paired"][f"top6_gt_top{t}"] = round(p, 4)
        print(f"  top6 > top{t}: {p*100:5.1f}%")

    # after-tax on the chosen config, sliced to the live period
    eq = eqs[6]
    eq = eq[eq.index >= pd.Timestamp(V8.START)]
    pre = after_tax_cagr(eq, 0.0)
    roth = after_tax_cagr(eq, 0.0)
    taxable = after_tax_cagr(eq, 0.238)   # 20% LTCG + 3.8% NIIT
    out["after_tax"] = {"pretax": round(pre, 4), "roth": round(roth, 4),
                        "taxable": round(taxable, 4)}
    print(f"\nafter-tax CAGR (top6, liquidate at end):")
    print(f"  pretax  {pre*100:6.2f}%")
    print(f"  Roth    {roth*100:6.2f}%")
    print(f"  taxable {taxable*100:6.2f}%  (23.8% on gains)")

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
