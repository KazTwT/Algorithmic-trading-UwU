"""INSIDER lab: iterate the one mechanism that has shown a real edge.

Every variant is measured twice:
  DEV      2011-06-30 .. 2021-12-31   (selection window)
  HOLDOUT  2022-01-01 .. 2024-12-31   (validation window)

A variant is KEPT only if it improves DEV CAGR by >= 1pp AND its HOLDOUT CAGR is
not worse than the baseline by more than 1pp, with drawdown no worse by 5pp.
That is the rule that stops a parameter search from becoming curve fitting.

The baseline is INSIDER-0: >=2 buyers in 60 days, top 10, 3-month hold,
no extra filters.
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
INSIDER_CANDIDATES = (
    "data/sec_insiders/insider_purchases_clean.csv.gz",
    "data/sec_insiders/insider_purchases.csv.gz",
)

BASELINE = {
    "name": "INSIDER-0",
    "buyers": 2,
    "window_days": 60,
    "top_n": 10,
    "hold_months": 3,
    "min_mcap": 0.0,
    "max_mcap": None,
    "roic_min": None,
    "stop_loss": None,
    "cash": 0.0,
    "max_per_sector": None,
    "max_positions": None,
}

VARIANTS = [
    BASELINE,
    {**BASELINE, "name": "INSIDER-1", "buyers": 3},
    {**BASELINE, "name": "INSIDER-2", "window_days": 30},
    {**BASELINE, "name": "INSIDER-3", "window_days": 90},
    {**BASELINE, "name": "INSIDER-4", "top_n": 5},
    {**BASELINE, "name": "INSIDER-5", "top_n": 15},
    {**BASELINE, "name": "INSIDER-6", "hold_months": 1},
    {**BASELINE, "name": "INSIDER-7", "hold_months": 6},
    {**BASELINE, "name": "INSIDER-8", "min_mcap": 1e9},
    {**BASELINE, "name": "INSIDER-9", "roic_min": 0.10},
    {**BASELINE, "name": "INSIDER-10", "stop_loss": 0.25, "cash": 0.10},
    {**BASELINE, "name": "INSIDER-11", "top_n": 5, "hold_months": 6},
    {**BASELINE, "name": "INSIDER-12", "top_n": 5, "stop_loss": 0.25, "cash": 0.10},
    {**BASELINE, "name": "INSIDER-13", "top_n": 3},
    {**BASELINE, "name": "INSIDER-14", "top_n": 5, "max_per_sector": 2},
    {**BASELINE, "name": "INSIDER-15", "top_n": 5, "roic_min": 0.05},
    {**BASELINE, "name": "INSIDER-16", "window_days": 90, "top_n": 5},
    {**BASELINE, "name": "INSIDER-17", "hold_months": 6, "stop_loss": 0.25},
    {**BASELINE, "name": "INSIDER-18", "top_n": 5, "hold_months": 12},
    {**BASELINE, "name": "INSIDER-19", "top_n": 8, "max_per_sector": 2, "hold_months": 6},
    {**BASELINE, "name": "INSIDER-DIV30", "top_n": 30, "max_positions": 30, "hold_months": 12},
    {**BASELINE, "name": "INSIDER-DIV40", "top_n": 40, "max_positions": 40, "hold_months": 12},
    {**BASELINE, "name": "INSIDER-DIV50", "top_n": 50, "max_positions": 50, "hold_months": 12},
]


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def latest_fundamentals(fundamentals: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    eligible = fundamentals[fundamentals["filed"] <= as_of]
    if eligible.empty:
        return eligible
    return eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1).set_index("ticker")


def candidates_for(
    as_of: pd.Timestamp,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    prices: dict,
    variant: dict,
    *,
    with_scores: bool = False,
):
    start = as_of - pd.Timedelta(days=int(variant["window_days"]))
    recent = insiders[
        (insiders["filing_date"] > start) & (insiders["filing_date"] <= as_of)
    ]
    if recent.empty:
        return []
    clusters = (
        recent.groupby("ticker")
        .agg(distinct_buyers=("owner_cik", "nunique"), insider_value=("value", "sum"))
        .reset_index()
    )
    clusters = clusters[clusters["distinct_buyers"] >= int(variant["buyers"])]
    if clusters.empty:
        return []

    fund = latest_fundamentals(fundamentals, as_of)
    if fund.empty:
        return []

    rows = []
    for _, cluster in clusters.iterrows():
        ticker = cluster["ticker"]
        series = prices.get(ticker)
        if series is None or as_of not in series.index:
            continue
        price = float(series.loc[as_of])
        if price < 2.0 or ticker not in fund.index:
            continue
        row = fund.loc[ticker]
        shares = row.get("shares")
        cfo = row.get("cfo")
        net_debt = row.get("net_debt")
        ebitda = row.get("ebitda")
        nopat = row.get("nopat")
        ic = row.get("invested_capital")
        if not all(
            value is not None and math.isfinite(float(value))
            for value in (shares, cfo, net_debt, ebitda)
        ):
            continue
        if shares <= 0 or cfo <= 0 or ebitda <= 0:
            continue
        if net_debt / ebitda >= 4.0:
            continue
        market_cap = float(shares) * price
        if market_cap < variant["min_mcap"]:
            continue
        if variant.get("max_mcap") and market_cap > variant["max_mcap"]:
            continue
        roic = float(nopat) / float(ic) if ic and ic > 0 and nopat is not None else None
        if variant["roic_min"] is not None:
            if roic is None or not math.isfinite(roic) or roic < variant["roic_min"]:
                continue
        rows.append(
            {
                "ticker": ticker,
                "score": float(cluster["insider_value"]) / market_cap,
                "price": price,
                "sector": row.get("sector") or "UNKNOWN",
            }
        )
    if not rows:
        return []
    frame = pd.DataFrame(rows).sort_values(["score", "ticker"], ascending=[False, True])
    limit = int(variant["top_n"])
    cap = variant.get("max_per_sector")
    if not cap:
        picked = frame.head(limit)
        if with_scores:
            return list(zip(picked["ticker"], picked["score"]))
        return picked["ticker"].tolist()
    chosen, counts = [], {}
    for _, row in frame.iterrows():
        sector = row["sector"]
        if counts.get(sector, 0) >= int(cap):
            continue
        chosen.append(row["ticker"])
        counts[sector] = counts.get(sector, 0) + 1
        if len(chosen) >= limit:
            break
    if with_scores:
        scores = dict(zip(frame["ticker"], frame["score"]))
        return [(t, scores.get(t, 0.0)) for t in chosen]
    return chosen


def run_variant(
    variant: dict,
    prices: dict,
    fundamentals: pd.DataFrame,
    insiders: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost: float,
    *,
    return_curve: bool = False,
):
    months = month_ends(start, end)
    if len(months) < 2:
        metrics = {
            "cagr": 0.0,
            "max_drawdown": 0.0,
            "worst_month": 0.0,
            "turnover_annual": 0.0,
            "avg_names": 0.0,
            "years": 0.0,
        }
        return (metrics, pd.Series([1.0], index=months[:1])) if return_curve else metrics

    equity = [1.0]
    invest = 1.0 - float(variant["cash"])

    def _rebalance(as_of: pd.Timestamp, current_positions: dict[str, dict]):
        slot_cap = variant.get("max_positions")
        if slot_cap:
            scored = candidates_for(
                as_of, insiders, fundamentals, prices, variant, with_scores=True
            )
            target = {ticker for ticker, _ in scored}
            score_map = {ticker: score for ticker, score in scored}
        else:
            picks = candidates_for(as_of, insiders, fundamentals, prices, variant)
            target = set(picks)
            score_map = {}

        next_positions: dict[str, dict] = {}
        for ticker, state in current_positions.items():
            series = prices.get(ticker)
            price_now = (
                float(series.loc[as_of]) if series is not None and as_of in series.index else None
            )
            if (
                variant["stop_loss"] is not None
                and price_now is not None
                and price_now <= state["entry"] * (1.0 - float(variant["stop_loss"]))
            ):
                continue
            if ticker in target:
                next_positions[ticker] = {
                    "entry": price_now or state["entry"],
                    "held": 0,
                    "score": score_map.get(ticker, state.get("score", 0.0)),
                }
            elif state["held"] + 1 < int(variant["hold_months"]):
                next_positions[ticker] = {
                    "entry": state["entry"],
                    "held": state["held"] + 1,
                    "score": state.get("score", 0.0),
                }
        for ticker in target:
            series = prices.get(ticker)
            entry = (
                float(series.loc[as_of]) if series is not None and as_of in series.index else None
            )
            if entry and ticker not in next_positions:
                next_positions[ticker] = {
                    "entry": entry,
                    "held": 0,
                    "score": score_map.get(ticker, 0.0),
                }
        if slot_cap and len(next_positions) > int(slot_cap):
            ranked_slots = sorted(
                next_positions.items(),
                key=lambda item: (item[1].get("score", 0.0), item[0]),
                reverse=True,
            )[: int(slot_cap)]
            next_positions = dict(ranked_slots)

        old_keys, new_keys = set(current_positions), set(next_positions)
        to = len(new_keys ^ old_keys) / max(len(new_keys | old_keys), 1) if (new_keys or old_keys) else 0.0
        return next_positions, to

    # Causal formation at months[0]: positions earn forward [previous, current] returns.
    positions, entry_turnover = _rebalance(months[0], {})
    pending_cost = cost * entry_turnover
    turnovers = [entry_turnover]
    names: list[int] = []

    for index in range(1, len(months)):
        previous, current = months[index - 1], months[index]
        held = sorted(positions)
        if not held:
            equity.append(equity[-1] * (1.0 - pending_cost))
            names.append(0)
        else:
            weight = invest / len(held)
            monthly = 0.0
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
                    monthly += weight * (b / a - 1.0)
            equity.append(equity[-1] * (1.0 + monthly) * (1.0 - pending_cost))
            names.append(len(held))

        if index < len(months) - 1:
            positions, next_turnover = _rebalance(current, positions)
            pending_cost = cost * next_turnover
            turnovers.append(next_turnover)

    curve = pd.Series(equity, index=months)
    years = (months[-1] - months[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1.0 / years) - 1.0 if years > 0 else 0.0
    dd = float((curve / curve.cummax() - 1.0).min())
    monthly_returns = curve.pct_change().dropna()
    metrics = {
        "cagr": float(cagr),
        "max_drawdown": dd,
        "worst_month": float(monthly_returns.min()) if not monthly_returns.empty else 0.0,
        "turnover_annual": float(sum(turnovers) / years) if years > 0 else 0.0,
        "avg_names": float(sum(names) / max(len(names), 1)),
        "years": float(years),
    }
    if return_curve:
        return metrics, curve
    return metrics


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
    parser.add_argument("--out", default="results/insider_lab.json")
    parser.add_argument("--cost", type=float, default=0.003)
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

    dev_start, dev_end = pd.Timestamp("2011-06-30"), pd.Timestamp("2021-12-31")
    hold_start, hold_end = pd.Timestamp("2022-01-01"), pd.Timestamp("2024-12-31")

    rows = []
    for variant in VARIANTS:
        dev = run_variant(variant, prices, fundamentals, insiders, dev_start, dev_end, args.cost)
        hold = run_variant(variant, prices, fundamentals, insiders, hold_start, hold_end, args.cost)
        row = {
            "variant": variant["name"],
            "params": {k: v for k, v in variant.items() if k != "name"},
            "dev": dev,
            "holdout": hold,
        }
        row["after_tax_dev"] = after_tax(dev)
        row["after_tax_holdout"] = after_tax(hold)
        rows.append(row)
        print(
            f"{variant['name']:10s} dev {dev['cagr']*100:6.2f}% / {dev['max_drawdown']*100:6.2f}%  "
            f"hold {hold['cagr']*100:6.2f}% / {hold['max_drawdown']*100:6.2f}%  "
            f"names {dev['avg_names']:.1f}",
            flush=True,
        )

    base = next(row for row in rows if row["variant"] == BASELINE["name"])
    kept = []
    for row in rows:
        if row["variant"] == BASELINE["name"]:
            continue
        improves_dev = row["dev"]["cagr"] >= base["dev"]["cagr"] + 0.01
        holds_up = row["holdout"]["cagr"] >= base["holdout"]["cagr"] - 0.01
        dd_ok = row["dev"]["max_drawdown"] >= base["dev"]["max_drawdown"] - 0.05
        row["kept"] = bool(improves_dev and holds_up and dd_ok)
        if row["kept"]:
            kept.append(row)

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "insiders_source": str(insider_path),
        "insiders_rows": int(len(insiders)),
        "baseline": base["variant"],
        "windows": {
            "dev": [str(dev_start.date()), str(dev_end.date())],
            "holdout": [str(hold_start.date()), str(hold_end.date())],
        },
        "rule": "dev CAGR >= baseline + 1pp, holdout CAGR >= baseline - 1pp, dev DD no worse than baseline - 5pp",
        "universe": {
            "price_tickers": len(prices),
            "survivorship_biased": True,
        },
        "variants": rows,
        "kept": [row["variant"] for row in kept],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    leaderboard = out.parent / "insider_leaderboard.csv"
    flat = pd.DataFrame(
        [
            {
                "generated_utc": payload["generated_utc"],
                "variant": row["variant"],
                "dev_cagr": row["dev"]["cagr"],
                "dev_dd": row["dev"]["max_drawdown"],
                "holdout_cagr": row["holdout"]["cagr"],
                "holdout_dd": row["holdout"]["max_drawdown"],
                "kept": row.get("kept", row["variant"] == BASELINE["name"]),
            }
            for row in rows
        ]
    )
    added = append_leaderboard(leaderboard, flat)
    print(
        f"[insider-lab] kept {len(kept)} variant(s): {[r['variant'] for r in kept]}"
        f" ({added} new leaderboard row(s))",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
