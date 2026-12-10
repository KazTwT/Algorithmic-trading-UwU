#!/usr/bin/env python3
"""V19 statarb certification gate (data-feasibility only, NO CAGR).

Frozen experiment from the statarb council: among panel buyback filers with
TTM ``PaymentsForRepurchaseOfCommonStock`` >= $50M, measure what share of
buyback dollars can be priced in the free bundle with >= 200 trading days in
2020 and 2022.  KILL permanently if < 85% of the UNPRICED dollars are priceable.

This is NOT a return engine and inherits no lineage.  The snapshots are current
survivors; the free bundle has no delisted / terminal marks, so an unpriced
filer is unpriced by construction.  Reproduce with::

    python tools/v19_statarb_gate.py --json

Data: data/sec_fundamentals/panel.csv.gz (as-filed) and the free Yahoo
snapshots /tmp/v19_sp1500 + /tmp/v19_stocks.  No paid data, no downloads.
"""

from __future__ import annotations

import argparse
import collections
import csv
import glob
import gzip
import json
import os

import pandas as pd

BUYBACK_TAG = "PaymentsForRepurchaseOfCommonStock"


def load_buybacks(panel_path):
    rows = []
    buy_ciks = set()
    with gzip.open(panel_path, "rt", newline="") as fh:
        for x in csv.DictReader(fh):
            if x["tag"] != BUYBACK_TAG:
                continue
            cik = x["cik"].lstrip("0")
            buy_ciks.add(cik)
            try:
                value = float(x["value"])
            except (TypeError, ValueError):
                continue
            rows.append((cik, x["ddate"], x["qtrs"], value))
    annual = collections.defaultdict(dict)
    quarterly = collections.defaultdict(list)
    for cik, ddate, qtrs, value in rows:
        if qtrs == "4":
            annual[cik][ddate] = value
        elif qtrs == "1":
            quarterly[cik].append((ddate, value))
    ttm = {}
    for cik, lst in quarterly.items():
        seen = {d: v for d, v in lst}
        dates = sorted(seen)
        if len(dates) >= 4:
            ttm[cik] = sum(seen[d] for d in dates[-4:])
    for cik, d in annual.items():
        if d and cik not in ttm:
            dates = sorted(d)
            ttm[cik] = d[dates[-1]]
    return buy_ciks, ttm


def load_year_coverage(price_dirs):
    universe = set()
    for d in price_dirs:
        universe |= {os.path.basename(p)[:-4].upper() for p in glob.glob(os.path.join(d, "*.csv"))}
    coverage = {}
    for ticker in universe:
        for d in price_dirs:
            path = os.path.join(d, f"{ticker}.csv")
            if not os.path.exists(path):
                continue
            try:
                dates = pd.to_datetime(pd.read_csv(path, usecols=[0]).iloc[:, 0], errors="coerce")
                coverage[ticker] = {int(k): int(v) for k, v in dates.dt.year.value_counts().items()}
            except Exception:
                coverage[ticker] = {}
            break
    return coverage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="data/sec_fundamentals/panel.csv.gz")
    ap.add_argument("--price-dirs", nargs="+",
                    default=["/tmp/v19_sp1500", "/tmp/v19_stocks"])
    ap.add_argument("--tickers-json", default="data/sec_fundamentals/company_tickers.json")
    ap.add_argument("--min-buyback-usd", type=float, default=50e6)
    ap.add_argument("--min-days", type=int, default=200)
    ap.add_argument("--years", nargs="+", type=int, default=[2020, 2022])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    buy_ciks, ttm = load_buybacks(a.panel)
    big = {c: v for c, v in ttm.items() if v >= a.min_buyback_usd}
    coverage = load_year_coverage(a.price_dirs)

    with open(a.tickers_json) as fh:
        raw = json.load(fh)
    cik2tick = collections.defaultdict(set)
    for v in raw.values():
        cik2tick[str(v.get("cik_str", "")).lstrip("0")].add(str(v.get("ticker", "")).upper())

    def priceable_both(cik):
        for t in cik2tick.get(cik, ()):
            if t in coverage and all(coverage[t].get(y, 0) >= a.min_days for y in a.years):
                return True
        return False

    def priceable_any(cik):
        for t in cik2tick.get(cik, ()):
            if t in coverage and any(coverage[t].get(y, 0) >= a.min_days for y in a.years):
                return True
        return False

    big_dollars = sum(big.values())
    priced = {c: v for c, v in big.items() if priceable_both(c)}
    unpriced = {c: v for c, v in big.items() if not priceable_both(c)}
    unpriced_dollars = sum(unpriced.values())
    # dollar share of the unpriced cohort that carries a priceable free mark
    unpriced_priceable_any = {c: v for c, v in unpriced.items() if priceable_any(c)}
    out = {
        "gate": "KILL permanently if <85% of UNPRICED >$50M buyback dollars priceable in 2020 OR 2022",
        "panel": a.panel,
        "price_dirs": a.price_dirs,
        "years": a.years,
        "min_days": a.min_days,
        "buyback_filers": len(buy_ciks),
        "big_filers_ge_min": len(big),
        "big_dollars": round(big_dollars, 0),
        "priced_big_filers": len(priced),
        "priced_big_dollars": round(sum(priced.values()), 0),
        "priced_big_dollar_share": round(sum(priced.values()) / big_dollars, 4),
        "unpriced_big_filers": len(unpriced),
        "unpriced_big_dollars": round(unpriced_dollars, 0),
        "unpriced_big_dollar_share": round(unpriced_dollars / big_dollars, 4),
        "unpriced_priceable_any_filers": len(unpriced_priceable_any),
        "unpriced_priceable_any_dollars": round(sum(unpriced_priceable_any.values()), 0),
        "unpriced_priceable_any_dollar_share": round(
            sum(unpriced_priceable_any.values()) / unpriced_dollars, 4) if unpriced_dollars else 0.0,
        "verdict": "KILL" if (unpriced_dollars and
                              sum(unpriced_priceable_any.values()) / unpriced_dollars < 0.85) else "PASS_FEASIBILITY_ONLY",
    }
    print(json.dumps(out, indent=2) if a.json else out)


if __name__ == "__main__":
    main()
