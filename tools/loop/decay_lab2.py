"""decay_lab2.py -- is the h1/h2 Sharpe gap real, or year-composition noise?

Tests:
  1. trend of yearly Sharpe over time (slope + t-stat)
  2. block bootstrap of years -> null distribution of the h1-h2 gap
  3. 3-way and 4-way splits
  4. vol-normalised halves (does the gap survive holding risk constant?)
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from triple_plan import stats

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "results")
OUT = os.path.join(R, "decay_lab2.json")
CACHE = os.path.join(R, "headline_returns.csv")


def sh(x):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 20 or x.std() == 0:
        return 0.0
    return float(x.mean() / x.std() * np.sqrt(252.0))


def yearly_sharpe(r):
    out = {}
    for y, g in r.groupby(r.index.year):
        out[int(y)] = sh(g.to_numpy())
    return out


def trend(ys):
    x = np.arange(len(ys), dtype=float)
    y = np.array(ys, dtype=float)
    b, a = np.polyfit(x, y, 1)
    resid = y - (a + b * x)
    n = len(y)
    se = np.sqrt((resid ** 2).sum() / (n - 2) / ((x - x.mean()) ** 2).sum())
    t = b / se if se > 0 else 0.0
    return float(b), float(t)


def boot_gap(r, n_boot=2000, seed=0):
    """Resample whole years with replacement, rebuild a series, split in half."""
    rng = np.random.default_rng(seed)
    yrs = sorted(set(r.index.year))
    blocks = {y: r[r.index.year == y].to_numpy() for y in yrs}
    gaps = []
    for _ in range(n_boot):
        pick = rng.choice(yrs, size=len(yrs), replace=True)
        cat = np.concatenate([blocks[y] for y in pick])
        h = len(cat) // 2
        gaps.append(sh(cat[:h]) - sh(cat[h:]))
    return np.array(gaps)


def main():
    if not os.path.exists(CACHE):
        print("missing", CACHE)
        return
    df = pd.read_csv(CACHE, index_col=0, parse_dates=True)
    r = df.iloc[:, 0].dropna()
    print(f"loaded {len(r)} returns {r.index[0].date()} .. {r.index[-1].date()}")

    out = {}
    ys = yearly_sharpe(r)
    print("\nyearly Sharpe:", {k: round(v, 3) for k, v in ys.items()})
    b, t = trend(list(ys.values()))
    print(f"trend slope {b:+.4f} per year, t = {t:+.2f}")
    out["yearly"] = ys
    out["trend"] = dict(slope=b, t=t)

    # observed gap
    h = len(r) // 2
    obs = sh(r.iloc[:h].to_numpy()) - sh(r.iloc[h:].to_numpy())
    print(f"\nobserved h1-h2 gap {obs:+.3f}")

    gaps = boot_gap(r, 2000, 0)
    p = float((gaps >= obs).mean())
    print(f"block-bootstrap null: mean {gaps.mean():+.3f}  "
          f"sd {gaps.std():.3f}  p(gap >= obs) = {p:.3f}")
    print(f"  95% null interval [{np.percentile(gaps,2.5):+.3f}, "
          f"{np.percentile(gaps,97.5):+.3f}]")
    out["boot"] = dict(obs=obs, mean=float(gaps.mean()), sd=float(gaps.std()),
                       p=p, lo=float(np.percentile(gaps, 2.5)),
                       hi=float(np.percentile(gaps, 97.5)))

    # 3-way and 4-way splits
    for k in (3, 4):
        parts = np.array_split(r.to_numpy(), k)
        ss = [sh(p_) for p_ in parts]
        print(f"\n{k}-way split Sharpe: " + "  ".join(f"{s:.3f}" for s in ss))
        out[f"split{k}"] = ss

    # vol-normalised: divide by trailing 63d realised vol
    vol = r.rolling(63).std().shift(1)
    rn = (r / vol).replace([np.inf, -np.inf], np.nan).dropna()
    hn = len(rn) // 2
    a, bb = sh(rn.iloc[:hn].to_numpy()), sh(rn.iloc[hn:].to_numpy())
    print(f"\nvol-normalised: h1 {a:.3f}  h2 {bb:.3f}  gap {a-bb:+.3f}")
    out["volnorm"] = dict(h1=a, h2=bb, gap=a - bb)

    # same for the raw signal is not cached; report headline only
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
