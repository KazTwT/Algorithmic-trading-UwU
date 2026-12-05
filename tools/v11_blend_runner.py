#!/usr/bin/env python3
"""T-V11BLEND research runner: blend V10.1 and the V11-T trend book.

Real Yahoo ETF prices only.  Never trades, never touches credentials, never
edits V10.1.  The two sleeves are simulated independently at 1.0x gross with
the shared CostModel, then combined at a monthly cadence.

Sleeve A  V10.1       QQQ regime + 20-day vol ladder (TQQQ/QLD/QQQ/BIL)
Sleeve B  trend book  185-session absolute trend, top 8 of 17 ETFs, monthly

The blend itself is a return-space overlay: sleeve returns already include
their own trading costs, and the overlay charges a conservative 5 bp per unit
of sleeve turnover when it moves capital between sleeves.

Usage
-----
    python tools/v11_blend_runner.py
    python tools/v11_blend_runner.py --json /tmp/v11_blend.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel
from trading.services.historical_simulator import (
    V11_REAL_TICKERS,
    feed_from_snapshot,
    load_yahoo_bars,
    load_yahoo_snapshot,
)
from trading.services.v10_simulator import (
    V10Feed,
    V10SimConfig,
    V10Simulator,
    _d,
    _money,
    _price,
)

TRADING_DAYS = 252
MONEY = Decimal("0.01")
PRICE = Decimal("0.000001")
BLEND_COST_BPS = Decimal("0.0005")
START = date(2010, 1, 4)
SPLIT = date(2019, 1, 1)
END = date(2026, 12, 2)
CAPITAL = Decimal("250000")


def ensure_v10_data(
    directory: str = "data/yahoo_v10",
    tickers: Sequence[str] = ("TQQQ", "QLD", "BIL", "QQQ", "SPY"),
) -> None:
    """Download the V10.1 comparison cache only when the CSVs are absent."""
    import csv
    import json
    import time
    import urllib.request
    from datetime import datetime, timezone

    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    missing = [ticker for ticker in tickers if not (root / f"{ticker}.csv").exists()]
    if not missing:
        return
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
    start_epoch = 1262304000
    end_epoch = int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp())
    for ticker in missing:
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
            f"?period1={start_epoch}&period2={end_epoch}&interval=1d"
            "&events=div%2Csplit&includeAdjustedClose=true"
        )
        request = urllib.request.Request(url, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            raise RuntimeError(f"no Yahoo data returned for {ticker}")
        frame = result[0]
        stamps = frame.get("timestamp") or []
        quote = (frame.get("indicators", {}).get("quote") or [{}])[0]
        adjusted = (
            (frame.get("indicators", {}).get("adjclose") or [{}])[0] or {}
        ).get("adjclose") or []
        with (root / f"{ticker}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["date", "open", "high", "low", "close", "adjclose", "volume"]
            )
            for index, stamp in enumerate(stamps):
                day = datetime.fromtimestamp(stamp, tz=timezone.utc).strftime(
                    "%Y-%m-%d"
                )
                if day > "2026-12-02":
                    continue
                values = [
                    quote.get(key, [None] * len(stamps))[index]
                    for key in ("open", "high", "low", "close", "volume")
                ]
                adj = adjusted[index] if index < len(adjusted) else None
                if values[3] is None or adj is None:
                    continue
                writer.writerow([day, *values, adj])
        time.sleep(0.2)


def money(value) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def price(value) -> Decimal:
    return value.quantize(PRICE, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Sleeve B: 185-session trend, top 8, equal weight, monthly, cash when none
# ---------------------------------------------------------------------------


def run_trend_book(
    *,
    start: date = START,
    end: date = END,
    initial_capital: Decimal = CAPITAL,
    lookback: int = 185,
    top_n: int = 8,
) -> Dict[str, object]:
    snapshot = load_yahoo_snapshot("data/yahoo", tickers=V11_REAL_TICKERS)
    feed = feed_from_snapshot(snapshot)
    costs = CostModel(price_tick=Decimal("0.000001"))
    sessions = feed.sessions_between(start, end)
    if not sessions:
        raise ValueError("no trend sessions")

    cash = initial_capital
    positions: Dict[str, int] = {}
    last: Dict[str, Decimal] = {}
    peak = initial_capital
    curve: List[Dict[str, object]] = []
    trades: List[Dict[str, object]] = []
    cost_totals = {"regulatory": Decimal("0.00"), "slippage": Decimal("0.00")}
    pending: Optional[Dict[str, float]] = None

    def mark(session: date, at_open: bool = False) -> None:
        for ticker in positions:
            bar = feed.bar(ticker, session)
            if bar is None:
                continue
            px = bar.open if at_open and bar.open > 0 else bar.close
            if px and px > 0:
                last[ticker] = price(_d(px))

    def equity() -> Decimal:
        held = sum((last[t] * Decimal(q) for t, q in positions.items()), Decimal("0"))
        return money(cash + held)

    def execute(
        side: str, ticker: str, session: date, quantity: int, reference, reason: str
    ) -> int:
        nonlocal cash
        quantity = int(quantity)
        if quantity <= 0:
            return 0
        if side == "SELL":
            if ticker not in positions:
                return 0
            quantity = min(quantity, positions[ticker])
        bar = feed.bar(ticker, session)
        if bar is None or bar.volume <= 0:
            return 0
        cap_volume = feed.volume_before(ticker, session)
        if cap_volume <= 0:
            return 0
        quantity = min(quantity, int(costs.volume_cap(cap_volume, Decimal("0.05"))))
        if quantity <= 0:
            return 0
        reference = _d(reference)
        is_buy = side == "BUY"
        adv = _d(round(feed.adv_before(ticker, session), 2))
        fill = costs.execution_price(
            reference, is_buy=is_buy, shares=quantity, adv_usd=adv
        )
        if fill <= 0:
            return 0
        notional = money(fill * Decimal(quantity))
        regulatory = (
            Decimal("0.00")
            if is_buy
            else costs.regulatory_fees(shares=quantity, price=fill)
        )
        slippage = money(abs(fill - reference) * Decimal(quantity))
        cost_totals["regulatory"] += regulatory
        cost_totals["slippage"] += slippage
        if is_buy:
            cash -= notional + regulatory
            positions[ticker] = positions.get(ticker, 0) + quantity
        else:
            cash += notional - regulatory
            positions[ticker] = positions.get(ticker, 0) - quantity
            if positions[ticker] <= 0:
                del positions[ticker]
        last[ticker] = price(fill)
        trades.append(
            {
                "date": session,
                "ticker": ticker,
                "side": side,
                "quantity": quantity,
                "price": float(fill),
                "reason": reason,
            }
        )
        return quantity

    for index, session in enumerate(sessions):
        mark(session, at_open=True)
        if pending is not None:
            targets = pending
            equity_ref = float(equity())
            for ticker in list(positions):
                bar = feed.bar(ticker, session)
                if bar is None:
                    continue
                px = _d(bar.open)
                if px <= 0:
                    continue
                target = targets.get(ticker)
                if target is None:
                    execute("SELL", ticker, session, positions[ticker], px, "EXIT")
                    continue
                want = int(target * equity_ref / float(px))
                if want < positions[ticker]:
                    execute(
                        "SELL", ticker, session, positions[ticker] - want, px, "TRIM"
                    )
            for ticker, weight in sorted(targets.items(), key=lambda kv: -kv[1]):
                bar = feed.bar(ticker, session)
                if bar is None:
                    continue
                px = _d(bar.open)
                if px <= 0:
                    continue
                want = int(weight * equity_ref / float(px))
                held = positions.get(ticker, 0)
                if want <= held:
                    continue
                price_bound = (
                    1.0
                    + 0.0035
                    + float(costs.price_tick) / float(px)
                )
                held_value = sum(
                    (last[t] * Decimal(q) for t, q in positions.items()), Decimal("0")
                )
                room = min(
                    float(equity_ref) * 0.997 - float(held_value),
                    float(cash) * 0.997,
                )
                quantity = min(
                    want - held, int(room / (float(px) * price_bound))
                )
                if quantity > 0:
                    execute(
                        "BUY",
                        ticker,
                        session,
                        quantity,
                        px,
                        "ENTRY" if held == 0 else "ADD",
                    )
            pending = None

        mark(session)
        current = equity()
        if current > peak:
            peak = current
        drawdown = max(Decimal("0.00"), (peak - current) / peak) if peak > 0 else Decimal("0.00")
        curve.append(
            {
                "date": session,
                "equity": float(current),
                "drawdown": float(drawdown),
                "positions": len(positions),
            }
        )

        is_month_end = index == len(sessions) - 1 or sessions[index + 1].month != session.month
        if is_month_end and index < len(sessions) - 1:
            ranked: List[Tuple[float, str]] = []
            for ticker in V11_REAL_TICKERS:
                series = feed.series.get(ticker)
                idx = series.position.get(session) if series is not None else None
                if idx is None or idx < lookback:
                    continue
                membership = feed.membership.get(ticker)
                if membership is not None and not membership.contains(session):
                    continue
                close = float(series.close[idx])
                base = float(series.close[idx - lookback])
                if base <= 0:
                    continue
                momentum = close / base - 1.0
                if momentum > 0:
                    ranked.append((momentum, ticker))
            ranked.sort(key=lambda item: (-item[0], item[1]))
            chosen = [ticker for _, ticker in ranked[:top_n]]
            pending = (
                {ticker: 1.0 / len(chosen) for ticker in chosen} if chosen else {}
            )

    return {
        "curve": curve,
        "trades": trades,
        "costs": {key: float(value) for key, value in cost_totals.items()},
    }


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _drawdown(values: Sequence[float]) -> float:
    peak = values[0] if values else 0.0
    maximum = 0.0
    for value in values:
        if value > peak:
            peak = value
        if peak > 0:
            maximum = max(maximum, (peak - value) / peak)
    return maximum


def _daily_returns(values: Sequence[float]) -> List[float]:
    return [
        values[i] / values[i - 1] - 1.0
        for i in range(1, len(values))
        if values[i - 1] > 0
    ]


def metrics(curve: Sequence[Mapping[str, object]]) -> Dict[str, float]:
    values = [float(row["equity"]) for row in curve]
    initial, final = values[0], values[-1]
    years = max(len(values) - 1, 1) / TRADING_DAYS
    cagr = (final / initial) ** (1.0 / years) - 1.0 if initial > 0 and final > 0 else -1.0
    daily = _daily_returns(values)
    if len(daily) > 2:
        mean = sum(daily) / len(daily)
        std = math.sqrt(sum((value - mean) ** 2 for value in daily) / len(daily))
        sharpe = mean / std * math.sqrt(TRADING_DAYS) if std > 0 else 0.0
    else:
        sharpe = 0.0
    return {
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sharpe, 2),
        "max_drawdown_pct": round(_drawdown(values) * 100.0, 2),
        "final_equity": round(final, 2),
        "years": round(years, 2),
    }


def calendar_returns(curve: Sequence[Mapping[str, object]]) -> Dict[int, float]:
    """Calendar-year returns from a daily equity curve."""
    rows = list(curve)
    result: Dict[int, float] = {}
    if not rows:
        return result
    year = int(str(rows[0]["date"])[:4])
    start_value = float(rows[0]["equity"])
    last_value = start_value
    for row in rows:
        current_year = int(str(row["date"])[:4])
        if current_year != year:
            result[year] = last_value / start_value - 1.0
            year = current_year
            start_value = last_value
        last_value = float(row["equity"])
    result[year] = last_value / start_value - 1.0
    return result


def monthly_returns(curve: Sequence[Mapping[str, object]]) -> Dict[Tuple[int, int], float]:
    rows = list(curve)
    result: Dict[Tuple[int, int], float] = {}
    if not rows:
        return result
    key = (int(str(rows[0]["date"])[0:4]), int(str(rows[0]["date"])[5:7]))
    start_value = float(rows[0]["equity"])
    last_value = start_value
    for row in rows:
        raw = str(row["date"])
        current = (int(raw[0:4]), int(raw[5:7]))
        if current != key:
            result[key] = last_value / start_value - 1.0
            key = current
            start_value = last_value
        last_value = float(row["equity"])
    result[key] = last_value / start_value - 1.0
    return result


def correlation(left: Mapping, right: Mapping) -> float:
    keys = sorted(set(left) & set(right))
    if len(keys) < 3:
        return 0.0
    xs = [left[key] for key in keys]
    ys = [right[key] for key in keys]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return 0.0
    return cov / math.sqrt(vx * vy)


def slice_curve(curve: Sequence[Mapping[str, object]], start: date, end: date):
    return [row for row in curve if start <= row["date"] <= end]


# ---------------------------------------------------------------------------
# Blend engine
# ---------------------------------------------------------------------------


@dataclass
class SleeveSeries:
    dates: List[date]
    values: List[float]
    returns: List[float]
    returns_by_date: Dict[date, float]
    value_by_date: Dict[date, float]
    running_peak: List[float]
    running_drawdown: List[float]


def build_series(curve: Sequence[Mapping[str, object]]) -> SleeveSeries:
    dates = [row["date"] for row in curve]
    values = [float(row["equity"]) for row in curve]
    returns = [0.0] + _daily_returns(values)
    peak = values[0]
    peaks: List[float] = []
    drawdowns: List[float] = []
    for value in values:
        if value > peak:
            peak = value
        peaks.append(peak)
        drawdowns.append((peak - value) / peak if peak > 0 else 0.0)
    return SleeveSeries(
        dates=dates,
        values=values,
        returns=returns,
        returns_by_date=dict(zip(dates, returns)),
        value_by_date=dict(zip(dates, values)),
        running_peak=peaks,
        running_drawdown=drawdowns,
    )


def trailing_vol(series: SleeveSeries, index: int, window: int = 63) -> Optional[float]:
    if index < window:
        return None
    sample = series.returns[index - window + 1 : index + 1]
    if len(sample) < 2:
        return None
    mean = sum(sample) / len(sample)
    variance = sum((value - mean) ** 2 for value in sample) / len(sample)
    if variance <= 0:
        return None
    return math.sqrt(variance) * math.sqrt(TRADING_DAYS)


def atr(values: Sequence[float], index: int, window: int = 14) -> Optional[float]:
    if index < window:
        return None
    ranges = []
    for i in range(index - window + 1, index + 1):
        ranges.append(abs(values[i] - values[i - 1]))
    if not ranges:
        return None
    return sum(ranges) / len(ranges)


def fixed_weight_rule(weight_a: float):
    def rule(index, series_a, series_b, state):
        return weight_a, 1.0 - weight_a

    return rule


def risk_parity_rule(index, series_a, series_b, state):
    vol_a = trailing_vol(series_a, index, 63)
    vol_b = trailing_vol(series_b, index, 63)
    if not vol_a or not vol_b or vol_a <= 0 or vol_b <= 0:
        return 0.5, 0.5
    raw_a = (1.0 / vol_a) / (1.0 / vol_a + 1.0 / vol_b)
    weight_a = min(0.8, max(0.2, raw_a))
    return weight_a, 1.0 - weight_a


def drawdown_aware_rule(index, series_a, series_b, state):
    drawdown = series_a.running_drawdown[index]
    in_dip = state.get("dd_dip", False)
    if not in_dip and drawdown < 0.15:
        in_dip = True
    elif in_dip and drawdown > 0.10:
        in_dip = False
    state["dd_dip"] = in_dip
    weight_a = 0.70 if in_dip else 0.50
    return weight_a, 1.0 - weight_a


def blend(
    series_a: SleeveSeries,
    series_b: SleeveSeries,
    *,
    rule,
    start: date = START,
    end: date = END,
    cost_bps: Decimal = BLEND_COST_BPS,
) -> Dict[str, object]:
    """Blend two daily sleeve curves at a monthly cadence."""
    dates = [day for day in series_a.dates if start <= day <= end]
    if not dates:
        raise ValueError("no common blend dates")
    if dates != [day for day in series_b.dates if start <= day <= end]:
        raise ValueError("sleeve calendars differ")
    index_by_date = {day: i for i, day in enumerate(dates)}

    equity = float(CAPITAL)
    weights = (0.5, 0.5)
    state: Dict[str, object] = {}
    curve: List[Dict[str, object]] = []
    rebalances = 0
    total_cost = 0.0

    prev_date: Optional[date] = None
    for position, day in enumerate(dates):
        if prev_date is not None:
            global_a = series_a.dates.index(day)
            global_b = series_b.dates.index(day)
            ret_a = series_a.returns[global_a]
            ret_b = series_b.returns[global_b]
            equity *= 1.0 + weights[0] * ret_a + weights[1] * ret_b

        # drift the weights with the sleeves
        if prev_date is not None:
            global_a = series_a.dates.index(day)
            global_b = series_b.dates.index(day)
            ret_a = series_a.returns[global_a]
            ret_b = series_b.returns[global_b]
            value_a = weights[0] * (1.0 + ret_a)
            value_b = weights[1] * (1.0 + ret_b)
            denom = value_a + value_b
            weights = (
                (value_a / denom, value_b / denom)
                if denom > 0
                else weights
            )

        # stop overrides and monthly rebalance are evaluated at the close
        global_a = series_a.dates.index(day)
        global_b = series_b.dates.index(day)
        is_month_end = (
            position == len(dates) - 1 or dates[position + 1].month != day.month
        )
        target = None
        if is_month_end:
            if getattr(rule, "_needs_current", False):
                target_a, target_b = rule(
                    global_a,
                    series_a,
                    series_b,
                    state,
                    current=weights,
                    day=day,
                )
            else:
                target_a, target_b = rule(global_a, series_a, series_b, state)
            target = (max(0.0, target_a), max(0.0, target_b))
        if target is not None:
            turnover = abs(target[0] - weights[0]) + abs(target[1] - weights[1])
            cost = equity * float(cost_bps) * turnover
            equity -= cost
            total_cost += cost
            weights = target
            rebalances += 1
            if abs(turnover) > 1e-9:
                pass

        peak = max([float(row["equity"]) for row in curve] + [equity])
        drawdown = (peak - equity) / peak if peak > 0 else 0.0
        curve.append(
            {
                "date": day,
                "equity": equity,
                "drawdown": drawdown,
                "weight_a": weights[0],
                "weight_b": weights[1],
            }
        )
        prev_date = day

    return {
        "curve": curve,
        "rebalances": rebalances,
        "rebalance_cost": round(total_cost, 2),
    }


def v6_rule(index, series_a, series_b, state, *, current, day, base_a=0.5, base_b=0.5):
    """Monthly V6 overlay on the two sleeves.

    Base 50/50.  A sleeve that is +10% and again +20% over its entry gets a
    25% position add, funded by the other sleeve so gross never exceeds 1.0.
    At +8% the sleeve's stop ratchets to breakeven.  A month-end close below
    breakeven or below peak - 2.5 x ATR(14) exits that sleeve to cash.  A
    stopped sleeve re-enters at a later month-end only when its own 20-session
    return is positive.
    """
    def update(tag, series, global_index):
        key = f"v6_{tag}"
        active = state.get(key, True)
        entry = state.get(f"{key}_entry", series.values[global_index])
        stage = int(state.get(f"{key}_stage", 0))
        peak = max(state.get(f"{key}_peak", entry), series.values[global_index])
        state[f"{key}_peak"] = peak
        value = series.values[global_index]
        ret = value / entry - 1.0 if entry > 0 else 0.0
        armed = bool(state.get(f"{key}_armed", False)) or ret >= 0.08
        state[f"{key}_armed"] = armed
        atr_value = atr(series.values, global_index, 14)

        if not active:
            twenty = (
                value / series.values[global_index - 20] - 1.0
                if global_index >= 20
                else 0.0
            )
            if twenty > 0:
                state[key] = True
                state[f"{key}_entry"] = value
                state[f"{key}_peak"] = value
                state[f"{key}_stage"] = 0
                state[f"{key}_armed"] = False
                return {
                    "action": "reenter",
                    "target": base_a if tag == "a" else base_b,
                }
            return {"action": "cash", "target": 0.0}

        if armed and ret <= 0.0:
            state[key] = False
            state[f"{key}_stage"] = 0
            state[f"{key}_armed"] = False
            return {"action": "stop", "target": 0.0}
        if atr_value is not None and value <= peak - 2.5 * atr_value:
            state[key] = False
            state[f"{key}_stage"] = 0
            state[f"{key}_armed"] = False
            return {"action": "stop", "target": 0.0}

        if stage == 0 and ret >= 0.10:
            state[f"{key}_stage"] = 1
            return {"action": "add", "target": None}
        if stage == 1 and ret >= 0.20:
            state[f"{key}_stage"] = 2
            return {"action": "add", "target": None}
        return {"action": "hold", "target": None}

    weight_a, weight_b = current
    action_a = update("a", series_a, index)
    action_b = update("b", series_b, index)
    target_a, target_b = weight_a, weight_b

    # stops and cash first
    if action_a["action"] in {"stop", "cash"}:
        target_a = 0.0
    if action_b["action"] in {"stop", "cash"}:
        target_b = 0.0

    # re-entries use cash first, then trim the other sleeve down to its base
    for tag, action in (("a", action_a), ("b", action_b)):
        if action["action"] != "reenter":
            continue
        need = float(action["target"])
        if tag == "a":
            cash = max(0.0, 1.0 - target_a - target_b)
            take = min(need, cash)
            target_a += take
            remaining = need - take
            if remaining > 0 and target_b > base_b:
                trim = min(remaining, target_b - base_b)
                target_b -= trim
                target_a += trim
        else:
            cash = max(0.0, 1.0 - target_a - target_b)
            take = min(need, cash)
            target_b += take
            remaining = need - take
            if remaining > 0 and target_a > base_a:
                trim = min(remaining, target_a - base_a)
                target_a -= trim
                target_b += trim

    # pyramiding: add 25% of the sleeve's current weight, funded by the other
    for tag, action in (("a", action_a), ("b", action_b)):
        if action["action"] != "add":
            continue
        if tag == "a":
            add = target_a * 0.25
            take = min(add, target_b)
            target_a += take
            target_b -= take
        else:
            add = target_b * 0.25
            take = min(add, target_a)
            target_b += take
            target_a -= take

    total = target_a + target_b
    if total > 1.0:
        target_a /= total
        target_b /= total
    return max(0.0, target_a), max(0.0, target_b)


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------


def evaluate(name: str, result, series_a, series_b, *, start=START, end=END):
    curve = result["curve"]
    sliced = slice_curve(curve, start, end)
    m = metrics(sliced)
    yearly = calendar_returns(sliced)
    monthly_full = monthly_returns(curve)
    monthly_oos = monthly_returns(sliced)
    corr_full = correlation(monthly_returns(series_a_curve(series_a)), monthly_returns(series_b_curve(series_b)))
    return {
        "name": name,
        "metrics": m,
        "yearly": {str(year): round(value * 100.0, 2) for year, value in yearly.items()},
        "corr_full": round(corr_full, 3),
    }


def series_a_curve(series: SleeveSeries):
    return [{"date": day, "equity": value} for day, value in zip(series.dates, series.values)]


def yearly_table(curve, start=START, end=END):
    sliced = slice_curve(curve, start, end)
    return {
        year: round(value * 100.0, 2)
        for year, value in calendar_returns(sliced).items()
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    print("Running V10.1 sleeve ...", flush=True)
    ensure_v10_data()
    v10_bars = load_yahoo_bars("data/yahoo_v10", ["QQQ", "TQQQ", "QLD", "BIL", "SPY"])
    v10_feed = V10Feed(v10_bars)
    v10_result = V10Simulator(
        v10_feed, V10SimConfig(start=START, end=END, initial_capital=CAPITAL)
    ).run(START, END)
    v10_curve = v10_result.equity_curve

    print("Running trend sleeve ...", flush=True)
    trend_result = run_trend_book()
    trend_curve = trend_result["curve"]

    series_a = build_series(v10_curve)
    series_b = build_series(trend_curve)

    print("Blending ...", flush=True)
    variants = {}
    for weight_a in (0.3, 0.5, 0.7):
        key = f"fixed_{int(weight_a*100)}_{int((1-weight_a)*100)}"
        variants[key] = blend(series_a, series_b, rule=fixed_weight_rule(weight_a))
    variants["risk_parity"] = blend(series_a, series_b, rule=risk_parity_rule)
    variants["drawdown_aware"] = blend(series_a, series_b, rule=drawdown_aware_rule)

    # V6 compounding/stops are evaluated at the monthly blend rebalance.
    def make_v6(base_a, base_b):
        def wrapper(index, series_a_, series_b_, state, *, current, day):
            return v6_rule(
                index,
                series_a_,
                series_b_,
                state,
                current=current,
                day=day,
                base_a=base_a,
                base_b=base_b,
            )

        wrapper._needs_current = True  # type: ignore[attr-defined]
        return wrapper

    for label, base_a in (("30_70", 0.3), ("50_50", 0.5), ("70_30", 0.7)):
        variants[f"v6_on_{label}"] = blend(
            series_a, series_b, rule=make_v6(base_a, 1.0 - base_a)
        )

    # Leverage frontier on the best 1.0x blend by OOS Sharpe (computed below).
    def oos_metrics(result):
        sliced = [dict(row) for row in slice_curve(result["curve"], SPLIT, END)]
        base = float(sliced[0]["equity"])
        for row in sliced:
            row["equity"] = float(row["equity"]) / base * float(CAPITAL)
        return metrics(sliced)

    def lever(result, gross):
        nav = float(CAPITAL)
        rows = result["curve"]
        out = []
        margin_interest = 0.0
        margin_history: List[Tuple[date, float]] = []
        daily_margin = 0.075 / TRADING_DAYS
        for i, row in enumerate(rows):
            if i == 0:
                out.append(dict(row, equity=nav))
                margin_history.append((row["date"], 0.0))
                continue
            ret = float(row["equity"]) / float(rows[i - 1]["equity"]) - 1.0
            # gross exposure above 1x is borrowed; margin interest on the
            # borrowed part is charged daily on the prior equity.
            borrowed = max(0.0, gross - 1.0) * nav
            interest = borrowed * daily_margin
            margin_interest += interest
            nav = nav * (1.0 + gross * ret) - interest
            out.append(dict(row, equity=nav))
            margin_history.append((row["date"], interest))
        return {
            "curve": out,
            "margin_interest": margin_interest,
            "margin_history": margin_history,
        }

    ranked = sorted(
        variants.items(),
        key=lambda kv: oos_metrics(kv[1])["sharpe"],
        reverse=True,
    )
    best_name, best_result = ranked[0]
    leverage = {}
    for gross in (1.0, 1.25, 1.5):
        leverage[f"{gross:.2f}x"] = lever(best_result, gross)

    payload = {
        "v10_full": metrics(v10_curve),
        "v10_oos": metrics(slice_curve(v10_curve, SPLIT, END)),
        "trend_full": metrics(trend_curve),
        "trend_oos": metrics(slice_curve(trend_curve, SPLIT, END)),
        "v10_yearly": yearly_table(v10_curve),
        "trend_yearly": yearly_table(trend_curve),
        "variants": {},
        "leverage": {},
        "best": best_name,
    }
    for key, result in variants.items():
        curves_for_eval = result
        payload["variants"][key] = {
            "full": metrics(result["curve"]),
            "oos": metrics(slice_curve(result["curve"], SPLIT, END)),
            "first_half": metrics(slice_curve(result["curve"], SPLIT, date(2022, 12, 31))),
            "second_half": metrics(slice_curve(result["curve"], date(2023, 1, 1), END)),
            "yearly": yearly_table(result["curve"]),
            "oos_yearly": yearly_table(result["curve"], SPLIT, END),
            "rebalance_cost": result.get("rebalance_cost", 0.0),
            "avg_gross": round(
                sum(float(row["weight_a"]) + float(row["weight_b"]) for row in result["curve"])
                / len(result["curve"]),
                3,
            ),
            "min_gross": round(
                min(float(row["weight_a"]) + float(row["weight_b"]) for row in result["curve"]),
                3,
            ),
        }
    for key, result in leverage.items():
        payload["leverage"][key] = {
            "full": metrics(result["curve"]),
            "oos": metrics(slice_curve(result["curve"], SPLIT, END)),
            "first_half": metrics(slice_curve(result["curve"], SPLIT, date(2022, 12, 31))),
            "second_half": metrics(slice_curve(result["curve"], date(2023, 1, 1), END)),
            "yearly": yearly_table(result["curve"]),
            "margin_interest_full": round(result.get("margin_interest", 0.0), 2),
            "margin_interest_oos": round(
                sum(
                    value
                    for day, value in result.get("margin_history", [])
                    if day >= SPLIT
                ),
                2,
            ),
        }

    # correlations of monthly returns for the sleeves
    monthly_a = monthly_returns(v10_curve)
    monthly_b = monthly_returns(trend_curve)
    monthly_a_oos = monthly_returns(slice_curve(v10_curve, SPLIT, END))
    monthly_b_oos = monthly_returns(slice_curve(trend_curve, SPLIT, END))
    payload["correlation_full"] = round(correlation(monthly_a, monthly_b), 3)
    payload["correlation_oos"] = round(correlation(monthly_a_oos, monthly_b_oos), 3)

    if args.json:
        Path(args.json).write_text(json.dumps(payload, indent=2, default=str))
    print(json.dumps(payload, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
