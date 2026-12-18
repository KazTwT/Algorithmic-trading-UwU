"""Is the cluster cap look-ahead biased? Rebuild clusters annually, honestly.

`sharpe_lab.py` does `LABELS = cluster_labels(RET.loc[V8.START:])` - one k-means
over the WHOLE backtest. Every rebalance in 2017 is therefore told which names
will co-move with which through 2024. That is look-ahead.

This script rebuilds the label dict once per calendar year from returns strictly
before that year, then dispatches on the row's year inside `sel`. Everything else
is identical: same engine, same 5% financing, same beta path convention (taken
from the uncapped book built with the SAME label set).

Variants
  full      reported config, full-period labels          (the biased number)
  hist      annual historical labels, unseen -> cluster -1
  hist_u    annual historical labels, unseen -> unique id (cap cannot bind)
  hist_unc  annual historical labels, no beta cap, lev 3.50

Writes results/lookahead_lab.json.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
import sharpe_lab as SL
from sharpe_lab import (ARGS, C, SPY, G, COMP, LABELS, FLOOR, CAP, RET,
                        capped_select, beta_path, beta_cap, stats, survival,
                        N_BOOT)
from sector_lab import cluster_labels

OUT = os.path.join("results", "lookahead_lab.json")
FIN = 0.05
LEV = 3.50
BCAP = 1.25
LOOK = 85


def build2(lev=LEV, max_name=None, weight_fn=None, cashflow=None, expo2=None,
           cap=CAP, sel=None, fin_spread=FIN):
    mn = lev / EF.TOP_N if max_name is None else max_name
    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = sel if sel is not None else capped_select(LABELS, cap)
        V8.MAX_LEV = lev
        a = list(ARGS)
        a[7] = COMP
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=mn,
                             target_vol=0.99, regime_series=G,
                             weight_fn=weight_fn, cashflow=cashflow, expo2=expo2,
                             fin_spread=fin_spread)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, eq, info


def measure(name, **kw):
    t0 = time.time()
    r, eq, info = build2(**kw)
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    h = len(r) // 2
    s1, s2 = stats(r.iloc[:h]), stats(r.iloc[h:])
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               gross=round(float(info["avg_gross"]), 3),
               h1_sharpe=round(s1["sharpe"], 3),
               h2_sharpe=round(s2["sharpe"], 3),
               h1_cagr=round(s1["cagr"] * 100, 2),
               h2_cagr=round(s2["cagr"] * 100, 2),
               secs=round(time.time() - t0, 1))
    print(f"{name:<22} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} gross {row['gross']:>5} "
          f"| h1 {row['h1_sharpe']:>6} h2 {row['h2_sharpe']:>6} "
          f"({row['secs']}s)", flush=True)
    return row, eq


def annual_labels(unique_unseen=False):
    """{year: {ticker: cluster}} built only from data before that year."""
    idx = RET.index
    years = sorted({d.year for d in idx if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        cut = pd.Timestamp(f"{y - 1}-12-31")
        hist = RET.loc[:cut]
        if len(hist) < 300:
            out[y] = dict(LABELS)
            print(f"  {y}: only {len(hist)} rows of history, using full labels")
            continue
        lab = cluster_labels(hist)
        out[y] = lab
        print(f"  {y}: {len(hist)} rows, {len(lab)} names, "
              f"{len(set(lab.values()))} clusters", flush=True)
    return out


def sel_hist(by_year, cap, unique_unseen=False):
    def sel(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        y = RET.index[j].year
        labels = by_year.get(y) or by_year[max(by_year)]
        if unique_unseen:
            labels = dict(labels)
            for t in comp.index:
                if t not in labels:
                    labels[t] = 10_000 + hash(t) % 100_000
        return capped_select(labels, cap)(C_, V, member, comp, sma200, dvol,
                                          atrp, pos, j, top_n)
    return sel


def main():
    rows = []
    print("building annual label sets", flush=True)
    by_year = annual_labels()

    # --- A: the reported (biased) config. Beta path comes from the 2.50x
    #        uncapped book, per the standing convention - never from the book
    #        under test.
    base, eq_base = measure("full 2.50x uncapped", lev=2.50)
    rows.append(base)
    bpath = beta_path(eq_base.pct_change(), SPY, LOOK)
    row, _ = measure("full labels + Bcap1.25", expo2=beta_cap(bpath, BCAP))
    rows.append(row)

    # --- B: honest annual labels
    for tag, uniq in (("hist", False), ("hist_u", True)):
        sel = sel_hist(by_year, CAP, unique_unseen=uniq)
        _, eq_u = measure(f"{tag} 2.50x uncapped", lev=2.50, sel=sel)
        bp = beta_path(eq_u.pct_change(), SPY, LOOK)
        row, _ = measure(f"{tag} + Bcap1.25", sel=sel, expo2=beta_cap(bp, BCAP))
        rows.append(row)

    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
