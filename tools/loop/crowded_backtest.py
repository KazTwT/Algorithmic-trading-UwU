"""CROWDED: insider conviction into a trapped short crowd.

Long-only squeeze candidate, independent of the council lanes.

Signal at each month end (only data public at that date):
  * short interest >= 15% of shares outstanding and days-to-cover >= 5
  * >= 2 distinct insiders filed open-market purchases in the last 60 days
  * price <= 70% of its 12-month high (washed out, not extended)
  * market cap $300M-$3B, price >= $2, 3-month dollar volume >= $3M/day
  * CFO > 0, net debt / EBITDA < 4, share count growth <= 15% YoY

Risk controls:
  * 10 names equal weight, 10% cash buffer (90% invested)
  * hard stop: exit a name if it closes 35% below entry
  * optional market regime: 50% cash when SPY is below its 200-day SMA
  * 50bp per unit turnover, with a 2x stress option

Output: JSON metrics + optional equity curve.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import pandas as pd

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = ("data/sec_insiders/insider_purchases.csv.gz",)
SHORT_CANDIDATES = ("data/sec_short_interest/short_interest.csv.gz",)


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def load_prices(directory: Path):
    """ticker -> DataFrame(month_end close, dollar volume, 12m high)."""
    out = {}
    for path in sorted(directory.glob("*.csv")):
        ticker = path.stem.upper()
        try:
            frame = pd.read_csv(path)
        except (OSError, pd.errors.ParserError):
            continue
        if frame.shape[1] < 6 or len(frame) < 60:
            continue
        cols = list(frame.columns)
        close_a = pd.to_numeric(frame[cols[4]], errors="coerce")
        close_b = (
            pd.to_numeric(frame[cols[6]], errors="coerce")
            if len(cols) >= 7
            else close_a
        )
        close = close_a if close_b.median() > close_a.median() * 10 else close_b
        volume = pd.to_numeric(frame[cols[5]], errors="coerce")
        dates = pd.to_datetime(frame[cols[0]], errors="coerce")
        series = pd.DataFrame(
            {"close": close.values, "volume": volume.values}, index=dates
        ).dropna(subset=["close"])
        series = series[~series.index.isna()].sort_index()
        if len(series) < 120:
            continue
        series["dollar"] = series["close"] * series["volume"].fillna(0)
        monthly = series.resample("ME").agg({"close": "last", "dollar": "mean"})
        monthly = monthly.dropna(subset=["close"])
        if len(monthly) < 24:
            continue
        monthly["high12"] = monthly["close"].rolling(12, min_periods=6).max()
        monthly["dollar3"] = monthly["dollar"].rolling(3, min_periods=1).mean()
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
    frame["filing_date"] = pd.to_datetime(frame["filing_date"], errors="coerce")
    return frame.dropna(subset=["filing_date", "ticker"])


def load_short(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    frame["symbol"] = frame["symbol"].astype(str).str.upper()
    frame["settlement_date"] = pd.to_datetime(frame["settlement_date"], errors="coerce")
    return frame.dropna(subset=["settlement_date", "symbol"])


def month_ends(start: pd.Timestamp, end: pd.Timestamp):
    return list(pd.date_range(start, end, freq="ME"))


def latest_short(short: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    # Short interest is published about two weeks after the settlement date;
    # using only settlements at least 20 days old keeps the signal public.
    cutoff = as_of - pd.Timedelta(days=20)
    eligible = short[short["settlement_date"] <= cutoff]
    if eligible.empty:
        return pd.DataFrame()
    last = eligible.sort_values("settlement_date").groupby("symbol").tail(1)
    return last.set_index("symbol")


def signals(
    month_end: pd.Timestamp,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    prices: dict,
    short: pd.DataFrame,
    *,
    window_days: int = 60,
    min_buyers: int = 2,
    min_si_ratio: float = 0.15,
    min_dtc: float = 5.0,
    min_mcap: float = 300e6,
    max_mcap: float = 3e9,
    min_dollar: float = 3e6,
    max_price_ratio: float = 0.70,
) -> pd.DataFrame:
    start = month_end - pd.Timedelta(days=window_days)
    recent = insiders[
        (insiders["filing_date"] > start) & (insiders["filing_date"] <= month_end)
    ]
    if recent.empty:
        return pd.DataFrame()
    clusters = (
        recent.groupby("ticker")
        .agg(
            distinct_buyers=("owner_cik", "nunique"),
            insider_value=("value", "sum"),
        )
        .reset_index()
    )
    clusters = clusters[clusters["distinct_buyers"] >= min_buyers]
    if clusters.empty:
        return pd.DataFrame()

    eligible = fundamentals[fundamentals["filed"] <= month_end]
    if eligible.empty:
        return pd.DataFrame()
    latest = eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1)
    latest = latest.set_index("ticker")

    # Shares one year earlier, for the dilution filter.
    history = eligible.sort_values(["ticker", "filed"])
    history["year"] = history["filed"].dt.year

    short_now = latest_short(short, month_end)
    if short_now.empty:
        return pd.DataFrame()

    rows = []
    for _, cluster in clusters.iterrows():
        ticker = cluster["ticker"]
        price_frame = prices.get(ticker)
        if price_frame is None or month_end not in price_frame.index:
            continue
        bar = price_frame.loc[month_end]
        price = float(bar["close"])
        high = float(bar["high12"]) if not math.isnan(bar["high12"]) else price
        dollar = float(bar["dollar3"]) if not math.isnan(bar["dollar3"]) else 0.0
        if price < 2.0 or dollar < min_dollar or price > max_price_ratio * high:
            continue
        if ticker not in latest.index or ticker not in short_now.index:
            continue
        fund = latest.loc[ticker]
        si = short_now.loc[ticker]
        shares = fund.get("shares")
        cfo = fund.get("cfo")
        net_debt = fund.get("net_debt")
        ebitda = fund.get("ebitda")
        if not all(
            value is not None and math.isfinite(float(value))
            for value in (shares, cfo, net_debt, ebitda)
        ):
            continue
        if shares <= 0 or cfo <= 0 or ebitda <= 0:
            continue
        if net_debt / ebitda >= 4.0:
            continue
        short_qty = float(si.get("short_qty") or 0)
        dtc = float(si.get("days_to_cover") or 0)
        si_ratio = short_qty / float(shares)
        if si_ratio < min_si_ratio or dtc < min_dtc:
            continue
        market_cap = float(shares) * price
        if not (min_mcap <= market_cap <= max_mcap):
            continue
        # Dilution filter: share count growth versus the prior fiscal year.
        prior = history[(history["ticker"] == ticker) & (history["year"] == fund.get("fiscal_year", 0) - 1)]
        if not prior.empty:
            prior_shares = float(prior.iloc[-1]["shares"])
            if prior_shares > 0 and shares / prior_shares - 1.0 > 0.15:
                continue
        rows.append(
            {
                "ticker": ticker,
                "si_ratio": si_ratio,
                "dtc": dtc,
                "insider_value": float(cluster["insider_value"]),
                "conviction": float(cluster["insider_value"]) / market_cap,
                "score": si_ratio
                * math.log1p(dtc)
                * (float(cluster["insider_value"]) / market_cap),
                "price": price,
            }
        )
    return pd.DataFrame(rows)


def backtest(
    prices: dict,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    short: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    top_n: int,
    hold_months: int,
    cash_buffer: float,
    cost: float,
    stop_loss: float,
    regime: bool,
    signal_kwargs: dict | None = None,
):
    months = month_ends(start, end)
    equity = [1.0]
    positions: dict[str, dict] = {}
    turnovers, names_held = [], []
    spy = prices.get("SPY")

    for index in range(1, len(months)):
        previous, current = months[index - 1], months[index]
        candidates = signals(
            current, insiders, fundamentals, prices, short, **(signal_kwargs or {})
        )
        ranked = (
            candidates.sort_values("score", ascending=False).head(top_n)
            if not candidates.empty
            else pd.DataFrame()
        )
        target = {row["ticker"]: float(row["price"]) for _, row in ranked.iterrows()}

        invested = 1.0 - cash_buffer
        if regime and spy is not None and current in spy.index:
            closes = spy.loc[:current, "close"]
            if len(closes) >= 10:
                sma = closes.iloc[-10:].mean()  # ~10-month proxy for the 200-day
                if float(closes.iloc[-1]) < sma:
                    invested = (1.0 - cash_buffer) * 0.5

        next_positions: dict[str, dict] = {}
        for ticker, state in positions.items():
            bar = prices.get(ticker)
            price_now = float(bar.loc[current, "close"]) if bar is not None and current in bar.index else None
            if price_now is not None and price_now <= state["entry"] * (1.0 - stop_loss):
                continue  # stop hit, exit
            if ticker in target:
                next_positions[ticker] = {"entry": price_now or state["entry"], "held": 0}
            elif state["held"] + 1 < hold_months:
                next_positions[ticker] = {"entry": state["entry"], "held": state["held"] + 1}
        for ticker, entry in target.items():
            if ticker not in next_positions:
                next_positions[ticker] = {"entry": entry, "held": 0}

        held = sorted(next_positions)
        if not held:
            equity.append(equity[-1])
            positions = next_positions
            turnovers.append(0.0)
            names_held.append(0)
            continue

        weight = invested / len(held)
        monthly_return = 0.0
        for ticker in held:
            series = prices.get(ticker)
            if series is None:
                continue
            try:
                a = float(series.asof(previous)["close"])
                b = float(series.asof(current)["close"])
            except (KeyError, TypeError):
                continue
            if a > 0 and b > 0:
                monthly_return += weight * (b / a - 1.0)

        turnover = len(set(next_positions) ^ set(positions)) / max(
            len(set(next_positions) | set(positions)), 1
        )
        gross = equity[-1] * (1.0 + monthly_return)
        equity.append(gross * (1.0 - cost * turnover))
        positions = next_positions
        turnovers.append(turnover)
        names_held.append(len(held))

    curve = pd.Series(equity, index=months)
    years = (months[-1] - months[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1.0 / years) - 1.0 if years > 0 else 0.0
    drawdown = float((curve / curve.cummax() - 1.0).min())
    monthly_returns = curve.pct_change().dropna()
    metrics = {
        "cagr": float(cagr),
        "max_drawdown": drawdown,
        "worst_month": float(monthly_returns.min()) if not monthly_returns.empty else 0.0,
        "best_month": float(monthly_returns.max()) if not monthly_returns.empty else 0.0,
        "years": float(years),
        "turnover_annual": float(sum(turnovers) / years) if years > 0 else 0.0,
        "avg_names": float(sum(names_held) / max(len(names_held), 1)),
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
        return {"error": (result.stderr or result.stdout).strip()[:200]}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"error": "unparseable score output"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--short", default=None)
    parser.add_argument("--start", default="2020-06-30")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--top-n", type=int, default=10)
    parser.add_argument("--hold-months", type=int, default=3)
    parser.add_argument("--cash", type=float, default=0.10)
    parser.add_argument("--cost", type=float, default=0.005)
    parser.add_argument("--stop-loss", type=float, default=0.35)
    parser.add_argument("--regime", action="store_true")
    parser.add_argument("--min-buyers", type=int, default=2)
    parser.add_argument("--min-si", type=float, default=0.15)
    parser.add_argument("--min-dtc", type=float, default=5.0)
    parser.add_argument("--min-mcap", type=float, default=300e6)
    parser.add_argument("--max-mcap", type=float, default=3e9)
    parser.add_argument("--window-days", type=int, default=60)
    parser.add_argument("--max-price-ratio", type=float, default=0.70)
    parser.add_argument("--curve-out", default=None)
    args = parser.parse_args(argv)

    price_dir = _pick(PRICE_CANDIDATES, args.prices)
    fund_path = _pick(FUNDAMENTAL_CANDIDATES, args.fundamentals)
    insider_path = _pick(INSIDER_CANDIDATES, args.insiders)
    short_path = _pick(SHORT_CANDIDATES, args.short)
    missing = [
        name
        for name, value in (
            ("prices", price_dir),
            ("fundamentals", fund_path),
            ("insiders", insider_path),
            ("short_interest", short_path),
        )
        if value is None
    ]
    if missing:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": missing}, indent=2))
        return 2

    prices = load_prices(price_dir)
    fundamentals = load_fundamentals(fund_path)
    insiders = load_insiders(insider_path)
    short = load_short(short_path)
    if not prices or fundamentals.empty or insiders.empty or short.empty:
        print(
            json.dumps(
                {
                    "status": "DATA_BLOCKER",
                    "prices": len(prices),
                    "fundamentals": len(fundamentals),
                    "insiders": len(insiders),
                    "short_rows": len(short),
                },
                indent=2,
            )
        )
        return 2

    curve, metrics = backtest(
        prices,
        insiders,
        fundamentals,
        short,
        pd.Timestamp(args.start),
        pd.Timestamp(args.end),
        top_n=args.top_n,
        hold_months=args.hold_months,
        cash_buffer=args.cash,
        cost=args.cost,
        stop_loss=args.stop_loss,
        regime=args.regime,
        signal_kwargs={
            "window_days": args.window_days,
            "min_buyers": args.min_buyers,
            "min_si_ratio": args.min_si,
            "min_dtc": args.min_dtc,
            "min_mcap": args.min_mcap,
            "max_mcap": args.max_mcap,
            "max_price_ratio": args.max_price_ratio,
        },
    )
    payload = {
        "status": "RAN",
        "strategy": "CROWDED",
        "params": {
            "top_n": args.top_n,
            "hold_months": args.hold_months,
            "cash_buffer": args.cash,
            "cost": args.cost,
            "stop_loss": args.stop_loss,
            "regime": bool(args.regime),
            "start": args.start,
            "end": args.end,
        },
        "universe": {
            "price_tickers": len(prices),
            "short_rows": int(len(short)),
            "survivorship_biased": True,
        },
        "metrics": metrics,
        "after_tax": score_after_tax(metrics),
    }
    if args.curve_out:
        curve.rename("equity").to_csv(args.curve_out)
        payload["curve_out"] = args.curve_out
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
