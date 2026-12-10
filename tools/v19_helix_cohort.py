#!/usr/bin/env python3
"""V19 HELIX sustainable-retention cohort census (diagnostic only).

This is the cheap decisive experiment the council authorised for the
concentrated lane: form a FY2021 cohort from point-in-time SEC FSDS annual
facts, split it into sustainable-retention (capex >= depreciation and
CFO >= buyback + capex over FY2019..FY2021) versus faux-shrink
(capex < depreciation) names with net share shrink, then measure the
FY2022 next-open total return on each arm, beta-matched to SPY.

Every number is survivorship-biased (the price snapshot is 2026 survivors)
and non-promotable.  The point is the falsifier, not a CAGR.

Reproducibility:
    python tools/v19_helix_cohort.py --json

Data (free only):
    data/sec_fundamentals/panel.csv.gz   as-filed FSDS panel
    data/sec_fundamentals/company_tickers.json
    /tmp/v19_sp1500/*.csv                price snapshot (2026 survivors)
    /tmp/v19_extra/SPY.csv               market leg for beta matching
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import random
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

FLOW = {
    "PaymentsForRepurchaseOfCommonStock": "bb",
    "PaymentsToAcquirePropertyPlantAndEquipment": "capex",
    "PaymentsToAcquireProductiveAssets": "capex2",
    "DepreciationDepletionAndAmortization": "dep",
    "DepreciationAmortizationAndAccretionNet": "dep2",
    "NetCashProvidedByUsedInOperatingActivities": "cfo",
}
INST = {"CommonStockSharesOutstanding": "shares"}


def _digits(raw: str) -> int:
    return int(re.sub(r"\D", "", raw or "0")[:8] or "0")


def load_panel(panel: Path, cutoff: int, lo: int, hi: int):
    best: Dict[str, Dict[int, Dict[str, Tuple[int, float]]]] = {}
    with gzip.open(panel, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            tag = row["tag"]
            if tag not in FLOW and tag not in INST:
                continue
            try:
                year = int(row["ddate"][:4])
                value = float(row["value"])
                qtrs = int(row["qtrs"] or 0)
                accepted = _digits(row["accepted"])
            except (ValueError, TypeError):
                continue
            if not (lo <= year <= hi) or accepted == 0 or accepted > cutoff:
                continue
            if tag in FLOW and qtrs != 4:
                continue
            if tag in INST and qtrs != 0:
                continue
            key = FLOW.get(tag) or INST[tag]
            bucket = best.setdefault(row["cik"], {}).setdefault(year, {})
            if key not in bucket or accepted < bucket[key][0]:
                bucket[key] = (accepted, value)
    return best


def _get(best, cik: str, year: int, key: str) -> Optional[float]:
    hit = best.get(cik, {}).get(year, {}).get(key)
    return hit[1] if hit else None


def build_cohort(best, cik2ticker):
    cohort = []
    for cik in best:
        sh0 = _get(best, cik, 2018, "shares")
        sh1 = _get(best, cik, 2021, "shares")
        if sh0 is None or sh1 is None or sh0 <= 0 or sh1 <= 0:
            continue
        buy = sum(_get(best, cik, y, "bb") or 0.0 for y in (2019, 2020, 2021))
        if buy <= 0:
            continue
        capex = sum(
            (_get(best, cik, y, "capex") or 0.0) + (_get(best, cik, y, "capex2") or 0.0)
            for y in (2019, 2020, 2021)
        )
        dep = sum(
            (_get(best, cik, y, "dep") or 0.0) + (_get(best, cik, y, "dep2") or 0.0)
            for y in (2019, 2020, 2021)
        )
        cfo = sum(_get(best, cik, y, "cfo") or 0.0 for y in (2019, 2020, 2021))
        shrink = sh0 - sh1
        if shrink <= 0:
            continue
        ticker = cik2ticker.get(cik)
        if not ticker:
            continue
        sustainable = capex >= dep and cfo >= buy + capex
        faux = capex < dep
        if not (sustainable or faux):
            continue
        cohort.append(
            {
                "cik": cik,
                "ticker": ticker,
                "arm": "sustainable" if sustainable else "faux",
                "shrink_pct": shrink / sh0,
            }
        )
    return cohort


def load_prices(path: Path) -> Dict[date, Tuple[float, float]]:
    rows = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for raw in reader:
            if len(raw) < 7:
                continue
            try:
                day = datetime.strptime(raw[0][:10], "%Y-%m-%d").date()
                values = [float(item) for item in raw[1:7]]
            except (ValueError, TypeError):
                continue
            rows.append((day, values))
    if not rows:
        return {}
    a = sorted(v[4] for _, v in rows)[len(rows) // 2]
    b = sorted(v[5] for _, v in rows)[len(rows) // 2]
    adj_idx = 4 if a < b else 5  # volume is the larger-magnitude column
    out = {}
    for day, values in rows:
        adj = values[adj_idx]
        if adj > 0:
            out[day] = (values[0], adj)
    return out


def _first_on_or_after(days, target):
    for day in days:
        if day >= target:
            return day
    return None


def _window_return(series, start, end):
    days = sorted(series)
    a = _first_on_or_after(days, start)
    b = _first_on_or_after(days, end)
    if a is None or b is None or a >= b:
        return None
    return series[b][1] / series[a][1] - 1.0


def _beta(series, market, start, end):
    days = [d for d in sorted(series) if start <= d < end]
    rs, rm = [], []
    for i in range(1, len(days)):
        d0, d1 = days[i - 1], days[i]
        if d0 not in market or d1 not in market or series[d0][1] <= 0:
            continue
        rs.append(series[d1][1] / series[d0][1] - 1.0)
        rm.append(market[d1][1] / market[d0][1] - 1.0)
    if len(rs) < 60:
        return None
    ms = sum(rs) / len(rs)
    mm = sum(rm) / len(rm)
    cov = sum((rs[i] - ms) * (rm[i] - mm) for i in range(len(rs))) / len(rs)
    var = sum((x - mm) ** 2 for x in rm) / len(rm)
    return cov / var if var > 0 else None


def _mean(values):
    return sum(values) / len(values) if values else float("nan")


def _median(values):
    ordered = sorted(values)
    return ordered[len(ordered) // 2] if ordered else float("nan")


def _bootstrap_spread(a, b, draws=5000, seed=7):
    rng = random.Random(seed)
    out = []
    for _ in range(draws):
        out.append(_mean([rng.choice(a) for _ in a]) - _mean([rng.choice(b) for _ in b]))
    out.sort()
    return out[int(0.025 * draws)], out[int(0.975 * draws)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", default="data/sec_fundamentals/panel.csv.gz")
    parser.add_argument("--tickers", default="data/sec_fundamentals/company_tickers.json")
    parser.add_argument("--prices", default="/tmp/v19_sp1500")
    parser.add_argument("--spy", default="/tmp/v19_extra/SPY.csv")
    parser.add_argument("--cutoff", type=int, default=20220430)
    parser.add_argument("--buy", default="2022-05-02")
    parser.add_argument("--sell", default="2023-05-01")
    parser.add_argument("--beta-start", default="2021-05-01")
    parser.add_argument("--beta-end", default="2022-05-01")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    panel, tickers, prices, spy = Path(args.panel), Path(args.tickers), Path(args.prices), Path(args.spy)
    if not panel.exists() or not tickers.exists() or not spy.exists():
        print(json.dumps({"error": "missing required free data", "panel": str(panel), "spy": str(spy)}))
        return 2

    best = load_panel(panel, args.cutoff, 2018, 2021)
    mapping = json.loads(tickers.read_text())
    rows = mapping.values() if isinstance(mapping, dict) else mapping
    cik2ticker = {str(r["cik_str"]): r["ticker"].upper() for r in rows}
    cohort = build_cohort(best, cik2ticker)

    market = load_prices(spy)
    buy = datetime.strptime(args.buy, "%Y-%m-%d").date()
    sell = datetime.strptime(args.sell, "%Y-%m-%d").date()
    bstart = datetime.strptime(args.beta_start, "%Y-%m-%d").date()
    bend = datetime.strptime(args.beta_end, "%Y-%m-%d").date()
    spy_ret = _window_return(market, buy, sell)

    by_arm = defaultdict(list)
    measured = 0
    for name in cohort:
        path = prices / f"{name['ticker']}.csv"
        if not path.exists():
            continue
        series = load_prices(path)
        if len(series) < 300:
            continue
        ret = _window_return(series, buy, sell)
        if ret is None:
            continue
        beta = _beta(series, market, bstart, bend)
        alpha = ret - (beta if beta is not None else 1.0) * spy_ret
        by_arm[name["arm"]].append({"ticker": name["ticker"], "ret": ret, "beta": beta, "alpha": alpha, "shrink": name["shrink_pct"]})
        measured += 1

    def summarize(items):
        if not items:
            return None
        return {
            "n": len(items),
            "mean_ret": _mean([x["ret"] for x in items]),
            "median_ret": _median([x["ret"] for x in items]),
            "mean_alpha": _mean([x["alpha"] for x in items]),
            "median_alpha": _median([x["alpha"] for x in items]),
            "mean_beta": _mean([(x["beta"] if x["beta"] is not None else 1.0) for x in items]),
            "mean_shrink": _mean([x["shrink"] for x in items]),
        }

    sustain = summarize(by_arm["sustainable"])
    faux = summarize(by_arm["faux"])
    out = {
        "survivorship_biased": True,
        "promotable": False,
        "method": "FY2021 cohort, one-session-delay next-open, adjclose, 70bp+25bp charged in the full engine; this census is a raw total-return spread",
        "window": [args.buy, args.sell],
        "ciks_with_data": len(best),
        "cohort_total": len(cohort),
        "arm_counts": dict(Counter(n["arm"] for n in cohort)),
        "measured_with_prices": measured,
        "spy_ret": spy_ret,
        "sustainable": sustain,
        "faux": faux,
    }
    if sustain and faux:
        s_alpha = [x["alpha"] for x in by_arm["sustainable"]]
        f_alpha = [x["alpha"] for x in by_arm["faux"]]
        lo, hi = _bootstrap_spread(s_alpha, f_alpha)
        out["raw_spread"] = sustain["mean_ret"] - faux["mean_ret"]
        out["alpha_spread"] = sustain["mean_alpha"] - faux["mean_alpha"]
        out["alpha_spread_ci95"] = [lo, hi]
        out["alpha_spread_halfwidth"] = (hi - lo) / 2.0

    print(json.dumps(out, indent=2, default=str) if args.json else json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
