"""decay_lab.py -- why does h1 Sharpe (1.43) beat h2 Sharpe (1.02)?

Decomposes the decay into: raw signal vs leverage/caps, mean vs vol,
step vs drift, and single-year concentration.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap
from lookahead_lab import build2, sel_hist, LOOK
from lev50_dd import annual, resid, beta_to
from triple_plan import stats

FIN = 0.025
LEV = 5.00
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "..", "..", "results", "decay_lab.json")


def halves(r):
    rr = r.dropna()
    h = len(rr) // 2
    return stats(rr.iloc[:h]), stats(rr.iloc[h:]), rr.index[h]


def decomp(r):
    """Split Sharpe into mean and vol contributions."""
    rr = r.dropna()
    h = len(rr) // 2
    a, b = rr.iloc[:h], rr.iloc[h:]
    return dict(
        h1_mean=a.mean() * 252 * 100, h1_vol=a.std() * np.sqrt(252) * 100,
        h2_mean=b.mean() * 252 * 100, h2_vol=b.std() * np.sqrt(252) * 100,
        h1_skew=float(a.skew()), h2_skew=float(b.skew()),
        h1_kurt=float(a.kurt()), h2_kurt=float(b.kurt()),
    )


def yearly(r):
    rr = r.dropna()
    out = []
    for y, g in rr.groupby(rr.index.year):
        s = stats(g)
        out.append(dict(year=int(y), n=len(g), cagr=s["cagr"] * 100,
                        sharpe=s["sharpe"], maxdd=s["max_dd"] * 100,
                        mean=g.mean() * 252 * 100,
                        vol=g.std() * np.sqrt(252) * 100))
    return out


def roll_sharpe(r, win=252):
    rr = r.dropna()
    m = rr.rolling(win).mean()
    s = rr.rolling(win).std()
    rs = (m / s * np.sqrt(252)).dropna()
    # sample at each year end
    pts = []
    for y in sorted(set(rs.index.year)):
        sub = rs[rs.index.year == y]
        if len(sub):
            pts.append(dict(year=int(y), date=str(sub.index[-1].date()),
                            sharpe=float(sub.iloc[-1])))
    return pts


def main():
    t_all = time.time()
    sel = sel_hist(annual(0), 6)
    r_u, eq_u, _ = build2(lev=2.50, sel=sel)
    idx = eq_u.index
    r_full = pd.Series(np.nan, index=idx, dtype=float)
    r_full.loc[r_u.index] = r_u.to_numpy(dtype=float)

    bp = beta_path(r_full, SPY, LOOK)
    fq = beta_to(r_full, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    fh = beta_to(r_full, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    cs = [beta_cap(bp, 0.95), beta_cap(fq, 1.25), beta_cap(fh, 0.75)]

    def expo(j, e, c=cs):
        return c[0](j, e) * c[1](j, e) * c[2](j, e)

    out = dict(configs=[])

    # 1. raw signal: unlevered, no caps, no financing
    r_raw, eq_raw, info_raw = build2(lev=1.00, sel=sel, fin_spread=0.0)
    # 2. levered but uncapped, no financing
    r_lev, eq_lev, info_lev = build2(lev=LEV, sel=sel, fin_spread=0.0)
    # 3. headline
    r_h, eq_h, info_h = build2(lev=LEV, sel=sel, fin_spread=FIN, expo2=expo)

    for name, r, info in [("raw base8 (1.0x, no caps, no fin)", r_raw, info_raw),
                          ("5.0x uncapped, no fin", r_lev, info_lev),
                          ("headline 5.0x capped, fin 2.5%", r_h, info_h)]:
        s1, s2, split = halves(r)
        d = decomp(r)
        row = dict(name=name, split=str(split.date()),
                   cagr=stats(r)["cagr"] * 100, sharpe=stats(r)["sharpe"],
                   maxdd=stats(r)["max_dd"] * 100,
                   gross=float(info["avg_gross"]),
                   h1_sharpe=s1["sharpe"], h2_sharpe=s2["sharpe"],
                   h1_cagr=s1["cagr"] * 100, h2_cagr=s2["cagr"] * 100,
                   decay=s1["sharpe"] - s2["sharpe"],
                   yearly=yearly(r), roll=roll_sharpe(r), **d)
        out["configs"].append(row)
        print(f"\n{name}", flush=True)
        print(f"  full  cagr {row['cagr']:6.2f}  sh {row['sharpe']:.3f}  "
              f"dd {row['maxdd']:7.2f}  gross {row['gross']:.3f}", flush=True)
        print(f"  h1    cagr {row['h1_cagr']:6.2f}  sh {row['h1_sharpe']:.3f}  "
              f"mean {d['h1_mean']:6.2f}  vol {d['h1_vol']:6.2f}", flush=True)
        print(f"  h2    cagr {row['h2_cagr']:6.2f}  sh {row['h2_sharpe']:.3f}  "
              f"mean {d['h2_mean']:6.2f}  vol {d['h2_vol']:6.2f}", flush=True)
        print(f"  decay {row['decay']:+.3f}   split {row['split']}", flush=True)
        print("  yearly:", flush=True)
        for y in row["yearly"]:
            print(f"    {y['year']}  n{y['n']:4d}  cagr {y['cagr']:7.2f}  "
                  f"sh {y['sharpe']:6.3f}  dd {y['maxdd']:7.2f}  "
                  f"mean {y['mean']:6.2f}  vol {y['vol']:6.2f}", flush=True)
        print("  rolling 252d Sharpe at year end:", flush=True)
        print("    " + "  ".join(f"{p['year']}:{p['sharpe']:.2f}"
                                 for p in row["roll"]), flush=True)

    # 4. drop-2022 test on the headline
    rr = r_h.dropna()
    for drop in [2022, 2020, 2025]:
        sub = rr[rr.index.year != drop]
        s1, s2, _ = halves(sub)
        print(f"\nheadline drop {drop}: h1 {s1['sharpe']:.3f}  "
              f"h2 {s2['sharpe']:.3f}  decay {s1['sharpe']-s2['sharpe']:+.3f}",
              flush=True)
        out.setdefault("drops", []).append(
            dict(drop=drop, h1=s1["sharpe"], h2=s2["sharpe"]))

    with open(OUT, "w") as f:
        json.dump(dict(out, secs=round(time.time() - t_all, 1)), f, indent=2)
    print(f"\nwrote {OUT}  ({round(time.time() - t_all, 1)}s)", flush=True)


if __name__ == "__main__":
    main()
