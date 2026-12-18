"""How much of the 52.93% headline depends on 2025?

Loads the cached clean return series (results/headline_returns.csv) so no
60s rebuild is needed. Answers four questions:

  1. Per-year contribution: share of total log return, CAGR, Sharpe, DD.
  2. Leave-one-year-out CAGR (drop each year entirely).
  3. Neutralise / scale a single year: what if 2025 had been an average year?
  4. Year-block bootstrap: distribution of CAGR when whole years are resampled.

Writes results/conc_lab.json.
"""
import os
import sys
import json

import numpy as np
import pandas as pd

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
CSV = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "headline_returns.csv")
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "results", "conc_lab.json")

r = pd.read_csv(CSV, index_col=0, parse_dates=True).iloc[:, 0].dropna()
print("loaded %d returns %s .. %s" % (len(r), r.index[0].date(), r.index[-1].date()))


def stats(x):
    x = x.dropna()
    n = len(x)
    if n < 20:
        return (np.nan, np.nan, np.nan)
    eq = (1.0 + x).cumprod()
    cagr = eq.iloc[-1] ** (252.0 / n) - 1.0
    sd = x.std()
    sharpe = (x.mean() / sd * np.sqrt(252.0)) if sd > 0 else 0.0
    dd = (eq / eq.cummax() - 1.0).min()
    return (cagr, sharpe, dd)


base = stats(r)
print("base  %.2f%% CAGR / %.3f Sharpe / %.2f%% maxDD"
      % (base[0] * 100, base[1], base[2] * 100))

years = sorted(set(r.index.year))
tot_log = float(np.log1p(r).sum())

# ---------------------------------------------------------------- 1. per year
per_year = []
for y in years:
    x = r[r.index.year == y]
    c, s, d = stats(x)
    lg = float(np.log1p(x).sum())
    per_year.append(dict(year=int(y), n=int(len(x)), cagr=c * 100, sharpe=s,
                         dd=d * 100, logret=lg * 100,
                         share=lg / tot_log * 100))

print("\nper-year (share = %% of total log return)")
print("  year   n   CAGR     Sharpe    maxDD    logret   share")
for p in per_year:
    print("  %d  %3d  %7.2f%%  %6.3f  %7.2f%%  %7.2f%%  %6.1f%%"
          % (p["year"], p["n"], p["cagr"], p["sharpe"], p["dd"],
             p["logret"], p["share"]))

# ------------------------------------------------------- 2. leave-one-year-out
loo = []
for y in years:
    x = r[r.index.year != y]
    c, s, d = stats(x)
    loo.append(dict(year=int(y), cagr=c * 100, sharpe=s, dd=d * 100,
                    delta=(c - base[0]) * 100))
loo.sort(key=lambda z: z["cagr"])
print("\nleave-one-year-out (sorted worst first)")
for p in loo:
    print("  drop %d -> %7.2f%% CAGR  %6.3f Sharpe  %7.2f%% DD  (%+.2fpp)"
          % (p["year"], p["cagr"], p["sharpe"], p["dd"], p["delta"]))

# ------------------------------------------- 3. neutralise / scale one year
# neutralise: replace the year's daily returns with the mean daily return of
# every other year (same length, zero dispersion). "What if 2025 was average?"
neutral = []
for y in years:
    mask = r.index.year == y
    other = r[~mask]
    mu = float(other.mean())
    x = r.copy()
    x[mask] = mu
    c, s, d = stats(x)
    neutral.append(dict(year=int(y), cagr=c * 100, sharpe=s, dd=d * 100,
                        delta=(c - base[0]) * 100))
neutral.sort(key=lambda z: z["cagr"])
print("\nneutralise one year to the mean of the others")
for p in neutral:
    print("  %d -> mean year  %7.2f%% CAGR  %6.3f Sharpe  %7.2f%% DD  (%+.2fpp)"
          % (p["year"], p["cagr"], p["sharpe"], p["dd"], p["delta"]))

# scale: shrink the year's returns so its annual return equals the median
# annual return of the other years. "What if 2025 was merely a good year?"
med_ann = float(np.median([p["cagr"] for p in per_year if p["year"] != 2025])) / 100.0
y25 = r[r.index.year == 2025]
ann25 = stats(y25)[0]
k = (1.0 + med_ann) / (1.0 + ann25)
x = r.copy()
x[x.index.year == 2025] = (1.0 + y25) ** k - 1.0
c, s, d = stats(x)
scaled = dict(target_ann=med_ann * 100, actual_ann=ann25 * 100, k=k,
              cagr=c * 100, sharpe=s, dd=d * 100, delta=(c - base[0]) * 100)
print("\nscale 2025 down to the median other-year CAGR (%.2f%%): k=%.4f"
      % (med_ann * 100, k))
print("  -> %7.2f%% CAGR  %6.3f Sharpe  %7.2f%% DD  (%+.2fpp)"
      % (c * 100, s, d * 100, (c - base[0]) * 100))

# ------------------------------------------------- 4. year-block bootstrap
rng = np.random.default_rng(7)
blocks = {y: r[r.index.year == y].values for y in years}
n_boot = 2000
boot = np.empty(n_boot)
for i in range(n_boot):
    pick = rng.choice(years, size=len(years), replace=True)
    v = np.concatenate([blocks[y] for y in pick])
    eq = np.cumprod(1.0 + v)
    boot[i] = eq[-1] ** (252.0 / len(v)) - 1.0
boot *= 100.0
p_ge50 = float((boot >= 50.0).mean())
print("\nyear-block bootstrap (%d draws, whole years resampled)" % n_boot)
print("  median %.2f%%  p10 %.2f%%  p90 %.2f%%  min %.2f%%  max %.2f%%"
      % (np.median(boot), np.percentile(boot, 10), np.percentile(boot, 90),
         boot.min(), boot.max()))
print("  P(CAGR >= 50%%) = %.3f" % p_ge50)

# ------------------------------------------------------------- 5. plan check
plan = {}
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import honest_ladder as HL
    for label, series in (("full", r), ("no2025", r[r.index.year != 2025]),
                          ("2025_scaled", x)):
        ok, med, p10 = HL.survival(series, 1000, 1)
        plan[label] = dict(surv=ok * 100, median_final=med, p10_final=p10)
        print("  plan %-12s survival %5.1f%%  median final $%s  p10 $%s"
              % (label, ok * 100, format(int(med), ","), format(int(p10), ",")))
except Exception as e:
    print("  plan check skipped: %s" % e)

out = dict(base=dict(cagr=base[0] * 100, sharpe=base[1], dd=base[2] * 100),
           per_year=per_year, loo=loo, neutral=neutral, scaled=scaled,
           boot=dict(median=float(np.median(boot)),
                     p10=float(np.percentile(boot, 10)),
                     p90=float(np.percentile(boot, 90)),
                     p_ge50=p_ge50, n=n_boot),
           plan=plan)
with open(OUT, "w") as f:
    json.dump(out, f, indent=2)
print("\nwrote %s" % OUT)
