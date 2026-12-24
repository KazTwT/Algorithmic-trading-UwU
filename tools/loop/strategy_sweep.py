"""Deterministic multi-mechanism sweep on cached free data.

No internet, no language model: every run re-measures a fixed roster of
mechanisms on the same cached panel and appends the result to a leaderboard.
This is the "keep working" loop: cheap, reproducible, and impossible to stall on
a schedule or a model.

Mechanisms (all long-only, monthly marks, equal weight, 30bp turnover cost):
  MOM12       12-month total return, top N (control, not a candidate)
  BUYBACK     as-filed buyback yield, self-funded only (buyback <= CFO)
  QUALITY     NOPAT / invested capital
  INSIDER     insider open-market cluster count
  IB          insider cluster AND self-funded buyback
  IQR         insider cluster AND quality
  IBQ         insider cluster AND buyback AND quality

Output:
  results/sweep.json       one row per mechanism with after-tax score
  results/leaderboard.csv  append-only history across runs
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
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
from result_io import append_leaderboard  # noqa: E402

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


def month_fundamentals(fundamentals: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    eligible = fundamentals[fundamentals["filed"] <= as_of]
    if eligible.empty:
        return eligible
    latest = eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1)
    return latest.set_index("ticker")


def insider_clusters(
    insiders: pd.DataFrame, as_of: pd.Timestamp, window_days: int
) -> pd.DataFrame:
    start = as_of - pd.Timedelta(days=window_days)
    recent = insiders[
        (insiders["filing_date"] > start) & (insiders["filing_date"] <= as_of)
    ]
    if recent.empty:
        return pd.DataFrame()
    return (
        recent.groupby("ticker")
        .agg(distinct_buyers=("owner_cik", "nunique"), insider_value=("value", "sum"))
        .reset_index()
    )


def score_panel(
    month_end: pd.Timestamp,
    mechanisms: list[str],
    prices: dict,
    fundamentals: pd.DataFrame,
    insiders: pd.DataFrame,
    *,
    top_n: int = 10,
) -> dict[str, list[str]]:
    """Return mechanism -> ranked tickers, for one rebalance date."""
    universe = []
    for ticker, series in prices.items():
        if month_end not in series.index:
            continue
        price = float(series.loc[month_end])
        if price < 1.0:
            continue
        universe.append(ticker)
    if not universe:
        return {}
    fund = month_fundamentals(fundamentals, month_end)

    rows = []
    for ticker in universe:
        if ticker not in fund.index:
            continue
        row = fund.loc[ticker]
        price = float(prices[ticker].loc[month_end])
        shares = row.get("shares")
        if shares is None or not math.isfinite(float(shares)) or shares <= 0:
            continue
        market_cap = float(shares) * price
        if market_cap <= 0:
            continue
        rows.append(
            {
                "ticker": ticker,
                "price": price,
                "market_cap": market_cap,
                "buyback_yield": float(row.get("buyback") or 0) / market_cap,
                "buyback": float(row.get("buyback") or 0),
                "cfo": float(row.get("cfo") or 0),
                "nopat": float(row.get("nopat") or 0),
                "ic": float(row.get("invested_capital") or 0),
                "net_debt": float(row.get("net_debt") or 0),
                "ebitda": float(row.get("ebitda") or 0),
            }
        )
    panel = pd.DataFrame(rows)
    if panel.empty:
        return {}
    panel["roic"] = panel["nopat"] / panel["ic"].where(panel["ic"] > 0)
    panel["self_funded"] = (panel["buyback"] > 0) & (panel["buyback"] <= panel["cfo"])
    panel["solvent"] = panel["net_debt"] / panel["ebitda"].where(panel["ebitda"] > 0) < 4.0
    panel = panel[panel["solvent"].fillna(False)]
    if panel.empty:
        return {}

    clusters = insider_clusters(insiders, month_end, 60)
    cluster_map = (
        clusters.set_index("ticker")["distinct_buyers"].to_dict()
        if not clusters.empty
        else {}
    )
    panel["buyers"] = panel["ticker"].map(cluster_map).fillna(0)

    # Momentum control
    momentum = {}
    for ticker in panel["ticker"]:
        series = prices[ticker]
        if len(series) < 13:
            continue
        past = series.loc[:month_end]
        if len(past) < 13:
            continue
        momentum[ticker] = float(past.iloc[-1] / past.iloc[-13] - 1.0)
    panel["momentum"] = panel["ticker"].map(momentum)

    out: dict[str, list[str]] = {}
    if "MOM12" in mechanisms:
        out["MOM12"] = (
            panel.dropna(subset=["momentum"]).nlargest(top_n, "momentum")["ticker"].tolist()
        )
    if "QUALITY" in mechanisms:
        out["QUALITY"] = (
            panel.dropna(subset=["roic"]).nlargest(top_n, "roic")["ticker"].tolist()
        )
    if "BUYBACK" in mechanisms:
        base = panel[panel["self_funded"]]
        out["BUYBACK"] = base.nlargest(top_n, "buyback_yield")["ticker"].tolist()
    if "INSIDER" in mechanisms:
        base = panel[panel["buyers"] >= 2]
        out["INSIDER"] = (
            base.assign(score=base["buyers"] * base["market_cap"].rdiv(1.0))
            .nlargest(top_n, "score")["ticker"]
            .tolist()
        )
    if "IB" in mechanisms:
        base = panel[(panel["buyers"] >= 2) & panel["self_funded"]]
        out["IB"] = base.nlargest(top_n, "buyback_yield")["ticker"].tolist()
    if "IQR" in mechanisms:
        base = panel[(panel["buyers"] >= 2)].dropna(subset=["roic"])
        out["IQR"] = base.nlargest(top_n, "roic")["ticker"].tolist()
    if "IBQ" in mechanisms:
        base = panel[(panel["buyers"] >= 2) & panel["self_funded"]].dropna(
            subset=["roic"]
        )
        out["IBQ"] = (
            base.assign(score=base["roic"].clip(lower=0) + base["buyback_yield"])
            .nlargest(top_n, "score")["ticker"]
            .tolist()
        )
    return {name: names for name, names in out.items() if names}


def backtest(
    mechanism: str,
    prices: dict,
    fundamentals: pd.DataFrame,
    insiders: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    top_n: int,
    hold_months: int,
    cost: float,
) -> dict:
    months = month_ends(start, end)
    equity = [1.0]
    positions: dict[str, int] = {}
    turnovers = []
    names_held = []
    for index in range(1, len(months)):
        previous, current = months[index - 1], months[index]
        picks = score_panel(
            current, [mechanism], prices, fundamentals, insiders, top_n=top_n
        ).get(mechanism, [])
        target = set(picks)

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

        turnover = len(set(next_positions) ^ set(positions)) / max(
            len(set(next_positions) | set(positions)), 1
        )
        equity.append(equity[-1] * (1.0 + monthly_return) * (1.0 - cost * turnover))
        positions = next_positions
        turnovers.append(turnover)
        names_held.append(len(held))

    curve = pd.Series(equity, index=months)
    years = (months[-1] - months[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1.0 / years) - 1.0 if years > 0 else 0.0
    drawdown = float((curve / curve.cummax() - 1.0).min())
    monthly = curve.pct_change().dropna()
    return {
        "mechanism": mechanism,
        "cagr": float(cagr),
        "max_drawdown": drawdown,
        "worst_month": float(monthly.min()) if not monthly.empty else 0.0,
        "turnover_annual": float(sum(turnovers) / years) if years > 0 else 0.0,
        "avg_names": float(sum(names_held) / max(len(names_held), 1)),
        "years": float(years),
    }


def after_tax(metrics: dict) -> dict:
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
    # v19_score exits 1 when the gate fails, but the JSON is still valid and is
    # exactly what we need to report. Only a genuinely broken run is an error.
    if result.returncode not in (0, 1):
        return {"error": (result.stderr or result.stdout).strip()[:200]}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"error": "unparseable"}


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
    parser.add_argument("--out", default="results/sweep.json")
    parser.add_argument(
        "--mechanisms",
        default="MOM12,BUYBACK,QUALITY,INSIDER,IB,IQR,IBQ",
    )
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
    mechanisms = [m.strip().upper() for m in args.mechanisms.split(",") if m.strip()]

    rows = []
    for mechanism in mechanisms:
        metrics = backtest(
            mechanism,
            prices,
            fundamentals,
            insiders,
            pd.Timestamp(args.start),
            pd.Timestamp(args.end),
            top_n=args.top_n,
            hold_months=args.hold_months,
            cost=args.cost,
        )
        metrics["after_tax"] = after_tax(metrics)
        rows.append(metrics)
        print(
            f"{mechanism}: cagr {metrics['cagr']:.4f} dd {metrics['max_drawdown']:.4f} "
            f"names {metrics['avg_names']:.2f}",
            flush=True,
        )

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "start": args.start,
            "end": args.end,
            "top_n": args.top_n,
            "hold_months": args.hold_months,
            "cost": args.cost,
        },
        "universe": {
            "price_tickers": len(prices),
            "fundamental_tickers": int(fundamentals["ticker"].nunique()),
            "survivorship_biased": True,
        },
        "results": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    leaderboard = out.parent / "leaderboard.csv"
    line = pd.DataFrame(rows)
    line.insert(0, "generated_utc", payload["generated_utc"])
    added = append_leaderboard(leaderboard, line)
    print(f"[sweep] {added} new leaderboard row(s)", flush=True)

    best = max(rows, key=lambda row: row["cagr"]) if rows else None
    if best:
        print(
            f"[sweep] best this run: {best['mechanism']} {best['cagr']:.2%} "
            f"at {best['max_drawdown']:.2%}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
