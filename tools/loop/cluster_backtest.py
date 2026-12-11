"""CLUSTER backtest: insider open-market clusters x self-funded buybacks.

Independent of the council lanes. The edge under test is informational: several
insiders buying at once, while the company retires shares out of operating cash
flow, at a price the market has not repriced.

Inputs (all free, restored from cache in CI):
  data/sec_insiders/insider_purchases.csv.gz  SEC Form 3/4/5, code P only
  data/sec_fundamentals/annual.csv            as-filed annual panel
  /tmp/v19_sp1500 or data/yahoo_stocks        Yahoo daily price CSVs

Output: JSON metrics + optional monthly equity curve.

Known biases, printed in the payload: the price universe is the current
S&P 1500 snapshot, so results are survivorship-biased and diagnostic only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = ("data/sec_insiders/insider_purchases.csv.gz",)


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def load_prices(directory: Path) -> dict[str, pd.Series]:
    """ticker -> month-end adjusted close series."""
    out: dict[str, pd.Series] = {}
    for path in sorted(directory.glob("*.csv")):
        ticker = path.stem.upper()
        try:
            frame = pd.read_csv(path, header=0)
        except (OSError, pd.errors.ParserError):
            continue
        if frame.shape[1] < 6 or len(frame) < 30:
            continue
        cols = list(frame.columns)
        date_col = cols[0]
        # Yahoo exports disagree on column order: some write
        # date,open,high,low,close,volume,adjclose and some the header order.
        # Volume is orders of magnitude larger than price, so compare medians
        # and use the price-like column as the adjusted close.
        primary = pd.to_numeric(frame[cols[4]], errors="coerce")
        secondary = (
            pd.to_numeric(frame[cols[6]], errors="coerce")
            if len(cols) >= 7
            else primary
        )
        if secondary.median() > primary.median() * 10:
            closes = primary
        else:
            closes = secondary
        try:
            dates = pd.to_datetime(frame[date_col], errors="coerce")
        except (ValueError, TypeError):
            continue
        series = pd.Series(closes.values, index=dates).dropna()
        if series.empty:
            continue
        series = series[~series.index.isna()].sort_index()
        monthly = series.resample("ME").last().dropna()
        if len(monthly) >= 24:
            out[ticker] = monthly
    return out


def load_fundamentals(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    frame["ticker"] = frame["ticker"].astype(str).str.upper()
    frame["filed"] = pd.to_datetime(frame["filed"], errors="coerce")
    return frame.dropna(subset=["filed", "ticker"])


def load_insiders(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    frame["ticker"] = frame["ticker"].astype(str).str.upper()
    for column in ("filing_date", "trans_date"):
        frame[column] = pd.to_datetime(frame[column], errors="coerce")
    return frame.dropna(subset=["filing_date", "ticker"])


def month_ends(start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    return list(pd.date_range(start, end, freq="ME"))


def signals_for_month(
    month_end: pd.Timestamp,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    prices: dict[str, pd.Series],
    *,
    window_days: int = 45,
    min_buyers: int = 2,
    min_value: float = 250_000.0,
) -> pd.DataFrame:
    start = month_end - pd.Timedelta(days=window_days)
    recent = insiders[
        (insiders["filing_date"] > start) & (insiders["filing_date"] <= month_end)
    ]
    if recent.empty:
        return pd.DataFrame()

    clusters = (
        recent.groupby("ticker")
        .agg(distinct_buyers=("owner_cik", "nunique"), insider_value=("value", "sum"))
        .reset_index()
    )
    clusters = clusters[
        (clusters["distinct_buyers"] >= min_buyers)
        & (clusters["insider_value"] >= min_value)
    ]
    if clusters.empty:
        return pd.DataFrame()

    # Point-in-time fundamentals: newest filing on or before the rebalance date.
    eligible = fundamentals[fundamentals["filed"] <= month_end]
    if eligible.empty:
        return pd.DataFrame()
    latest = eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1)

    rows = []
    for _, cluster in clusters.iterrows():
        ticker = cluster["ticker"]
        price_series = prices.get(ticker)
        if price_series is None:
            continue
        price = price_series.get(month_end)
        if price is None or not math.isfinite(float(price)) or price <= 0:
            continue
        matches = latest[latest["ticker"] == ticker]
        if matches.empty:
            continue
        fund = matches.iloc[0]
        shares = fund.get("shares")
        buyback = fund.get("buyback")
        cfo = fund.get("cfo")
        net_debt = fund.get("net_debt")
        ebitda = fund.get("ebitda")
        if not all(
            value is not None and math.isfinite(float(value))
            for value in (shares, buyback, cfo, net_debt, ebitda)
        ):
            continue
        if shares <= 0 or buyback <= 0 or cfo <= 0:
            continue
        if buyback > cfo:  # debt-funded or cash-starved buyback
            continue
        if ebitda <= 0 or net_debt / ebitda >= 3.0:
            continue
        market_cap = float(shares) * float(price)
        if market_cap <= 0:
            continue
        rows.append(
            {
                "ticker": ticker,
                "insider_value": float(cluster["insider_value"]),
                "distinct_buyers": int(cluster["distinct_buyers"]),
                "conviction": float(cluster["insider_value"]) / market_cap,
                "buyback_yield": float(buyback) / market_cap,
            }
        )
    return pd.DataFrame(rows)


def run(
    prices: dict[str, pd.Series],
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    top_n: int,
    hold_months: int,
    cost_per_turnover: float,
) -> tuple[pd.Series, dict]:
    months = month_ends(start, end)
    equity = [1.0]
    positions: dict[str, int] = {}  # ticker -> months held
    turnovers = []
    names_held = []

    for index in range(1, len(months)):
        previous, current = months[index - 1], months[index]
        candidates = signals_for_month(current, insiders, fundamentals, prices)
        ranked = (
            candidates.sort_values("conviction", ascending=False).head(top_n)
            if not candidates.empty
            else pd.DataFrame()
        )
        target = set(ranked["ticker"]) if not ranked.empty else set()

        # Age existing positions; drop expired ones not re-selected.
        next_positions: dict[str, int] = {}
        for ticker, held in positions.items():
            if ticker in target:
                next_positions[ticker] = 0
            elif held + 1 < hold_months:
                next_positions[ticker] = held + 1
        for ticker in target:
            next_positions.setdefault(ticker, 0)

        held = sorted(next_positions)
        if not held:
            equity.append(equity[-1])
            positions = next_positions
            turnovers.append(0.0)
            names_held.append(0)
            continue

        weight = 1.0 / len(held)
        monthly_return = 0.0
        for ticker in held:
            series = prices.get(ticker)
            if series is None:
                continue
            try:
                a = float(series.asof(previous))
                b = float(series.asof(current))
            except (KeyError, TypeError):
                continue
            if a > 0 and b > 0:
                monthly_return += weight * (b / a - 1.0)

        # Turnover: names swapped in/out of an equal-weight book.
        old = set(positions)
        new = set(held)
        turnover = len(new ^ old) / max(len(new | old), 1)
        gross = equity[-1] * (1.0 + monthly_return)
        equity.append(gross * (1.0 - cost_per_turnover * turnover))

        positions = next_positions
        turnovers.append(turnover)
        names_held.append(len(held))

    curve = pd.Series(equity, index=months)
    years = (months[-1] - months[0]).days / 365.25
    cagr = (curve.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 else 0.0
    running_max = curve.cummax()
    drawdown = (curve / running_max - 1.0).min()
    monthly_returns = curve.pct_change().dropna()
    metrics = {
        "cagr": float(cagr),
        "max_drawdown": float(drawdown),
        "worst_month": float(monthly_returns.min()) if not monthly_returns.empty else 0.0,
        "best_month": float(monthly_returns.max()) if not monthly_returns.empty else 0.0,
        "years": float(years),
        "turnover_annual": float(sum(turnovers) / years) if years > 0 else 0.0,
        "avg_names": float(sum(names_held) / max(len(names_held), 1)),
        "rebalances": len(turnovers),
    }
    return curve, metrics


def score_after_tax(metrics: dict) -> dict:
    script = Path("tools/v19_score.py")
    if not script.exists():
        return {}
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--cagr",
            str(metrics["cagr"]),
            "--max-dd",
            str(abs(metrics["max_drawdown"])),
            "--turnover",
            str(max(metrics["turnover_annual"], 0.01)),
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        return {"error": result.stderr.strip()[:200]}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"error": "unparseable score output"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--start", default="2011-06-30")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--top-n", type=int, default=10)
    parser.add_argument("--hold-months", type=int, default=6)
    parser.add_argument("--cost", type=float, default=0.003)
    parser.add_argument("--curve-out", default=None)
    parser.add_argument("--json", action="store_true")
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
    if not prices or fundamentals.empty or insiders.empty:
        print(
            json.dumps(
                {
                    "status": "DATA_BLOCKER",
                    "prices": len(prices),
                    "fundamentals": len(fundamentals),
                    "insiders": len(insiders),
                },
                indent=2,
            )
        )
        return 2

    start = pd.Timestamp(args.start)
    end = pd.Timestamp(args.end)
    curve, metrics = run(
        prices,
        insiders,
        fundamentals,
        start,
        end,
        args.top_n,
        args.hold_months,
        args.cost,
    )
    after_tax = score_after_tax(metrics)
    payload = {
        "status": "RAN",
        "strategy": "CLUSTER",
        "params": {
            "top_n": args.top_n,
            "hold_months": args.hold_months,
            "cost_per_turnover": args.cost,
            "start": args.start,
            "end": args.end,
        },
        "universe": {
            "price_tickers": len(prices),
            "fundamental_tickers": int(fundamentals["ticker"].nunique()),
            "insider_tickers": int(insiders["ticker"].nunique()),
            "survivorship_biased": True,
        },
        "metrics": metrics,
        "after_tax": after_tax,
    }
    if args.curve_out:
        Path(args.curve_out).write_text(
            curve.rename("equity").to_csv(), encoding="utf-8"
        )
        payload["curve_out"] = args.curve_out
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
