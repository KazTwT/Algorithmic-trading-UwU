#!/usr/bin/env python3
"""Deterministic overnight/intraday session diagnostic for the V19 statarb lane.

Reads committed Yahoo daily CSVs (date,open,high,low,close,?,?) where the last
two columns are volume and adjclose in EITHER order, decomposes each stock's
return into overnight (prior close -> open) and intraday (open -> close), and
reports the cross-sectional relation between the overnight gap and the
subsequent intraday return. Survivorship-biased, non-promotable, gross only.
"""
import argparse
import glob
import json
import os
import sys

import numpy as np
import pandas as pd


def _load(path):
    d = pd.read_csv(path)
    cols = list(d.columns)
    if len(cols) < 7:
        return None
    body = d[cols[5]].to_numpy(dtype="float64")
    tail = d[cols[6]].to_numpy(dtype="float64")
    body_m = np.nanmedian(np.abs(body)) if len(body) else 0.0
    tail_m = np.nanmedian(np.abs(tail)) if len(tail) else 0.0
    if body_m >= tail_m:
        vol_col, adj_col = cols[5], cols[6]
    else:
        vol_col, adj_col = cols[6], cols[5]
    out = pd.DataFrame({
        "date": pd.to_datetime(d[cols[0]]),
        "open": pd.to_numeric(d[cols[1]], errors="coerce"),
        "close": pd.to_numeric(d[cols[4]], errors="coerce"),
    }).dropna()
    out = out.sort_values("date").set_index("date")
    out["gap"] = out["open"] / out["close"].shift(1) - 1.0
    out["intra"] = out["close"] / out["open"] - 1.0
    return out[["gap", "intra"]]


def _rank_rho(g, r, minn=20):
    m = g.notna() & r.notna()
    if m.sum() < minn:
        return None
    gg = g[m].rank()
    rr = r[m].rank()
    gg = gg - gg.mean()
    rr = rr - rr.mean()
    den = gg.std(ddof=0) * rr.std(ddof=0)
    if not den:
        return None
    return float((gg * rr).mean() / den)


def run(data_glob, min_names=20, min_book=40, top=0.2, bot=0.2):
    frames = {}
    for f in sorted(glob.glob(data_glob)):
        t = os.path.basename(f)[:-4]
        try:
            o = _load(f)
        except Exception:
            o = None
        if o is not None and len(o) > 60:
            frames[t] = o
    if not frames:
        print(json.dumps({"error": "no usable files", "glob": data_glob}))
        return 1
    px = pd.concat(frames, axis=1)
    gap = px.xs("gap", level=1, axis=1)
    intra = px.xs("intra", level=1, axis=1)
    common = gap.index.intersection(intra.index)
    gap, intra = gap.loc[common], intra.loc[common]

    rhos, spreads = [], []
    for dt in gap.index:
        g, r = gap.loc[dt], intra.loc[dt]
        v = _rank_rho(g, r, minn=min_names)
        if v is not None:
            rhos.append(v)
        m = g.notna() & r.notna()
        if m.sum() >= min_book:
            gg, rr = g[m], r[m]
            lo = gg <= gg.quantile(bot)
            hi = gg >= gg.quantile(1 - top)
            if lo.sum() >= 5 and hi.sum() >= 5:
                spreads.append(float(rr[hi].mean() - rr[lo].mean()))
    rhos, spreads = np.asarray(rhos), np.asarray(spreads)

    def tt(a):
        if len(a) < 2 or a.std(ddof=1) == 0:
            return None
        return float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a))))

    out = {
        "data_glob": data_glob,
        "names": int(gap.shape[1]),
        "days": int(len(common)),
        "start": str(common.min().date()) if len(common) else None,
        "end": str(common.max().date()) if len(common) else None,
        "mean_abs_gap_pct": float(gap.abs().mean().mean() * 100),
        "mean_abs_intra_pct": float(intra.abs().mean().mean() * 100),
        "mean_gap_bps": float(gap.mean().mean() * 1e4),
        "mean_intra_bps": float(intra.mean().mean() * 1e4),
        "rho_gap_intra_mean": float(rhos.mean()),
        "rho_t": tt(rhos),
        "rho_positive_pct": float((rhos > 0).mean() * 100),
        "quintile_high_minus_low_gap_intra_bps": float(spreads.mean() * 1e4),
        "quintile_t": tt(spreads),
        "premium_gross_cagr_approx": float(spreads.mean() * 252),
        "note": "survivorship-biased; gross; not promotion evidence",
    }
    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_stocks/*.csv")
    ap.add_argument("--min-names", type=int, default=20)
    a = ap.parse_args()
    run(a.data, min_names=a.min_names)
