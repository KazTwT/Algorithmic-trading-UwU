#!/usr/bin/env python3
"""Real-data research backtest for T-QQQL: levered QQQ via margin.

The book holds QQQ directly at a chosen gross exposure through a margin
account, gated by a monthly ``QQQ close > SMA200`` rule.  It never places an
order, never touches credentials and never writes to the live settings.

Mechanics
---------
* Signals are formed at session N's close and executed at session N+1's open
  (the same one-session lag as the V10.1 engine).
* The gate is re-evaluated on the last session of each calendar month.  When
  the gate is on the QQQ sleeve is rebalanced to the target gross at the next
  open; when it is off the sleeve is sold to cash.
* Margin is the only leverage.  The borrowed part of the position is charged
  7.5% a year, accrued daily on a negative cash balance.  Idle cash earns 0%
  (deliberately conservative; live T-bills have paid roughly 4%).
* One-way trading cost is 5 bps of traded notional (half-spread plus modest
  impact) with zero commission.  This is intentionally simple and is not the
  V10.1/V11 execution path.
* No leveraged ETF is used except the explicitly labelled TQQQ control, and
  that control is unavailable in this checkout (no ``data/yahoo_v10`` TQQQ
  snapshot).

The script only loads the pinned Yahoo snapshots in ``data/yahoo``.  It uses
the repository's own adjusted-OHLCY loader so split/dividend adjustment is
identical to the V11 research track.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402

TRADING_DAYS = 252
MARGIN_RATE = 0.075
CASH_RATE = 0.0
COST_BPS = 5.0
DEFAULT_CAPITAL = 250_000.0
DEFAULT_SPLIT = date(2019, 1, 1)
ETF_UNIVERSE = (
    "SPY", "QQQ", "IWM", "EFA", "TLT", "GLD",
    "XLE", "XLF", "XLK", "XLV", "XLI", "XLP",
    "XLU", "XLB", "XLRE", "XLY", "XLC",
)


@dataclass
class Series:
    dates: List[date]
    open: np.ndarray
    close: np.ndarray


def load_series(ticker: str, data_dir: Path) -> Series:
    path = data_dir / f"{ticker}.csv"
    bars = load_yahoo_csv(path)
    if not bars:
        raise SystemExit(f"empty or missing series: {path}")
    return Series(
        dates=[bar.date for bar in bars],
        open=np.array([bar.open for bar in bars], dtype=float),
        close=np.array([bar.close for bar in bars], dtype=float),
    )


def align_to(dates: Sequence[date], series: Series) -> Tuple[np.ndarray, np.ndarray]:
    """Align a ticker onto the master calendar, leaving NaN outside its life."""
    index = {day: i for i, day in enumerate(series.dates)}
    opens = np.full(len(dates), np.nan)
    closes = np.full(len(dates), np.nan)
    for i, day in enumerate(dates):
        j = index.get(day)
        if j is not None:
            opens[i] = series.open[j]
            closes[i] = series.close[j]
    return opens, closes


def month_end_indices(dates: Sequence[date]) -> List[int]:
    out: List[int] = []
    for i, day in enumerate(dates):
        if i + 1 == len(dates) or (dates[i + 1].year, dates[i + 1].month) != (day.year, day.month):
            out.append(i)
    return out


def sma(values: np.ndarray, index: int, window: int) -> Optional[float]:
    if index + 1 < window:
        return None
    chunk = values[index + 1 - window:index + 1]
    if np.isnan(chunk).any():
        return None
    return float(chunk.mean())


def trailing_vol(close: np.ndarray, index: int, window: int) -> Optional[float]:
    if index < window:
        return None
    chunk = close[index + 1 - window:index + 1]
    if np.isnan(chunk).any():
        return None
    returns = chunk[1:] / chunk[:-1] - 1.0
    if len(returns) < 2:
        return None
    value = float(np.std(returns, ddof=1) * math.sqrt(TRADING_DAYS))
    return value if value > 0 else None


def drawdown(values: np.ndarray) -> Tuple[float, int, int]:
    """Return (max drawdown, trough index, peak index)."""
    peak = values[0]
    peak_i = 0
    max_dd = 0.0
    trough_i = 0
    max_peak_i = 0
    for i, value in enumerate(values):
        if value > peak:
            peak = value
            peak_i = i
        dd = (peak - value) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
            trough_i = i
            max_peak_i = peak_i
    return max_dd, trough_i, max_peak_i


def yearly_returns(values: np.ndarray, dates: Sequence[date]) -> Dict[str, float]:
    grouped: Dict[int, List[float]] = {}
    for value, day in zip(values, dates):
        grouped.setdefault(day.year, []).append(float(value))
    out: Dict[str, float] = {}
    previous: Optional[float] = None
    for year in sorted(grouped):
        rows = grouped[year]
        start = previous if previous is not None else rows[0]
        end = rows[-1]
        previous = end
        out[str(year)] = round((end / start - 1.0) * 100.0, 2) if start > 0 else 0.0
    return out


def metrics(values: np.ndarray, dates: Sequence[date]) -> Dict[str, object]:
    values = np.asarray(values, dtype=float)
    if len(values) < 2 or values[0] <= 0:
        return {}
    previous = values[:-1]
    returns = np.where(
        previous > 0,
        values[1:] / np.where(previous > 0, previous, 1.0) - 1.0,
        0.0,
    )
    years = (len(values) - 1) / TRADING_DAYS
    cagr = (values[-1] / values[0]) ** (1.0 / years) - 1.0 if values[-1] > 0 else -1.0
    std = float(np.std(returns, ddof=1)) if len(returns) > 1 else 0.0
    sharpe = float(np.mean(returns) / std * math.sqrt(TRADING_DAYS)) if std > 0 else 0.0
    max_dd, trough_i, peak_i = drawdown(values)
    yearly = yearly_returns(values, dates)
    downside = returns[returns < 0]
    sortino = (
        float(np.mean(returns) / math.sqrt(np.mean(downside ** 2)) * math.sqrt(TRADING_DAYS))
        if len(downside) and np.mean(downside ** 2) > 0
        else 0.0
    )
    monthly: Dict[Tuple[int, int], List[float]] = {}
    for value, day in zip(values, dates):
        monthly.setdefault((day.year, day.month), []).append(float(value))
    month_returns: List[float] = []
    prev: Optional[float] = None
    for key in sorted(monthly):
        rows = monthly[key]
        base = prev if prev is not None else rows[0]
        if base > 0:
            month_returns.append(rows[-1] / base - 1.0)
        prev = rows[-1]
    return {
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "volatility_pct": round(std * math.sqrt(TRADING_DAYS) * 100.0, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "calmar": round(cagr / max_dd, 2) if max_dd > 0 else 0.0,
        "worst_year_pct": min(yearly.values()) if yearly else 0.0,
        "best_year_pct": max(yearly.values()) if yearly else 0.0,
        "worst_month_pct": round(min(month_returns) * 100.0, 2) if month_returns else 0.0,
        "years": round(years, 2),
        "final_equity": round(float(values[-1]), 2),
        "max_dd_peak": dates[peak_i].isoformat(),
        "max_dd_trough": dates[trough_i].isoformat(),
        "yearly_returns": yearly,
    }


def simulate_single(
    dates: Sequence[date],
    opens: np.ndarray,
    closes: np.ndarray,
    targets: Mapping[int, float],
    *,
    capital: float = DEFAULT_CAPITAL,
    cost_bps: float = COST_BPS,
    margin_rate: float = MARGIN_RATE,
    cash_rate: float = CASH_RATE,
) -> Dict[str, object]:
    """Run one margin-funded single-asset sleeve.

    ``targets`` maps a session index to the gross exposure to hold after that
    session's open.  The decision itself was formed on the previous close.
    """
    n = len(dates)
    shares = 0.0
    cash = float(capital)
    equity = np.zeros(n)
    gross = np.zeros(n)
    interest = np.zeros(n)
    costs = np.zeros(n)
    traded = np.zeros(n)
    ruin_index: Optional[int] = None
    for t in range(n):
        if ruin_index is not None:
            equity[t] = 0.0
            continue
        if t in targets:
            eq_open = shares * opens[t] + cash
            target = float(targets[t])
            desired = target * eq_open / opens[t] if target > 0 and opens[t] > 0 else 0.0
            delta = desired - shares
            notional = abs(delta) * opens[t]
            cost = notional * cost_bps / 10_000.0
            cash -= delta * opens[t] + cost
            shares = desired
            costs[t] += cost
            traded[t] += notional
        equity_close = shares * closes[t] + cash
        if cash < 0:
            charge = -cash * margin_rate / TRADING_DAYS
            cash -= charge
            interest[t] += charge
        elif cash > 0 and cash_rate:
            cash += cash * cash_rate / TRADING_DAYS
        equity[t] = shares * closes[t] + cash
        if equity[t] <= 0:
            equity[t] = 0.0
            ruin_index = t
        gross[t] = (shares * closes[t] / equity[t]) if equity[t] > 0 else 0.0
    return {
        "equity": equity,
        "ruin_index": ruin_index,
        "gross": gross,
        "interest": interest,
        "costs": costs,
        "traded": traded,
        "shares": shares,
        "cash": cash,
    }


def simulate_trend(
    dates: Sequence[date],
    opens: Mapping[str, np.ndarray],
    closes: Mapping[str, np.ndarray],
    *,
    capital: float = DEFAULT_CAPITAL,
    lookback: int = 185,
    top_n: int = 8,
    cost_bps: float = COST_BPS,
    cash_rate: float = CASH_RATE,
) -> Dict[str, object]:
    """The V11 185-session, top-8 equal-weight ETF trend book (1.0x, cash-only)."""
    n = len(dates)
    month_ends = month_end_indices(dates)
    targets: Dict[int, Dict[str, float]] = {}
    decisions: List[Dict[str, object]] = []
    for i in month_ends:
        if i < lookback:
            continue
        ranked: List[Tuple[float, str]] = []
        for ticker in closes:
            window = closes[ticker][i - lookback:i + 1]
            if np.isnan(window).any():
                continue
            start = closes[ticker][i - lookback]
            if start <= 0:
                continue
            momentum = closes[ticker][i] / start - 1.0
            if momentum > 0:
                ranked.append((float(momentum), ticker))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        held = [ticker for _, ticker in ranked[:top_n]]
        if i + 1 < n:
            weight = 1.0 / len(held) if held else 0.0
            targets[i + 1] = {ticker: weight for ticker in held}
        decisions.append({
            "decision_date": dates[i].isoformat(),
            "execution_date": dates[i + 1].isoformat() if i + 1 < n else None,
            "held": held,
        })
    shares = {ticker: 0.0 for ticker in closes}
    cash = float(capital)
    equity = np.zeros(n)
    interest = np.zeros(n)
    costs = np.zeros(n)
    for t in range(n):
        if t in targets:
            weights = targets[t]
            eq_open = cash + sum(
                shares[ticker] * opens[ticker][t]
                for ticker in shares
                if not math.isnan(opens[ticker][t])
            )
            desired_notional = {
                ticker: weight * eq_open for ticker, weight in weights.items()
            }
            estimated_cost = sum(
                abs((desired_notional.get(ticker, 0.0) / opens[ticker][t]) - shares[ticker])
                * opens[ticker][t]
                for ticker in shares
                if ticker in weights
            ) * cost_bps / 10_000.0
            net_equity = max(eq_open - estimated_cost, 0.0)
            for ticker in shares:
                price = opens[ticker][t]
                if math.isnan(price) or price <= 0:
                    continue
                desired = weights.get(ticker, 0.0) * net_equity / price
                delta = desired - shares[ticker]
                notional = abs(delta) * price
                cost = notional * cost_bps / 10_000.0
                cash -= delta * price + cost
                shares[ticker] = desired
                costs[t] += cost
        equity[t] = cash + sum(
            shares[ticker] * closes[ticker][t]
            for ticker in shares
            if not math.isnan(closes[ticker][t])
        )
        if cash < 0:
            charge = -cash * MARGIN_RATE / TRADING_DAYS
            cash -= charge
            interest[t] += charge
        elif cash > 0 and cash_rate:
            cash += cash * cash_rate / TRADING_DAYS
        equity[t] = cash + sum(
            shares[ticker] * closes[ticker][t]
            for ticker in shares
            if not math.isnan(closes[ticker][t])
        )
    return {
        "equity": equity,
        "interest": interest,
        "costs": costs,
        "decisions": decisions,
        "shares": shares,
        "cash": cash,
    }


def block_bootstrap(
    returns: np.ndarray,
    *,
    paths: int,
    block: int,
    seed: int,
    thresholds: Sequence[float] = (0.5, 0.6),
) -> Dict[str, object]:
    """Circular block bootstrap of daily net returns, in memory-safe chunks."""
    returns = np.asarray(returns, dtype=float)
    n = len(returns)
    if n < 3 or paths < 1:
        return {}
    rng = np.random.default_rng(seed)
    blocks = int(math.ceil(n / block))
    cagrs = np.empty(paths)
    max_dds = np.empty(paths)
    touches = {str(thr): 0 for thr in thresholds}
    chunk = 500
    done = 0
    while done < paths:
        size = min(chunk, paths - done)
        starts = rng.integers(0, n, size=(size, blocks))
        offsets = np.arange(block)
        indices = (starts[:, :, None] + offsets[None, None, :]) % n
        sample = returns[indices].reshape(size, -1)[:, :n]
        curve = np.cumprod(1.0 + sample, axis=1)
        final = curve[:, -1]
        cagrs[done:done + size] = np.where(
            final > 0, final ** (TRADING_DAYS / n) - 1.0, -1.0
        )
        running = np.maximum.accumulate(curve, axis=1)
        drawdowns = 1.0 - curve / running
        path_dd = drawdowns.max(axis=1)
        max_dds[done:done + size] = path_dd
        for thr in thresholds:
            touches[str(thr)] += int(np.count_nonzero(path_dd >= thr))
        done += size
    return {
        "paths": paths,
        "block_sessions": block,
        "seed": seed,
        "sessions": n,
        "cagr_p5_pct": round(float(np.percentile(cagrs, 5)) * 100.0, 2),
        "cagr_p50_pct": round(float(np.percentile(cagrs, 50)) * 100.0, 2),
        "cagr_p95_pct": round(float(np.percentile(cagrs, 95)) * 100.0, 2),
        "max_dd_p50_pct": round(float(np.percentile(max_dds, 50)) * 100.0, 2),
        "max_dd_p95_pct": round(float(np.percentile(max_dds, 95)) * 100.0, 2),
        "prob_touch_50_pct": round(100.0 * touches["0.5"] / paths, 2),
        "prob_touch_60_pct": round(100.0 * touches["0.6"] / paths, 2),
    }


def oos_slice(values: np.ndarray, dates: Sequence[date], split: date) -> Tuple[np.ndarray, List[date]]:
    start = 0
    for i, day in enumerate(dates):
        if day < split:
            start = i
        else:
            break
    return values[start:], list(dates[start:])


def gate_targets(
    dates: Sequence[date],
    close: np.ndarray,
    *,
    gross: float,
    vol_target: Optional[float] = None,
    vol_window: int = 20,
    vol_cap: float = 1.8,
) -> Tuple[Dict[int, float], List[Dict[str, object]]]:
    """Monthly SMA200 gate, optionally scaled by trailing realised volatility."""
    targets: Dict[int, float] = {}
    ledger: List[Dict[str, object]] = []
    for i in month_end_indices(dates):
        average = sma(close, i, 200)
        if average is None:
            continue
        on = close[i] > average
        target = 0.0
        if on:
            if vol_target is None:
                target = gross
            else:
                realised = trailing_vol(close, i, vol_window)
                target = min(vol_cap, vol_target / realised) if realised else vol_cap
        exec_i = i + 1
        if exec_i < len(dates):
            targets[exec_i] = target
        ledger.append({
            "decision_date": dates[i].isoformat(),
            "execution_date": dates[exec_i].isoformat() if exec_i < len(dates) else None,
            "qqq_close": round(float(close[i]), 4),
            "sma200": round(float(average), 4),
            "gate_on": bool(on),
            "target_gross": round(float(target), 4),
        })
    return targets, ledger


def leverage_path(ledger: Sequence[Mapping[str, object]]) -> Dict[str, object]:
    months_on = sum(1 for row in ledger if row["gate_on"])
    months_off = len(ledger) - months_on
    buckets: Dict[str, int] = {}
    for row in ledger:
        key = f"{float(row['target_gross']):.2f}"
        buckets[key] = buckets.get(key, 0) + 1
    transitions: List[Dict[str, object]] = []
    previous: Optional[float] = None
    for row in ledger:
        target = float(row["target_gross"])
        if previous is None or abs(target - previous) > 1e-9:
            transitions.append({
                "date": row["execution_date"],
                "gross": round(target, 2),
                "gate_on": row["gate_on"],
            })
        previous = target
    return {
        "decision_months": len(ledger),
        "months_on": months_on,
        "months_off": months_off,
        "month_pct_on": round(100.0 * months_on / len(ledger), 1) if ledger else 0.0,
        "target_gross_buckets": dict(sorted(buckets.items())),
        "transitions": transitions,
    }


def run_row(
    dates: Sequence[date],
    opens: np.ndarray,
    closes: np.ndarray,
    *,
    gross: float,
    vol_target: Optional[float] = None,
    vol_window: int = 20,
    vol_cap: float = 1.8,
    capital: float = DEFAULT_CAPITAL,
    split: date = DEFAULT_SPLIT,
    paths: int = 0,
    block: int = 21,
    seed: int = 20261206,
) -> Dict[str, object]:
    targets, ledger = gate_targets(
        dates, closes, gross=gross, vol_target=vol_target,
        vol_window=vol_window, vol_cap=vol_cap,
    )
    sim = simulate_single(dates, opens, closes, targets, capital=capital)
    equity = sim["equity"]
    oos_equity, oos_dates = oos_slice(equity, dates, split)
    row = {
        "full": metrics(equity, dates),
        "oos": metrics(oos_equity, oos_dates),
        "leverage": leverage_path(ledger),
        "margin_interest_full": round(float(sim["interest"].sum()), 2),
        "trading_cost_full": round(float(sim["costs"].sum()), 2),
        "traded_notional_full": round(float(sim["traded"].sum()), 2),
        "avg_gross_full": round(float(np.mean(sim["gross"])), 3),
        "median_gross_full": round(float(np.median(sim["gross"])), 3),
        "gross_p95_full": round(float(np.percentile(sim["gross"], 95)), 3),
        "max_gross_full": round(float(np.max(sim["gross"])), 3),
        "ruined": bool(sim["ruin_index"] is not None),
        "ruin_date": dates[sim["ruin_index"]].isoformat() if sim["ruin_index"] is not None else None,
        "days_gross_ge_3_33": int(np.count_nonzero(sim["gross"] >= 3.33)),
        "days_gross_ge_4_0": int(np.count_nonzero(sim["gross"] >= 4.0)),
        "ledger": ledger,
        "target_gross": gross if vol_target is None else vol_cap,
        "vol_target": vol_target,
    }
    oos_interest = 0.0
    oos_costs = 0.0
    for i, day in enumerate(dates):
        if day > split:
            oos_interest += float(sim["interest"][i])
            oos_costs += float(sim["costs"][i])
    row["margin_interest_oos"] = round(oos_interest, 2)
    row["trading_cost_oos"] = round(oos_costs, 2)
    if paths:
        first = 1
        while first < len(equity) and equity[first] == equity[0]:
            first += 1
        returns = equity[first:] / equity[first - 1:-1] - 1.0
        row["monte_carlo"] = block_bootstrap(
            returns, paths=paths, block=block, seed=seed
        )
    return row


def blend_curves(
    levered: np.ndarray, trend: np.ndarray, weight: float
) -> np.ndarray:
    return weight * (levered / levered[0]) + (1.0 - weight) * (trend / trend[0])


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=str(ROOT / "data" / "yahoo"))
    parser.add_argument("--output", default="")
    parser.add_argument("--capital", type=float, default=DEFAULT_CAPITAL)
    parser.add_argument("--paths", type=int, default=5000)
    parser.add_argument("--block", type=int, default=21)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--skip-mc", action="store_true")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    qqq = load_series("QQQ", data_dir)
    dates = qqq.dates
    qqq_open, qqq_close = align_to(dates, qqq)

    # The trend sleeve needs all 17 ETFs on the same QQQ calendar.
    etf_opens: Dict[str, np.ndarray] = {}
    etf_closes: Dict[str, np.ndarray] = {}
    for ticker in ETF_UNIVERSE:
        series = load_series(ticker, data_dir)
        opens, closes = align_to(dates, series)
        etf_opens[ticker] = opens
        etf_closes[ticker] = closes

    paths = 0 if args.skip_mc else args.paths
    mc_kwargs = {"paths": paths, "block": args.block, "seed": args.seed}

    results: Dict[str, object] = {
        "meta": {
            "data_dir": str(data_dir),
            "start": dates[0].isoformat(),
            "end": dates[-1].isoformat(),
            "sessions": len(dates),
            "oos_split": DEFAULT_SPLIT.isoformat(),
            "capital": args.capital,
            "margin_rate_pct": MARGIN_RATE * 100.0,
            "cash_rate_pct": CASH_RATE * 100.0,
            "cost_bps_one_way": COST_BPS,
            "mc_paths": paths,
            "mc_block_sessions": args.block,
            "mc_seed": args.seed,
            "tqqq_control": "UNAVAILABLE - no data/yahoo_v10 TQQQ snapshot in this checkout",
        },
        "rows": {},
    }

    rows: Dict[str, object] = results["rows"]  # type: ignore[assignment]

    rows["qqq_1.0x"] = run_row(
        dates, qqq_open, qqq_close, gross=1.0, capital=args.capital, **mc_kwargs
    )
    rows["qqq_1.6x"] = run_row(
        dates, qqq_open, qqq_close, gross=1.6, capital=args.capital, **mc_kwargs
    )
    rows["qqq_1.8x"] = run_row(
        dates, qqq_open, qqq_close, gross=1.8, capital=args.capital, **mc_kwargs
    )
    rows["qqq_1.8x_vol25"] = run_row(
        dates, qqq_open, qqq_close, gross=1.8, vol_target=0.25,
        vol_window=20, vol_cap=1.8, capital=args.capital, **mc_kwargs
    )
    rows["qqq_1.8x_vol30"] = run_row(
        dates, qqq_open, qqq_close, gross=1.8, vol_target=0.30,
        vol_window=20, vol_cap=1.8, capital=args.capital, **mc_kwargs
    )
    rows["qqq_2.2x"] = run_row(
        dates, qqq_open, qqq_close, gross=2.2, capital=args.capital, **mc_kwargs
    )
    rows["qqq_2.6x"] = run_row(
        dates, qqq_open, qqq_close, gross=2.6, capital=args.capital, **mc_kwargs
    )

    # Leverage ladder scan used only to map the requested CAGR rungs.
    scan: Dict[str, object] = {}
    for gross in (1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.4, 2.6, 2.8, 3.0, 3.2, 3.5, 4.0):
        scan[f"{gross:.1f}x"] = run_row(
            dates, qqq_open, qqq_close, gross=gross, capital=args.capital, **mc_kwargs
        )
    results["leverage_scan"] = scan

    # Above 4x the sleeve is no longer a viable margin book; these rows show the
    # collapse rather than pretending a higher rung exists.  No Monte Carlo:
    # once equity can go negative the daily-return bootstrap is meaningless.
    extended: Dict[str, object] = {}
    for gross in (4.5, 5.0, 6.0, 8.0):
        extended[f"{gross:.1f}x"] = run_row(
            dates, qqq_open, qqq_close, gross=gross, capital=args.capital, paths=0
        )
    results["extended_scan"] = extended

    trend = simulate_trend(dates, etf_opens, etf_closes, capital=args.capital)
    trend_equity = trend["equity"]
    results["trend_book"] = {
        "full": metrics(trend_equity, dates),
        "margin_interest_full": round(float(trend["interest"].sum()), 2),
        "trading_cost_full": round(float(trend["costs"].sum()), 2),
        "decisions": len(trend["decisions"]),
    }
    if paths:
        first = 1
        while first < len(trend_equity) and trend_equity[first] == trend_equity[0]:
            first += 1
        returns = trend_equity[first:] / trend_equity[first - 1:-1] - 1.0
        results["trend_book"]["monte_carlo"] = block_bootstrap(  # type: ignore[index]
            returns, paths=paths, block=args.block, seed=args.seed
        )

    # run_row does not return the raw curve; rebuild the 1.8x sleeve for the blend.
    levered_targets, _ = gate_targets(dates, qqq_close, gross=1.8)
    levered_sim = simulate_single(dates, qqq_open, qqq_close, levered_targets, capital=args.capital)
    levered_curve = levered_sim["equity"]

    for weight, label in ((0.5, "blend_50_50"), (0.7, "blend_70_30")):
        curve = blend_curves(levered_curve, trend_equity, weight) * args.capital
        oos_curve, oos_dates = oos_slice(curve, dates, DEFAULT_SPLIT)
        entry: Dict[str, object] = {
            "levered_weight": weight,
            "trend_weight": 1.0 - weight,
            "full": metrics(curve, dates),
            "oos": metrics(oos_curve, oos_dates),
            "margin_interest_full_attributed": round(
                float(levered_sim["interest"].sum()) * weight, 2
            ),
        }
        if paths:
            first = 1
            while first < len(curve) and curve[first] == curve[0]:
                first += 1
            returns = curve[first:] / curve[first - 1:-1] - 1.0
            entry["monte_carlo"] = block_bootstrap(
                returns, paths=paths, block=args.block, seed=args.seed
            )
        rows[label] = entry

    results["benchmark_qqq_bh"] = metrics(qqq_close, dates)

    text = json.dumps(results, indent=2, sort_keys=False)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
