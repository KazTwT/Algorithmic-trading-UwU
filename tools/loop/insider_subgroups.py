"""Event study with subgroup attribution.

Question: WHERE is the insider-cluster excess largest? Slicing the same 6,000
events by cluster size, market cap, buyback funding, insider role and how
washed-out the price is gives an evidence-based answer instead of a parameter
search.

For each month and subgroup, the mean forward excess is computed, then the
t-stat is taken across monthly cohorts so overlapping events do not inflate it.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cluster_backtest import (  # noqa: E402
    load_fundamentals,
    load_insiders,
    load_prices,
    month_ends,
)

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = ("data/sec_insiders/insider_purchases.csv.gz",)

HORIZON = 12


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def mean_sem(values):
    values = [v for v in values if v is not None and math.isfinite(v)]
    if len(values) < 3:
        return {"n": len(values), "mean": None, "t": None}
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    sem = math.sqrt(var / len(values))
    return {"n": len(values), "mean": mean, "t": mean / sem if sem > 0 else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--start", default="2011-06-30")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--out", default="results/insider_subgroups.json")
    args = parser.parse_args(argv)

    price_dir = _pick(PRICE_CANDIDATES, args.prices)
    fund_path = _pick(FUNDAMENTAL_CANDIDATES, args.fundamentals)
    insider_path = _pick(INSIDER_CANDIDATES, args.insiders)
    missing = [
        name
        for name, value in (
            ("prices", price_dir),
            ("fundamentals", fund_path),
            ("insiders", insider_path),
        )
        if value is None
    ]
    if missing:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": missing}, indent=2))
        return 2

    prices = load_prices(price_dir)
    fundamentals = load_fundamentals(fund_path)
    insiders = load_insiders(insider_path)
    months = month_ends(pd.Timestamp(args.start), pd.Timestamp(args.end))

    buckets: dict[str, dict[str, list[float]]] = {
        "all": {},
        "buyers_2": {},
        "buyers_3plus": {},
        "mcap_small": {},
        "mcap_mid": {},
        "mcap_large": {},
        "buyback_yes": {},
        "buyback_no": {},
        "washed": {},
        "not_washed": {},
        "officer": {},
        "no_officer": {},
    }
    event_counts = {k: 0 for k in buckets}

    for index, month in enumerate(months):
        if index + HORIZON >= len(months):
            continue
        future = months[index + HORIZON]
        start = month - pd.Timedelta(days=60)
        recent = insiders[
            (insiders["filing_date"] > start) & (insiders["filing_date"] <= month)
        ]
        if recent.empty:
            continue
        clusters = (
            recent.groupby("ticker")
            .agg(buyers=("owner_cik", "nunique"), value=("value", "sum"))
            .reset_index()
        )
        clusters = clusters[clusters["buyers"] >= 2]
        if clusters.empty:
            continue

        # Point-in-time fundamentals and the benchmark for this month.
        eligible = fundamentals[fundamentals["filed"] <= month]
        if eligible.empty:
            continue
        fund = eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1).set_index("ticker")

        market_returns = []
        for ticker, series in prices.items():
            if month in series.index and future in series.index:
                a, b = float(series.loc[month]), float(series.loc[future])
                if a > 0 and b > 0:
                    market_returns.append(b / a - 1.0)
        if len(market_returns) < 50:
            continue
        benchmark = sum(market_returns) / len(market_returns)

        officer_map = (
            recent.groupby("ticker")["relationship"]
            .apply(lambda values: values.fillna("").str.contains("Officer|Director", case=False).any())
            .to_dict()
        )
        cohort: dict[str, list[float]] = {k: [] for k in buckets}
        for _, cluster in clusters.iterrows():
            ticker = cluster["ticker"]
            series = prices.get(ticker)
            if series is None or month not in series.index or future not in series.index:
                continue
            if ticker not in fund.index:
                continue
            a, b = float(series.loc[month]), float(series.loc[future])
            if a <= 0 or b <= 0:
                continue
            excess = (b / a - 1.0) - benchmark
            row = fund.loc[ticker]
            shares = row.get("shares")
            buyback = row.get("buyback") or 0.0
            if shares is None or not math.isfinite(float(shares)) or shares <= 0:
                continue
            mcap = float(shares) * a
            high = float(series.loc[:month].tail(12).max())
            washed = a <= 0.80 * high if high > 0 else False

            cohort["all"].append(excess)
            cohort["buyers_2" if cluster["buyers"] == 2 else "buyers_3plus"].append(excess)
            if mcap < 1e9:
                cohort["mcap_small"].append(excess)
            elif mcap < 5e9:
                cohort["mcap_mid"].append(excess)
            else:
                cohort["mcap_large"].append(excess)
            cohort["buyback_yes" if buyback > 0 else "buyback_no"].append(excess)
            cohort["washed" if washed else "not_washed"].append(excess)
            cohort["officer" if officer_map.get(ticker) else "no_officer"].append(excess)

        for key, values in cohort.items():
            if values:
                buckets[key].setdefault("cohorts", []).append(sum(values) / len(values))
                event_counts[key] += len(values)

    summary = {}
    for key, data in buckets.items():
        stats = mean_sem(data.get("cohorts", []))
        stats["events"] = event_counts[key]
        stats["mean_excess_pct"] = stats["mean"] * 100 if stats["mean"] is not None else None
        summary[key] = stats

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "horizon_months": HORIZON,
        "universe": {"price_tickers": len(prices), "survivorship_biased": True},
        "summary": summary,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for key, stats in summary.items():
        print(
            f"{key:14s} events {stats['events']:>5}  excess {stats['mean_excess_pct'] or 0:6.2f}%  "
            f"t {stats['t'] or 0:5.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
