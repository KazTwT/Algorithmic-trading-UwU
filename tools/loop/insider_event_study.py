"""Event study: what actually happens after an insider open-market cluster?

A backtest dilutes a signal with position sizing, holding rules and costs. This
measures the raw edge: for every month with >=2 insiders buying in the previous
60 days, compare the forward 3/6/12-month return with the equal-weight universe
over the same months.

The t-stat is computed on monthly cohorts (one observation per month), not on
overlapping events, so it is not inflated by cross-correlation.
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
INSIDER_CANDIDATES = (
    "data/sec_insiders/insider_purchases_clean.csv.gz",
    "data/sec_insiders/insider_purchases.csv.gz",
)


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
    return {
        "n": len(values),
        "mean": mean,
        "t": mean / sem if sem > 0 else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--start", default="2011-06-30")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--out", default="results/insider_event_study.json")
    parser.add_argument("--buyers", type=int, default=2)
    parser.add_argument("--window-days", type=int, default=60)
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

    cohorts = {3: [], 6: [], 12: []}
    event_counts = {3: 0, 6: 0, 12: 0}

    for index, month in enumerate(months):
        start = month - pd.Timedelta(days=args.window_days)
        recent = insiders[
            (insiders["filing_date"] > start) & (insiders["filing_date"] <= month)
        ]
        if recent.empty:
            continue
        clusters = (
            recent.groupby("ticker")
            .agg(buyers=("owner_cik", "nunique"))
            .reset_index()
        )
        clusters = clusters[clusters["buyers"] >= args.buyers]
        if clusters.empty:
            continue

        for horizon in (3, 6, 12):
            if index + horizon >= len(months):
                continue
            future = months[index + horizon]
            market_returns = []
            for ticker, series in prices.items():
                if month not in series.index or future not in series.index:
                    continue
                a = float(series.loc[month])
                b = float(series.loc[future])
                if a > 0 and b > 0:
                    market_returns.append(b / a - 1.0)
            if len(market_returns) < 50:
                continue
            benchmark = sum(market_returns) / len(market_returns)

            event_returns = []
            for ticker in clusters["ticker"]:
                series = prices.get(ticker)
                if series is None or month not in series.index or future not in series.index:
                    continue
                a = float(series.loc[month])
                b = float(series.loc[future])
                if a > 0 and b > 0:
                    event_returns.append(b / a - 1.0)
            if len(event_returns) < 3:
                continue
            excess = sum(event_returns) / len(event_returns) - benchmark
            cohorts[horizon].append(excess)
            event_counts[horizon] += len(event_returns)

    summary = {}
    for horizon in (3, 6, 12):
        stats = mean_sem(cohorts[horizon])
        stats["events"] = event_counts[horizon]
        stats["mean_excess_pct"] = stats["mean"] * 100 if stats["mean"] is not None else None
        summary[f"{horizon}m"] = stats

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "start": args.start,
            "end": args.end,
            "buyers": args.buyers,
            "window_days": args.window_days,
        },
        "universe": {"price_tickers": len(prices), "survivorship_biased": True},
        "summary": summary,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
