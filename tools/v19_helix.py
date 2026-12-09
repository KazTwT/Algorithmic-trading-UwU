#!/usr/bin/env python3
"""Deterministic runner for the V19 HELIX concentrated-stock engine.

Free data only.  The runner refuses to invent a return when point-in-time
fundamentals are absent; it prints the exact missing artifact instead.
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date, datetime
from pathlib import Path
import sys
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trading.services.strategy_v19_helix import (  # noqa: E402
    Fundamental,
    FundamentalPanel,
    HelixConfig,
    run_backtest,
)


PRICE_CANDIDATES = (
    Path("data/yahoo_stocks"),
    Path("/tmp/v19_stocks"),
)
FUNDAMENTAL_CANDIDATES = (
    Path("data/sec_fundamentals/annual.csv"),
    Path("data/fundamentals/annual.csv"),
)
REQUIRED_FUNDAMENTAL_COLUMNS = (
    "ticker",
    "fiscal_year",
    "filed",
    "nopat",
    "invested_capital",
    "shares",
    "cfo",
    "net_income",
    "total_assets",
    "net_debt",
    "ebitda",
    "sector",
)


def _pick_existing(candidates: Tuple[Path, ...], explicit: str | None) -> Path | None:
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _read_prices(directory: Path) -> Dict[str, Dict[date, Tuple[float, float, float]]]:
    prices: Dict[str, Dict[date, Tuple[float, float, float]]] = {}
    for path in sorted(directory.glob("*.csv")):
        ticker = path.stem.upper()
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if not header or len(header) < 7:
                continue
            rows: List[Tuple[date, float, float, float, float, float, float]] = []
            for raw in reader:
                if len(raw) < 7:
                    continue
                try:
                    day = datetime.strptime(raw[0][:10], "%Y-%m-%d").date()
                    values = [float(item) for item in raw[1:7]]
                except (ValueError, TypeError):
                    continue
                rows.append((day, *values))
        if not rows:
            continue
        fifth = sorted(row[5] for row in rows)[len(rows) // 2]
        sixth = sorted(row[6] for row in rows)[len(rows) // 2]
        volume_second = fifth > 1_000_000 and sixth < 100_000
        volume_first = sixth > 1_000_000 and fifth < 100_000
        if not (volume_second or volume_first):
            volume_second = fifth > sixth
        series: Dict[date, Tuple[float, float, float]] = {}
        for day, _open, _high, _low, close, col5, col6 in rows:
            volume = col5 if volume_second else col6
            adjclose = col6 if volume_second else col5
            if close <= 0 or adjclose <= 0 or volume <= 0:
                continue
            factor = adjclose / close
            series[day] = (_open * factor, adjclose, close)
        if series:
            prices[ticker] = series
    return prices


def _load_fundamentals(path: Path) -> FundamentalPanel:
    rows: List[Fundamental] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in REQUIRED_FUNDAMENTAL_COLUMNS if name not in (reader.fieldnames or ())]
        if missing:
            raise ValueError(f"fundamentals file missing columns: {missing}")
        for raw in reader:
            try:
                rows.append(
                    Fundamental(
                        ticker=raw["ticker"].strip().upper(),
                        fiscal_year=int(raw["fiscal_year"]),
                        filed=datetime.strptime(raw["filed"][:10], "%Y-%m-%d").date(),
                        nopat=float(raw["nopat"]),
                        invested_capital=float(raw["invested_capital"]),
                        shares=float(raw["shares"]),
                        cfo=float(raw["cfo"]),
                        net_income=float(raw["net_income"]),
                        total_assets=float(raw["total_assets"]),
                        net_debt=float(raw["net_debt"]),
                        ebitda=float(raw["ebitda"]),
                        sector=raw.get("sector", "").strip(),
                    )
                )
            except (ValueError, KeyError):
                continue
    return FundamentalPanel(rows)


def _synthetic_check() -> int:
    day = date(2020, 5, 1)
    rows = []
    for index, ticker in enumerate(("AAA", "BBB", "CCC", "DDD")):
        rows.append(
            Fundamental(
                ticker=ticker,
                fiscal_year=2019,
                filed=date(2020, 2, 1),
                nopat=100.0 + index * 10,
                invested_capital=500.0,
                shares=100.0,
                cfo=90.0,
                net_income=80.0,
                total_assets=1000.0,
                net_debt=100.0,
                ebitda=100.0,
                sector="Technology",
            )
        )
        rows.append(
            Fundamental(
                ticker=ticker,
                fiscal_year=2016,
                filed=date(2017, 2, 1),
                nopat=40.0,
                invested_capital=400.0,
                shares=110.0 + index,
                cfo=40.0,
                net_income=35.0,
                total_assets=900.0,
                net_debt=120.0,
                ebitda=100.0,
                sector="Technology",
            )
        )
    panel = FundamentalPanel(rows)
    prices = {}
    for ticker in ("AAA", "BBB", "CCC", "DDD"):
        prices[ticker] = {date(2020, 5, 1): (10.0, 10.1, 10.0), date(2020, 5, 4): (10.1, 10.2, 10.1)}
    metrics, _, _ = run_backtest(prices, panel, HelixConfig(rebalance_month=5), start=date(2020, 5, 1))
    print(json.dumps({"status": "SYNTHETIC_CHECK_OK", "cagr": metrics.cagr, "days": metrics.end.isoformat()}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None, help="directory of per-ticker Yahoo CSVs")
    parser.add_argument("--fundamentals", default=None, help="annual point-in-time fundamentals CSV")
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    parser.add_argument("--cost-multiplier", type=float, default=1.0)
    parser.add_argument("--synthetic-check", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.synthetic_check:
        return _synthetic_check()

    price_dir = _pick_existing(PRICE_CANDIDATES, args.prices)
    if price_dir is None:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": "stock price CSV directory"}))
        return 2
    prices = _read_prices(price_dir)
    if not prices:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": f"no usable CSVs under {price_dir}"}))
        return 2

    fundamental_path = _pick_existing(FUNDAMENTAL_CANDIDATES, args.fundamentals)
    if fundamental_path is None:
        payload = {
            "status": "DATA_BLOCKER",
            "strategy": "HELIX",
            "engine": "incremental-ROIC x net-share-retirement concentration",
            "prices_found": len(prices),
            "price_source": str(price_dir),
            "missing": "point-in-time annual fundamentals panel",
            "searched": [str(p) for p in FUNDAMENTAL_CANDIDATES],
            "required_columns": list(REQUIRED_FUNDAMENTAL_COLUMNS),
            "exact_next_step": (
                "Build data/sec_fundamentals/annual.csv from free SEC XBRL "
                "companyfacts with filed<=decision-date and fiscal_year-3 base rows."
            ),
            "etf_path_used": False,
            "survivorship_biased": True,
            "promotable": False,
        }
        print(json.dumps(payload, indent=2))
        return 2

    panel = _load_fundamentals(fundamental_path)
    start = datetime.strptime(args.start, "%Y-%m-%d").date() if args.start else None
    end = datetime.strptime(args.end, "%Y-%m-%d").date() if args.end else None
    config = HelixConfig(stress_cost_multiplier=args.cost_multiplier)
    metrics, curve, trades = run_backtest(prices, panel, config, start=start, end=end)
    payload = {
        "status": "RAN",
        "strategy": "HELIX",
        "prices": len(prices),
        "fundamentals": len(panel.tickers()),
        "start": metrics.start.isoformat(),
        "end": metrics.end.isoformat(),
        "cagr": metrics.cagr,
        "max_drawdown": metrics.max_drawdown,
        "worst_day": metrics.worst_day,
        "worst_month": metrics.worst_month,
        "overnight_pnl": metrics.overnight_pnl,
        "intraday_pnl": metrics.intraday_pnl,
        "turnover": metrics.turnover,
        "trades": len(trades),
        "stress_cost_multiplier": args.cost_multiplier,
        "survivorship_biased": True,
        "promotable": False,
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
