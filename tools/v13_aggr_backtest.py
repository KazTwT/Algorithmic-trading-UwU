#!/usr/bin/env python3
"""Aggressive leveraged-ETF diagnostics for Track V13.

This is a research-only, no-order backtest over the pinned Yahoo snapshot in
``data/yahoo_aggr``.  It never touches V10.1 settings, execution code,
credentials or orders.  Every result is labelled AGGRESSIVE - DIAGNOSTIC ONLY.

Variants
--------
* Top-2 monthly momentum rotation, 126-session rank, 200-session SMA gate.
* Top-5 monthly momentum rotation (same rule, five names).
* Top-3 decomposition: no trend gate, trend-gated, and trend-gated with a
  25 % / 30 % portfolio-volatility gross cap (1.0x maximum).
* TQQQ buy-and-hold control.

Execution
---------
Signals are read at the session-N close and filled at the session-N+1 open.
Orders are capped at 5 % of the trailing 20-session average dollar volume and
carry forward to later sessions until the fixed target share count is reached.
This mirrors the V10.1 participation guard without letting unfilled residuals
silently change the strategy.  Costs come from the shared
``trading.services.execution_costs.CostModel`` (5-35 bps half-spread,
sqrt market impact, SEC/TAF, no commission).  The book is cash-only and never
uses margin.

Data
----
The loader applies ``adjclose/close`` to the whole bar so splits and dividends
do not create fake cliffs.  It repairs the swapped ``volume/adjclose`` headers
used by this snapshot and drops a single corrupt DFEN row on 2024-06-03
(low 0.27 against surrounding prices near 28); see the generated report.

Usage
-----
    python tools/v13_aggr_backtest.py --output tmp/v13_aggr_results.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel  # noqa: E402
DATA_DIR = ROOT / "data" / "yahoo_aggr"
START = date(2011, 1, 3)
END = date(2026, 12, 4)
INITIAL_CAPITAL = 250_000.0
TRADING_DAYS = 252
MAX_PARTICIPATION = 0.05
ADV_WINDOW = 20
VOL_WINDOW = 21
COSTS = CostModel(price_tick=Decimal("0.000001"))

LABEL = "AGGRESSIVE - DIAGNOSTIC ONLY"


@dataclass(frozen=True)
class Bar:
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    adjclose: float
    adjopen: float


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return 0.5 * (ordered[middle - 1] + ordered[middle])


def load_ticker(path: Path) -> Tuple[List[Bar], List[Tuple[date, str]]]:
    """Load one Yahoo CSV, detect the swapped trailing labels, drop bad rows."""

    raw_rows: List[Tuple[date, float, float, float, float, float, float]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for row in reader:
            if len(row) < 7:
                continue
            try:
                day = date.fromisoformat(row[0][:10])
                open_price = float(row[1])
                high = float(row[2])
                low = float(row[3])
                close = float(row[4])
                first = float(row[5])
                second = float(row[6])
            except (TypeError, ValueError):
                continue
            if close <= 0:
                continue
            raw_rows.append((day, open_price, high, low, close, first, second))

    if not raw_rows:
        return [], []

    first_scores = [
        abs(math.log(row[5] / row[4]))
        for row in raw_rows
        if row[5] > 0 and row[4] > 0
    ]
    second_scores = [
        abs(math.log(row[6] / row[4]))
        for row in raw_rows
        if row[6] > 0 and row[4] > 0
    ]
    swapped = _median(first_scores) > _median(second_scores)

    bars: List[Bar] = []
    repairs: List[Tuple[date, str]] = []
    for day, open_price, high, low, close, first, second in raw_rows:
        adjclose, volume = (second, first) if swapped else (first, second)
        if adjclose <= 0 or volume < 0:
            continue
        if min(open_price, high, low, close) <= 0:
            repairs.append((day, "non-positive OHLC"))
            continue
        if low < 0.5 * min(open_price, close) or high > 2.0 * max(open_price, close):
            repairs.append(
                (
                    day,
                    f"bad OHLC o={open_price:.2f} h={high:.2f} "
                    f"l={low:.2f} c={close:.2f}",
                )
            )
            continue
        factor = adjclose / close
        bars.append(
            Bar(
                day=day,
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=volume,
                adjclose=adjclose,
                adjopen=open_price * factor,
            )
        )
    bars.sort(key=lambda bar: bar.day)
    return bars, repairs


@dataclass
class Universe:
    series: Dict[str, List[Bar]]
    by_date: Dict[str, Dict[date, Bar]]
    dates: Dict[str, List[date]]
    position: Dict[str, Dict[date, int]]
    calendar: List[date]
    repairs: Dict[str, List[Tuple[date, str]]]


def build_universe(data_dir: Path = DATA_DIR) -> Universe:
    series: Dict[str, List[Bar]] = {}
    repairs: Dict[str, List[Tuple[date, str]]] = {}
    for path in sorted(data_dir.glob("*.csv")):
        bars, bad = load_ticker(path)
        if not bars:
            continue
        series[path.stem] = bars
        if bad:
            repairs[path.stem] = bad
    calendar = sorted({bar.day for bars in series.values() for bar in bars})
    by_date = {ticker: {bar.day: bar for bar in bars} for ticker, bars in series.items()}
    dates = {ticker: [bar.day for bar in bars] for ticker, bars in series.items()}
    position = {
        ticker: {day: index for index, day in enumerate(bar_dates)}
        for ticker, bar_dates in dates.items()
    }
    return Universe(series, by_date, dates, position, calendar, repairs)


def _sma(bars: Sequence[Bar], index: int, window: int) -> Optional[float]:
    if index + 1 < window:
        return None
    return sum(bar.adjclose for bar in bars[index - window + 1 : index + 1]) / window


def _return(bars: Sequence[Bar], index: int, window: int) -> Optional[float]:
    if index < window:
        return None
    previous = bars[index - window].adjclose
    if previous <= 0:
        return None
    return bars[index].adjclose / previous - 1.0


def _adv(
    universe: Universe, ticker: str, session: date, window: int = ADV_WINDOW
) -> float:
    dates = universe.dates[ticker]
    index = universe.position[ticker].get(session)
    if index is None:
        return 0.0
    values = [
        universe.by_date[ticker][dates[i]].close
        * universe.by_date[ticker][dates[i]].volume
        for i in range(max(0, index - window + 1), index + 1)
    ]
    return sum(values) / len(values) if values else 0.0


def _basket_vol(
    universe: Universe, selected: Sequence[str], session: date, window: int = VOL_WINDOW
) -> Optional[float]:
    if not selected:
        return None
    usable_sets = []
    for ticker in selected:
        position = universe.position[ticker].get(session)
        if position is None:
            continue
        usable_sets.append(
            set(universe.dates[ticker][max(0, position - window + 1) : position + 1])
        )
    if not usable_sets:
        return None
    common = sorted(set.intersection(*usable_sets))[-window:]
    if len(common) < max(10, window // 2):
        return None
    rows = []
    for ticker in selected:
        values = []
        for index in range(1, len(common)):
            start = universe.by_date[ticker].get(common[index - 1])
            end = universe.by_date[ticker].get(common[index])
            if start is None or end is None or start.adjclose <= 0:
                return None
            values.append(end.adjclose / start.adjclose - 1.0)
        rows.append(values)
    covariance = np.cov(np.asarray(rows), ddof=1)
    if np.ndim(covariance) == 0:
        covariance = np.asarray([[float(covariance)]])
    weights = np.ones(len(selected)) / len(selected)
    variance = float(weights @ covariance @ weights)
    if not math.isfinite(variance) or variance <= 0:
        return None
    return math.sqrt(variance) * math.sqrt(TRADING_DAYS)


def make_target(
    universe: Universe,
    session: date,
    top_n: int,
    *,
    vol_target: Optional[float] = None,
    trend_gate: bool = True,
) -> Dict[str, float]:
    ranked: List[Tuple[float, str]] = []
    for ticker, bars in universe.series.items():
        index = universe.position[ticker].get(session)
        if index is None:
            continue
        sma200 = _sma(bars, index, 200)
        momentum = _return(bars, index, 126)
        if sma200 is None or momentum is None:
            continue
        if trend_gate and bars[index].adjclose <= sma200:
            continue
        ranked.append((momentum, ticker))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    selected = [ticker for _, ticker in ranked[:top_n]]
    if not selected:
        return {}
    gross = 1.0
    if vol_target is not None:
        realized = _basket_vol(universe, selected, session)
        if realized is not None and realized > 1e-9:
            gross = min(1.0, vol_target / realized)
    weight = gross / len(selected)
    return {ticker: weight for ticker in selected}


def _price(
    universe: Universe,
    ticker: str,
    session: date,
    last_prices: Mapping[str, float],
    field: str = "adjclose",
) -> Optional[float]:
    bar = universe.by_date[ticker].get(session)
    if bar is not None:
        return getattr(bar, field)
    return last_prices.get(ticker)


def run_variant(
    name: str,
    universe: Universe,
    top_n: int,
    *,
    vol_target: Optional[float] = None,
    monthly: bool = True,
    trend_gate: bool = True,
) -> Dict[str, object]:
    start_index = next(
        index for index, day in enumerate(universe.calendar) if day >= START
    )
    end_index = max(
        index for index, day in enumerate(universe.calendar) if day <= END
    )
    eval_dates = universe.calendar[start_index : end_index + 1]
    first_signal = universe.calendar[max(0, start_index - 1)]
    pending_target: Optional[Dict[str, float]] = make_target(
        universe,
        first_signal,
        top_n,
        vol_target=vol_target,
        trend_gate=trend_gate,
    )
    pending_shares: Optional[Dict[str, float]] = None

    cash = INITIAL_CAPITAL
    shares = {ticker: 0.0 for ticker in universe.series}
    last_prices: Dict[str, float] = {}
    equity_curve: List[Tuple[date, float]] = []
    trades: List[Tuple[date, str, float, float, float, float]] = []
    total_traded = 0.0
    total_cost = 0.0
    total_regulatory = 0.0
    holding_counts: List[int] = []

    for index, session in enumerate(eval_dates):
        if pending_target is not None:
            open_value = sum(
                quantity * (_price(universe, ticker, session, last_prices, "adjopen") or 0.0)
                for ticker, quantity in shares.items()
                if quantity
            )
            open_equity = cash + open_value
            if pending_shares is None:
                pending_shares = {}
                for ticker, weight in pending_target.items():
                    price = _price(universe, ticker, session, last_prices, "adjopen")
                    if price and price > 0:
                        pending_shares[ticker] = weight * open_equity / price
            target_shares = pending_shares
            names = set(shares) | set(target_shares)
            deltas = {
                ticker: target_shares.get(ticker, 0.0) - shares.get(ticker, 0.0)
                for ticker in names
            }
            for ticker in list(deltas):
                if abs(deltas[ticker]) < 1e-9:
                    continue
                price = _price(universe, ticker, session, last_prices, "adjopen")
                if not price:
                    deltas[ticker] = 0.0
                    continue
                adv = _adv(universe, ticker, session)
                cap = (MAX_PARTICIPATION * adv) if adv > 0 else abs(deltas[ticker]) * price
                max_shares = cap / price if price > 0 else 0.0
                if abs(deltas[ticker]) > max_shares:
                    deltas[ticker] = math.copysign(max_shares, deltas[ticker])

            for ticker, delta in sorted(deltas.items(), key=lambda item: item[1]):
                if delta >= -1e-9 or shares.get(ticker, 0.0) <= 0:
                    continue
                price = _price(universe, ticker, session, last_prices, "adjopen")
                if not price:
                    continue
                quantity = min(-delta, shares[ticker])
                if quantity <= 0:
                    continue
                notional = quantity * price
                adv = _adv(universe, ticker, session)
                participation = min(1.0, notional / adv) if adv > 0 else 0.0
                bps = COSTS.half_spread_bps_for(Decimal(str(adv))) + COSTS.impact_bps(
                    Decimal(str(participation))
                )
                cost = float(Decimal(str(notional)) * bps / Decimal("10000"))
                regulatory = float(
                    COSTS.regulatory_fees(
                        shares=int(quantity), price=Decimal(str(price))
                    )
                )
                cash += notional - cost - regulatory
                shares[ticker] -= quantity
                total_traded += notional
                total_cost += cost
                total_regulatory += regulatory
                trades.append((session, ticker, -quantity, price, notional, cost + regulatory))

            desired = []
            for ticker, delta in sorted(deltas.items(), key=lambda item: item[1]):
                if delta <= 1e-9:
                    continue
                price = _price(universe, ticker, session, last_prices, "adjopen")
                if price and price > 0:
                    desired.append((ticker, delta, price, delta * price))
            total_desired = sum(item[3] for item in desired)
            scale = min(1.0, cash / (total_desired * 1.001)) if total_desired > 0 else 0.0
            for ticker, _delta, price, desired_notional in desired:
                notional = desired_notional * scale
                quantity = notional / price
                if quantity <= 0:
                    continue
                adv = _adv(universe, ticker, session)
                participation = min(1.0, notional / adv) if adv > 0 else 0.0
                bps = COSTS.half_spread_bps_for(Decimal(str(adv))) + COSTS.impact_bps(
                    Decimal(str(participation))
                )
                cost = float(Decimal(str(notional)) * bps / Decimal("10000"))
                if notional + cost > cash:
                    notional = max(0.0, cash - cost)
                    quantity = notional / price
                if quantity <= 0:
                    continue
                cash -= notional + cost
                shares[ticker] += quantity
                total_traded += notional
                total_cost += cost
                trades.append((session, ticker, quantity, price, notional, cost))

            filled = all(
                abs(shares.get(ticker, 0.0) - target) <= max(1e-6, abs(target) * 1e-3)
                for ticker, target in target_shares.items()
            )
            if filled:
                pending_target = None
                pending_shares = None
            elif index < len(eval_dates) - 1:
                pass

        for ticker in universe.series:
            bar = universe.by_date[ticker].get(session)
            if bar is not None and bar.adjclose > 0:
                last_prices[ticker] = bar.adjclose
        value = cash
        for ticker, quantity in shares.items():
            if abs(quantity) > 1e-12:
                price = _price(universe, ticker, session, last_prices)
                if price:
                    value += quantity * price
        equity_curve.append((session, value))
        holding_counts.append(
            sum(1 for quantity in shares.values() if abs(quantity) > 1e-9)
        )

        if monthly and index < len(eval_dates) - 1:
            next_session = eval_dates[index + 1]
            if next_session.month != session.month:
                pending_target = make_target(
                    universe,
                    session,
                    top_n,
                    vol_target=vol_target,
                    trend_gate=trend_gate,
                )
                pending_shares = None

    return metrics(
        name,
        equity_curve,
        total_traded,
        total_cost,
        total_regulatory,
        holding_counts,
        trades,
    )


def metrics(
    name: str,
    curve: Sequence[Tuple[date, float]],
    traded: float,
    cost: float,
    regulatory: float,
    holding_counts: Sequence[int],
    trades: Sequence[Tuple[date, str, float, float, float, float]],
) -> Dict[str, object]:
    equity = np.asarray([value for _, value in curve], dtype=float)
    days = [session for session, _ in curve]
    sessions = len(equity)
    years = (days[-1] - days[0]).days / 365.25
    cagr = (equity[-1] / equity[0]) ** (1.0 / years) - 1.0 if years > 0 else -1.0
    daily = np.diff(equity) / equity[:-1]
    sharpe = (
        float(np.mean(daily) / np.std(daily, ddof=1) * math.sqrt(TRADING_DAYS))
        if len(daily) > 2 and np.std(daily) > 0
        else 0.0
    )
    peak = np.maximum.accumulate(equity)
    drawdown = 1.0 - equity / peak
    max_drawdown = float(np.max(drawdown))
    trough_index = int(np.argmax(drawdown))
    trough = days[trough_index]
    peak_index = int(np.argmax(equity[: trough_index + 1])) if trough_index > 0 else 0

    month_end: Dict[Tuple[int, int], Tuple[date, float]] = {}
    for session, value in curve:
        month_end[(session.year, session.month)] = (session, value)
    monthly: List[Tuple[Tuple[int, int], date, float]] = []
    previous = equity[0]
    for key in sorted(month_end):
        session, value = month_end[key]
        monthly.append((key, session, value / previous - 1.0))
        previous = value
    worst_month = min(monthly, key=lambda item: item[2]) if monthly else ((0, 0), days[0], 0.0)

    year_end: Dict[int, Tuple[date, float]] = {}
    for session, value in curve:
        year_end[session.year] = (session, value)
    yearly: List[Tuple[int, float]] = []
    previous = equity[0]
    for year in sorted(year_end):
        session, value = year_end[year]
        yearly.append((year, value / previous - 1.0))
        previous = value
    worst_year = min(yearly, key=lambda item: item[1]) if yearly else (0, 0.0)

    average_equity = float(np.mean(equity))
    turnover = traded / average_equity / years if years > 0 else 0.0
    cost_dollars = cost + regulatory
    return {
        "label": LABEL,
        "name": name,
        "start": str(days[0]),
        "end": str(days[-1]),
        "sessions": sessions,
        "years": years,
        "initial": float(equity[0]),
        "final": float(equity[-1]),
        "total_return_pct": float(equity[-1] / equity[0] - 1.0) * 100.0,
        "cagr_pct": cagr * 100.0,
        "sharpe": sharpe,
        "max_drawdown_pct": max_drawdown * 100.0,
        "calmar": cagr / max_drawdown if max_drawdown > 0 else 0.0,
        "worst_year": worst_year[0],
        "worst_year_pct": worst_year[1] * 100.0,
        "worst_month": f"{worst_month[0][0]:04d}-{worst_month[0][1]:02d}",
        "worst_month_pct": worst_month[2] * 100.0,
        "maxdd_peak": str(days[peak_index]),
        "maxdd_trough": str(trough),
        "maxdd_trough_month": f"{trough.year:04d}-{trough.month:02d}",
        "turnover_annualized": turnover,
        "cost_dollars": cost_dollars,
        "cost_pct_initial": cost_dollars / float(equity[0]) * 100.0,
        "cost_annual_pct": cost_dollars / average_equity / years * 100.0
        if years > 0
        else 0.0,
        "avg_holdings": float(np.mean(holding_counts)) if holding_counts else 0.0,
        "min_holdings": int(np.min(holding_counts)) if holding_counts else 0,
        "max_holdings": int(np.max(holding_counts)) if holding_counts else 0,
        "trades": len(trades),
        "yearly": [{"year": year, "return_pct": value * 100.0} for year, value in yearly],
        "monthly": [
            {"month": f"{key[0]:04d}-{key[1]:02d}", "return_pct": value * 100.0}
            for key, _session, value in monthly
        ],
        "daily_returns": daily.tolist(),
        "equity_curve": [
            {"date": str(session), "equity": float(value)} for session, value in curve
        ],
    }


def monte_carlo(
    daily_returns: Sequence[float],
    *,
    paths: int = 1000,
    block: int = 21,
    seed: int = 20261206,
) -> Dict[str, float]:
    returns = np.asarray(daily_returns, dtype=float)
    sessions = len(returns)
    if sessions <= block:
        return {}
    rng = np.random.default_rng(seed)
    block_count = int(math.ceil(sessions / block))
    starts = rng.integers(0, sessions - block + 1, size=(paths, block_count))
    cagrs = []
    drawdowns = []
    for row in starts:
        sample = np.concatenate([returns[start : start + block] for start in row])[:sessions]
        equity = np.cumprod(1.0 + sample)
        cagrs.append(equity[-1] ** (TRADING_DAYS / sessions) - 1.0)
        peak = np.maximum.accumulate(equity)
        drawdowns.append(float(np.max(1.0 - equity / peak)))
    cagrs_array = np.asarray(cagrs)
    drawdowns_array = np.asarray(drawdowns)
    return {
        "paths": paths,
        "block_sessions": block,
        "seed": seed,
        "median_cagr_pct": float(np.median(cagrs_array) * 100.0),
        "p5_cagr_pct": float(np.percentile(cagrs_array, 5) * 100.0),
        "p95_maxdd_pct": float(np.percentile(drawdowns_array, 95) * 100.0),
        "prob_dd70": float(np.mean(drawdowns_array >= 0.70)),
        "prob_dd80": float(np.mean(drawdowns_array >= 0.80)),
        "prob_dd90": float(np.mean(drawdowns_array >= 0.90)),
    }


def run_all() -> Dict[str, object]:
    universe = build_universe()
    variants = [
        ("Top-2 momentum rotation", 2, None, True, True),
        ("Top-5 diversified momentum", 5, None, True, True),
        ("Top-3 no trend gate", 3, None, True, False),
        ("Top-3 trend-gated base", 3, None, True, True),
        ("Top-3 trend-gated + 25% vol target", 3, 0.25, True, True),
        ("Top-3 trend-gated + 30% vol target", 3, 0.30, True, True),
    ]
    results: Dict[str, Dict[str, object]] = {}
    for name, top_n, vol_target, monthly, trend_gate in variants:
        results[name] = run_variant(
            name,
            universe,
            top_n,
            vol_target=vol_target,
            monthly=monthly,
            trend_gate=trend_gate,
        )

    tqqq_series = {ticker: bars for ticker, bars in universe.series.items() if ticker == "TQQQ"}
    tqqq_by_date = {ticker: universe.by_date[ticker] for ticker in tqqq_series}
    tqqq_dates = {ticker: universe.dates[ticker] for ticker in tqqq_series}
    tqqq_position = {ticker: universe.position[ticker] for ticker in tqqq_series}
    tqqq_universe = Universe(
        tqqq_series,
        tqqq_by_date,
        tqqq_dates,
        tqqq_position,
        universe.calendar,
        {},
    )
    results["TQQQ buy-and-hold control"] = run_variant(
        "TQQQ buy-and-hold control",
        tqqq_universe,
        1,
        monthly=False,
        trend_gate=False,
    )

    for result in results.values():
        result["monte_carlo"] = monte_carlo(result["daily_returns"])

    return {
        "label": LABEL,
        "start": str(START),
        "end": str(END),
        "initial_capital": INITIAL_CAPITAL,
        "max_participation": MAX_PARTICIPATION,
        "cost_model": {
            "commission_per_share": float(COSTS.commission_per_share),
            "half_spread_bps": float(COSTS.half_spread_bps),
            "max_half_spread_bps": float(COSTS.max_half_spread_bps),
            "impact_coefficient_bps": float(COSTS.impact_coefficient_bps),
            "sec_fee_rate": float(COSTS.sec_fee_rate),
            "finra_taf_per_share": float(COSTS.finra_taf_per_share),
        },
        "data": {
            "tickers": {
                ticker: {
                    "first": str(bars[0].day),
                    "last": str(bars[-1].day),
                    "rows": len(bars),
                }
                for ticker, bars in universe.series.items()
            },
            "repairs": {
                ticker: [
                    {"date": str(day), "reason": reason} for day, reason in repairs
                ]
                for ticker, repairs in universe.repairs.items()
            },
            "sessions": len(universe.calendar),
        },
        "variants": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="", help="write the full JSON payload here")
    args = parser.parse_args()
    payload = run_all()
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    for name, result in payload["variants"].items():
        print(
            f"{name:40s} CAGR {result['cagr_pct']:6.2f}%  "
            f"Sharpe {result['sharpe']:.2f}  MaxDD {result['max_drawdown_pct']:5.2f}%  "
            f"WorstY {result['worst_year']} {result['worst_year_pct']:6.2f}%  "
            f"Turn {result['turnover_annualized']:5.2f}x  "
            f"Cost {result['cost_pct_initial']:5.2f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
