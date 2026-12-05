#!/usr/bin/env python3
"""Risk-adjusted robust book (V11R) walk-forward and Monte Carlo runner."""

from __future__ import annotations

import argparse
import json
import math
import random
import sys

import numpy as np
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel
from trading.services.historical_simulator import (
    V11Bar,
    V11Series,
    load_yahoo_snapshot,
)

MONEY = Decimal("0.01")
TICK = Decimal("0.000001")
BUY = "BUY"
SELL = "SELL"

CONFIG: Dict[str, Any] = {
    "start": date(2010, 1, 4),
    "end": date(2026, 12, 2),
    "min_history": 252,
    "target_positions": 10,
    "selection_rank_buffer": 5,
    "selection_momentum_sessions": 200,
    "max_position_weight": 0.15,
    "max_sector_weight": 0.25,
    "base_gross": 1.00,
    "risk_cap": 0.0175,
    "selection_sessions": 21,
    "rebalance_band": 0.20,
    "min_dollar_volume": 1_000_000.0,
    "min_price": 1.0,
    "max_participation": Decimal("0.05"),
    "spy_vol_percentile": 0.80,
    "atr_window": 14,
    "atr_multiple": 2.5,
    "hard_stop_pct": 0.05,
    "slippage_bps": Decimal("5"),
    "drawdown_ladder": (
        (0.05, 1.00),
        (0.10, 0.75),
        (0.15, 0.50),
        (float("inf"), 0.25),
    ),
    "exclude": ("SPY",),
}

FOLDS = (
    (date(2010, 1, 4), date(2014, 12, 31), date(2015, 1, 1), date(2016, 12, 31)),
    (date(2010, 1, 4), date(2016, 12, 31), date(2017, 1, 1), date(2018, 12, 31)),
    (date(2010, 1, 4), date(2018, 12, 31), date(2019, 1, 1), date(2022, 12, 31)),
    (date(2010, 1, 4), date(2022, 12, 31), date(2023, 1, 1), date(2026, 12, 2)),
)


def _dec(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _price(value: Decimal) -> Decimal:
    return value.quantize(TICK, rounding=ROUND_HALF_UP)


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _drawdown_multiplier(drawdown: float) -> float:
    for threshold, multiplier in CONFIG["drawdown_ladder"]:
        if drawdown < float(threshold):
            return float(multiplier)
    return 0.25


@dataclass
class Position:
    ticker: str
    quantity: int
    entry_price: float
    entry_date: date
    peak_price: float
    atr_at_entry: float
    entry_fees: Decimal = Decimal("0.00")


@dataclass
class Pending:
    targets: Dict[str, float] = field(default_factory=dict)
    reasons: Dict[str, str] = field(default_factory=dict)


class RobustBook:
    def __init__(
        self,
        bars: Mapping[str, Sequence[V11Bar]],
        sectors: Mapping[str, str],
        *,
        initial_capital: Decimal = Decimal("250000"),
    ):
        self.series = {
            ticker: V11Series(ticker, values) for ticker, values in bars.items()
        }
        self.sectors = {str(k): str(v) for k, v in sectors.items()}
        self.spy = self.series["SPY"]
        self.sessions = list(self.spy.dates)
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.positions: Dict[str, Position] = {}
        self.costs = CostModel(price_tick=TICK)
        self.pending: Optional[Pending] = None
        self.equity_curve: List[Dict[str, Any]] = []
        self.trades: List[Dict[str, Any]] = []
        self.closed_trades: List[Dict[str, Any]] = []
        self.cost_totals = {
            "commission": Decimal("0.00"),
            "regulatory": Decimal("0.00"),
            "slippage": Decimal("0.00"),
            "explicit_slippage": Decimal("0.00"),
        }
        self.peak_equity = initial_capital
        self.selected: List[str] = []
        self.last_selection: Optional[int] = None
        self.targets: Dict[str, float] = {}
        self.active_multiplier = 1.0
        self._last_prices: Dict[str, float] = {}
        self.risk_cap_binds = 0
        self.sizing_events = 0
        self.risk_position_days = 0
        self.position_days = 0
        self.stop_exits = 0
        self.regime_exits = 0
        self.favorable_days = 0
        self.hostile_days = 0
        self.ladder_days: Dict[str, int] = {}
        self.max_gross_seen = 0.0
        self.entry_risk_samples: List[float] = []

    def _series_index(self, ticker: str, session: date) -> Optional[int]:
        series = self.series.get(ticker)
        if series is None:
            return None
        return series.position.get(session)

    def _mark(self, session: date, at_open: bool = False) -> None:
        for ticker, position in self.positions.items():
            index = self._series_index(ticker, session)
            if index is None:
                continue
            series = self.series[ticker]
            value = float(series.open[index] if at_open else series.close[index])
            if value > 0:
                self._last_prices[ticker] = value
                if not at_open and value > position.peak_price:
                    position.peak_price = value

    def _long_value(self) -> Decimal:
        total = Decimal("0.00")
        for ticker, position in self.positions.items():
            total += _dec(self._last_prices.get(ticker, position.entry_price)) * Decimal(
                position.quantity
            )
        return _money(total)

    def _equity(self) -> Decimal:
        return _money(self.cash + self._long_value())

    def _fill_price(
        self, reference: Decimal, *, is_buy: bool, quantity: int, adv: Decimal
    ) -> Decimal:
        base = self.costs.execution_price(
            reference, is_buy=is_buy, shares=quantity, adv_usd=adv
        )
        if base <= 0:
            return Decimal("0.00")
        extra = base * CONFIG["slippage_bps"] / Decimal("10000")
        price = base + extra if is_buy else base - extra
        return _price(max(TICK, price))

    def _execute(
        self,
        side: str,
        ticker: str,
        session: date,
        quantity: int,
        reference: Decimal,
        reason: str,
    ) -> int:
        quantity = int(quantity)
        if quantity <= 0:
            return 0
        index = self._series_index(ticker, session)
        if index is None or index <= 0:
            return 0
        series = self.series[ticker]
        if series.volume[index] <= 0:
            return 0
        cap_volume = int(series.volume[index - 1] * float(CONFIG["max_participation"]))
        quantity = min(quantity, cap_volume)
        if quantity <= 0:
            return 0
        position = self.positions.get(ticker)
        if side == SELL:
            if position is None:
                return 0
            quantity = min(quantity, position.quantity)
        reference = _dec(reference)
        adv_value = float(series.dollar_volume[max(0, index - 1)])
        if not math.isfinite(adv_value) or adv_value <= 0:
            adv_value = float(series.close[index]) * float(series.volume[index])
        adv = _dec(round(adv_value, 2))
        fill = self._fill_price(
            reference, is_buy=side == BUY, quantity=quantity, adv=adv
        )
        if fill <= 0:
            return 0
        notional = _money(fill * Decimal(quantity))
        commission = self.costs.commission(quantity)
        regulatory = (
            Decimal("0.00")
            if side == BUY
            else self.costs.regulatory_fees(shares=quantity, price=fill)
        )
        fees = commission + regulatory
        spread_slippage = _money(abs(fill - reference) * Decimal(quantity))
        explicit = _money(
            _dec(reference)
            * CONFIG["slippage_bps"]
            / Decimal("10000")
            * Decimal(quantity)
        )
        self.cost_totals["commission"] += commission
        self.cost_totals["regulatory"] += regulatory
        self.cost_totals["slippage"] += spread_slippage
        self.cost_totals["explicit_slippage"] += explicit

        if side == BUY:
            self.cash -= notional + fees
            if position is None:
                atr = float(series.atr14[index])
                if not math.isfinite(atr) or atr <= 0:
                    atr = float(fill) * 0.02
                self.positions[ticker] = Position(
                    ticker=ticker,
                    quantity=quantity,
                    entry_price=float(fill),
                    entry_date=session,
                    peak_price=float(fill),
                    atr_at_entry=max(0.0001, atr),
                    entry_fees=fees,
                )
            else:
                total = position.quantity + quantity
                position.entry_price = (
                    position.entry_price * position.quantity + float(fill) * quantity
                ) / total
                position.quantity = total
                position.entry_fees += fees
        else:
            assert position is not None
            self.cash += notional - fees
            allocated = (
                position.entry_fees * Decimal(quantity) / Decimal(position.quantity)
            )
            realized = (
                (fill - _dec(position.entry_price)) * Decimal(quantity)
                - allocated
                - fees
            )
            entry_notional = _dec(position.entry_price) * Decimal(quantity)
            position.entry_fees -= allocated
            self.closed_trades.append(
                {
                    "ticker": ticker,
                    "entry_date": position.entry_date,
                    "exit_date": session,
                    "sessions_held": (
                        series.position[session]
                        - series.position.get(position.entry_date, series.position[session])
                    ),
                    "quantity": quantity,
                    "entry_price": position.entry_price,
                    "exit_price": float(fill),
                    "entry_notional": float(entry_notional),
                    "pnl": float(_money(realized)),
                    "pnl_pct": float(realized / entry_notional)
                    if entry_notional > 0
                    else 0.0,
                    "reason": reason,
                }
            )
            position.quantity -= quantity
            if position.quantity <= 0:
                del self.positions[ticker]

        self.trades.append(
            {
                "date": session,
                "ticker": ticker,
                "side": side,
                "quantity": quantity,
                "reference_price": float(reference),
                "price": float(fill),
                "notional": float(notional),
                "fees": float(fees),
                "slippage": float(spread_slippage),
                "reason": reason,
            }
        )
        return quantity

    def _spy_regime(self, index: int) -> Tuple[bool, float, float]:
        spy = self.spy
        close = float(spy.close[index])
        sma200 = float(spy.sma200[index])
        vol20 = float(spy.vol20[index])
        if (
            not math.isfinite(sma200)
            or not math.isfinite(vol20)
            or sma200 <= 0
            or vol20 <= 0
        ):
            return False, 0.0, 0.0
        history = spy.vol20[: index + 1]
        history = history[np.isfinite(history)]
        if len(history) < int(CONFIG["min_history"]):
            return False, 0.0, 0.0
        percentile = float((history <= vol20).sum()) / float(len(history))
        favorable = close > sma200 and percentile <= float(CONFIG["spy_vol_percentile"])
        return favorable, percentile, vol20

    def _eligible(self, ticker: str, session: date) -> bool:
        index = self._series_index(ticker, session)
        if index is None or index < 200:
            return False
        series = self.series[ticker]
        close = float(series.close[index])
        vol20 = float(series.vol20[index])
        atr = float(series.atr14[index])
        dollar_volume = float(series.dollar_volume[index])
        return (
            math.isfinite(close)
            and math.isfinite(vol20)
            and math.isfinite(atr)
            and math.isfinite(dollar_volume)
            and close >= float(CONFIG["min_price"])
            and vol20 > 0.0
            and atr > 0.0
            and dollar_volume >= float(CONFIG["min_dollar_volume"])
        )

    def _rank(self, session: date) -> List[str]:
        window = int(CONFIG["selection_momentum_sessions"])
        rows: List[Tuple[float, str]] = []
        for ticker in self.series:
            if ticker in CONFIG["exclude"]:
                continue
            if not self._eligible(ticker, session):
                continue
            series = self.series[ticker]
            index = series.position[session]
            if index < window:
                continue
            momentum = float(series.close[index] / series.close[index - window] - 1.0)
            if math.isfinite(momentum):
                rows.append((momentum, ticker))
        rows.sort(key=lambda item: (-item[0], item[1]))
        cap = int(CONFIG["target_positions"])
        buffer = int(CONFIG["selection_rank_buffer"])
        order = {ticker: index for index, (_, ticker) in enumerate(rows)}
        chosen: List[str] = []
        seen: set[str] = set()
        if self.selected and buffer:
            for ticker in self.selected:
                if ticker in order and order[ticker] < cap + buffer and ticker not in seen:
                    chosen.append(ticker)
                    seen.add(ticker)
        for _, ticker in rows:
            if len(chosen) >= cap:
                break
            if ticker not in seen:
                chosen.append(ticker)
                seen.add(ticker)
        return chosen

    def _target_weights(
        self, session: date, selected: Sequence[str], gross: float
    ) -> Tuple[Dict[str, float], Dict[str, float]]:
        rows: List[Tuple[str, float, str]] = []
        for ticker in selected:
            index = self._series_index(ticker, session)
            if index is None:
                continue
            series = self.series[ticker]
            vol = float(series.vol20[index])
            if not math.isfinite(vol) or vol <= 0:
                continue
            rows.append((ticker, max(vol, 0.01), self.sectors.get(ticker, "Unknown")))
        if not rows or gross <= 0:
            return {}, {}
        inverse = [1.0 / vol for _, vol, _ in rows]
        total = sum(inverse)
        raw = {
            ticker: gross * value / total
            for (ticker, _, _), value in zip(rows, inverse)
        }
        vols = {ticker: vol for ticker, vol, _ in rows}
        weights: Dict[str, float] = {}
        for ticker, value in raw.items():
            self.sizing_events += 1
            risk_weight = float(CONFIG["risk_cap"]) / vols[ticker]
            capped = min(
                value, float(CONFIG["max_position_weight"]), risk_weight
            )
            if value > risk_weight + 1e-12:
                self.risk_cap_binds += 1
            if capped > 0:
                weights[ticker] = capped
        sector_totals: Dict[str, float] = {}
        for ticker, value in weights.items():
            sector = self.sectors.get(ticker, "Unknown")
            sector_totals[sector] = sector_totals.get(sector, 0.0) + value
        scale_by_sector: Dict[str, float] = {}
        for sector, total_value in sector_totals.items():
            cap = float(CONFIG["max_sector_weight"])
            scale_by_sector[sector] = min(1.0, cap / total_value) if total_value > 0 else 1.0
        weights = {
            ticker: value * scale_by_sector[self.sectors.get(ticker, "Unknown")]
            for ticker, value in weights.items()
        }
        return weights, vols

    def _reconcile(self, session: date, pending: Pending) -> None:
        self._mark(session, at_open=True)
        equity_open = self._equity()
        if equity_open <= 0:
            return
        targets = pending.targets
        open_prices: Dict[str, Decimal] = {}
        for ticker in set(self.positions) | set(targets):
            index = self._series_index(ticker, session)
            if index is None:
                continue
            price = float(self.series[ticker].open[index])
            if price > 0:
                open_prices[ticker] = _dec(price)

        for ticker in list(self.positions):
            position = self.positions[ticker]
            price = open_prices.get(ticker)
            if price is None:
                continue
            if ticker not in targets:
                reason = pending.reasons.get(ticker, "rebalance_exit")
                self._execute(SELL, ticker, session, position.quantity, price, reason)
                if reason in {"hard_stop", "trailing_atr_stop"}:
                    self.stop_exits += 1
                elif reason == "regime_exit":
                    self.regime_exits += 1
                continue
            weight = targets[ticker]
            want = int(weight * float(equity_open) / float(price))
            if want >= position.quantity:
                continue
            delta = position.quantity - want
            target_notional = max(weight * float(equity_open), 1.0)
            if (
                float(delta) * float(price)
                < float(CONFIG["rebalance_band"]) * target_notional
            ):
                continue
            reason = pending.reasons.get(ticker, "rebalance_trim")
            self._execute(SELL, ticker, session, delta, price, reason)

        for ticker in sorted(targets, key=lambda key: targets[key], reverse=True):
            price = open_prices.get(ticker)
            if price is None:
                continue
            weight = targets[ticker]
            position = self.positions.get(ticker)
            held = position.quantity if position is not None else 0
            buffer = 1.0 + float(
                self.costs.max_half_spread_bps + self.costs.impact_coefficient_bps
            ) / 10000.0 + float(CONFIG["slippage_bps"]) / 10000.0
            want = int(weight * float(equity_open) / (float(price) * buffer))
            if want <= held:
                continue
            delta = want - held
            target_notional = weight * float(equity_open)
            if (
                held > 0
                and float(delta) * float(price)
                < float(CONFIG["rebalance_band"]) * target_notional
            ):
                continue
            room = float(self.cash) * 0.997
            if room <= 0:
                continue
            quantity = min(delta, int(room / (float(price) * buffer)))
            if quantity <= 0:
                continue
            self._execute(
                BUY,
                ticker,
                session,
                quantity,
                price,
                "entry" if held == 0 else "rebalance_add",
            )

    def _decide(self, session: date, index: int, equity: Decimal) -> Pending:
        self._mark(session)
        drawdown = (
            float((self.peak_equity - equity) / self.peak_equity)
            if self.peak_equity > 0
            else 0.0
        )
        multiplier = _drawdown_multiplier(max(0.0, drawdown))
        key = f"{multiplier:.2f}"
        self.ladder_days[key] = self.ladder_days.get(key, 0) + 1

        favorable, _, _ = self._spy_regime(index)
        if favorable:
            self.favorable_days += 1
        else:
            self.hostile_days += 1

        exit_reasons: Dict[str, str] = {}
        if not favorable:
            for ticker in list(self.positions):
                exit_reasons[ticker] = "regime_exit"
            targets: Dict[str, float] = {}
            self.targets = {}
            self.selected = []
            self.last_selection = None
            self.active_multiplier = multiplier
        else:
            for ticker in list(self.positions):
                position = self.positions[ticker]
                ticker_index = self._series_index(ticker, session)
                if ticker_index is None:
                    continue
                series = self.series[ticker]
                close = float(series.close[ticker_index])
                atr = position.atr_at_entry
                hard_stop = position.entry_price * (1.0 - float(CONFIG["hard_stop_pct"]))
                atr_stop = position.peak_price - float(CONFIG["atr_multiple"]) * atr
                stop = max(hard_stop, atr_stop)
                if close <= stop + 1e-12:
                    reason = "hard_stop" if hard_stop >= atr_stop else "trailing_atr_stop"
                    exit_reasons[ticker] = reason
                    if ticker in self.selected:
                        self.selected.remove(ticker)

            cadence = int(CONFIG["selection_sessions"])
            selection_due = (
                self.last_selection is None or index - self.last_selection >= cadence
            )
            if selection_due:
                self.selected = self._rank(session)
                gross = float(CONFIG["base_gross"]) * multiplier
                self.targets, _ = self._target_weights(session, self.selected, gross)
                self.active_multiplier = multiplier
                self.last_selection = index
            elif (
                self.targets
                and abs(multiplier - self.active_multiplier) > 1e-12
                and self.active_multiplier > 0
            ):
                ratio = multiplier / self.active_multiplier
                self.targets = {
                    ticker: weight * ratio
                    for ticker, weight in self.targets.items()
                }
                self.active_multiplier = multiplier
            targets = {
                ticker: weight
                for ticker, weight in self.targets.items()
                if ticker not in exit_reasons
                and self._series_index(ticker, session) is not None
            }
            self.targets = dict(targets)

        for ticker in exit_reasons:
            targets.pop(ticker, None)
        return Pending(targets=targets, reasons=exit_reasons)

    def _record(self, session: date, equity: Decimal, decision: Optional[Pending]) -> None:
        long_value = self._long_value()
        gross = float(long_value / equity) if equity > 0 else 0.0
        self.max_gross_seen = max(self.max_gross_seen, gross)
        self.equity_curve.append(
            {
                "date": session,
                "equity": float(equity),
                "cash": float(_money(self.cash)),
                "long_value": float(long_value),
                "gross_leverage": gross,
                "positions": len(self.positions),
                "targets": len(decision.targets) if decision is not None else 0,
            }
        )

    def run(self, start: date, end: date) -> None:
        sessions = [day for day in self.sessions if start <= day <= end]
        for offset, session in enumerate(sessions):
            index = self.spy.position[session]
            self._mark(session, at_open=True)
            if self.pending is not None:
                self._reconcile(session, self.pending)
            self._mark(session)
            equity = self._equity()
            if equity > self.peak_equity:
                self.peak_equity = equity
            self._record(session, equity, self.pending)
            for ticker, position in self.positions.items():
                ticker_index = self._series_index(ticker, session)
                if ticker_index is None:
                    continue
                vol = float(self.series[ticker].vol20[ticker_index])
                if math.isfinite(vol) and equity > 0:
                    weight = (
                        float(_dec(self._last_prices[ticker]) * Decimal(position.quantity))
                        / float(equity)
                    )
                    self.position_days += 1
                    if weight * vol >= float(CONFIG["risk_cap"]) * 0.999:
                        self.risk_position_days += 1
            if offset < len(sessions) - 1:
                self.pending = self._decide(session, index, equity)


def _metrics(
    curve: Sequence[Mapping[str, Any]], start: date, end: date, initial: float
) -> Dict[str, Any]:
    rows = [row for row in curve if start <= row["date"] <= end]
    if not rows:
        return {}
    previous = [row for row in curve if row["date"] < start]
    base = float(previous[-1]["equity"]) if previous else float(initial)
    values = [base] + [float(row["equity"]) for row in rows]
    daily = [
        values[index] / values[index - 1] - 1.0
        for index in range(1, len(values))
        if values[index - 1] > 0
    ]
    years = max(len(rows), 1) / 252.0
    cagr = (values[-1] / values[0]) ** (1.0 / years) - 1.0 if values[0] > 0 else -1.0
    max_dd = _max_drawdown(values)
    downside = [value for value in daily if value < 0]
    mean = sum(daily) / len(daily) if daily else 0.0
    std = math.sqrt(sum((value - mean) ** 2 for value in daily) / len(daily)) if len(daily) > 2 else 0.0
    downside_std = math.sqrt(sum(value * value for value in downside) / len(downside)) if downside else 0.0
    sortino = mean / downside_std * math.sqrt(252.0) if downside_std > 0 else 0.0
    sharpe = mean / std * math.sqrt(252.0) if std > 0 else 0.0
    return {
        "start": rows[0]["date"].isoformat(),
        "end": rows[-1]["date"].isoformat(),
        "sessions": len(rows),
        "total_return_pct": round((values[-1] / values[0] - 1.0) * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(cagr / max_dd, 2) if max_dd > 0 else 0.0,
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "worst_day_pct": round(min(daily) * 100.0, 2) if daily else 0.0,
        "volatility_pct": round(std * math.sqrt(252.0) * 100.0, 2) if std > 0 else 0.0,
        "final_equity": round(values[-1], 2),
    }


def _max_drawdown(values: Sequence[float]) -> float:
    peak = values[0] if values else 0.0
    worst = 0.0
    for value in values:
        if value > peak:
            peak = value
        drawdown = (peak - value) / peak if peak > 0 else 0.0
        worst = max(worst, drawdown)
    return worst


def _monthly_returns(
    curve: Sequence[Mapping[str, Any]], start: date, end: date
) -> List[float]:
    rows = [row for row in curve if start <= row["date"] <= end]
    if not rows:
        return []
    previous = [row for row in curve if row["date"] < start]
    base = float(previous[-1]["equity"]) if previous else float(rows[0]["equity"])
    grouped: Dict[Tuple[int, int], float] = {}
    for row in rows:
        grouped[(row["date"].year, row["date"].month)] = float(row["equity"])
    returns: List[float] = []
    prior = base
    for key in sorted(grouped):
        value = grouped[key]
        if prior > 0:
            returns.append(value / prior - 1.0)
        prior = value
    return returns


def _percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = fraction * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _monte_carlo(monthly: Sequence[float], *, runs: int = 1000, seed: int = 11011) -> Dict[str, Any]:
    if not monthly:
        return {}
    rng = random.Random(seed)
    count = len(monthly)
    cagrs: List[float] = []
    drawdowns: List[float] = []
    finals: List[float] = []
    for _ in range(runs):
        sample = [monthly[rng.randrange(count)] for _ in range(count)]
        equity = [1.0]
        for value in sample:
            equity.append(equity[-1] * (1.0 + value))
        cagr = equity[-1] ** (12.0 / count) - 1.0 if equity[-1] > 0 else -1.0
        cagrs.append(cagr)
        drawdowns.append(_max_drawdown(equity))
        finals.append(equity[-1])
    return {
        "runs": runs,
        "seed": seed,
        "months": count,
        "median_cagr_pct": round(_percentile(cagrs, 0.50) * 100.0, 2),
        "p05_cagr_pct": round(_percentile(cagrs, 0.05) * 100.0, 2),
        "p95_cagr_pct": round(_percentile(cagrs, 0.95) * 100.0, 2),
        "median_max_drawdown_pct": round(_percentile(drawdowns, 0.50) * 100.0, 2),
        "p95_max_drawdown_pct": round(_percentile(drawdowns, 0.95) * 100.0, 2),
        "median_final_multiple": round(_percentile(finals, 0.50), 3),
    }


def _trade_stats(book: RobustBook) -> Dict[str, Any]:
    closed = book.closed_trades
    wins = [trade for trade in closed if trade["pnl"] > 0]
    losses = [trade for trade in closed if trade["pnl"] <= 0]
    gross_profit = sum(trade["pnl"] for trade in wins)
    gross_loss = abs(sum(trade["pnl"] for trade in losses))
    reasons: Dict[str, int] = {}
    for trade in closed:
        reasons[str(trade["reason"])] = reasons.get(str(trade["reason"]), 0) + 1
    traded = sum(abs(trade["notional"]) for trade in book.trades)
    years = max(len(book.equity_curve), 1) / 252.0
    avg_equity = (
        sum(float(row["equity"]) for row in book.equity_curve)
        / len(book.equity_curve)
        if book.equity_curve
        else float(book.initial_capital)
    )
    costs = {key: float(value) for key, value in book.cost_totals.items()}
    costs["spread_impact_slippage"] = float(
        book.cost_totals["slippage"] - book.cost_totals["explicit_slippage"]
    )
    total = (
        book.cost_totals["commission"]
        + book.cost_totals["regulatory"]
        + book.cost_totals["slippage"]
    )
    costs["total"] = float(total)
    costs["pct_of_initial"] = (
        float(total / book.initial_capital * Decimal("100"))
        if book.initial_capital > 0
        else 0.0
    )
    return {
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / len(closed), 1) if closed else 0.0,
        "profit_factor": round(
            gross_profit / gross_loss if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0),
            2,
        ),
        "avg_holding_sessions": round(
            sum(trade["sessions_held"] for trade in closed) / len(closed), 1
        )
        if closed
        else 0.0,
        "exit_reasons": dict(sorted(reasons.items())),
        "turnover_total": round(traded / avg_equity, 2) if avg_equity > 0 else 0.0,
        "turnover_annualized": round(traded / avg_equity / years, 2)
        if avg_equity > 0 and years > 0
        else 0.0,
        "executions": len(book.trades),
        "costs": {key: round(value, 2) for key, value in costs.items()},
        "max_gross_leverage": round(book.max_gross_seen, 4),
        "avg_gross_leverage": round(
            sum(float(row["gross_leverage"]) for row in book.equity_curve)
            / len(book.equity_curve),
            4,
        )
        if book.equity_curve
        else 0.0,
        "avg_names": round(
            sum(int(row["positions"]) for row in book.equity_curve)
            / len(book.equity_curve),
            2,
        )
        if book.equity_curve
        else 0.0,
    }


def run() -> Dict[str, Any]:
    snapshot = load_yahoo_snapshot(ROOT / "data" / "yahoo")
    book = RobustBook(snapshot.bars, snapshot.sectors)
    book.run(CONFIG["start"], CONFIG["end"])

    fold_rows = []
    for train_start, train_end, test_start, test_end in FOLDS:
        fold_rows.append(
            {
                "train_start": train_start.isoformat(),
                "train_end": train_end.isoformat(),
                "test_start": test_start.isoformat(),
                "test_end": test_end.isoformat(),
                "train": _metrics(
                    book.equity_curve,
                    train_start,
                    train_end,
                    float(book.initial_capital),
                ),
                "test": _metrics(
                    book.equity_curve,
                    test_start,
                    test_end,
                    float(book.initial_capital),
                ),
            }
        )

    aggregate = _metrics(
        book.equity_curve,
        FOLDS[0][2],
        FOLDS[-1][3],
        float(book.initial_capital),
    )
    full = _metrics(
        book.equity_curve,
        CONFIG["start"],
        CONFIG["end"],
        float(book.initial_capital),
    )
    monthly_oos = _monthly_returns(book.equity_curve, FOLDS[0][2], FOLDS[-1][3])
    monthly_full = _monthly_returns(book.equity_curve, CONFIG["start"], CONFIG["end"])
    diagnostics = {
        "risk_cap": float(CONFIG["risk_cap"]),
        "sizing_events": book.sizing_events,
        "risk_cap_binding_events": book.risk_cap_binds,
        "risk_cap_binding_frequency_pct": round(
            100.0 * book.risk_cap_binds / book.sizing_events, 2
        )
        if book.sizing_events
        else 0.0,
        "position_days": book.position_days,
        "risk_cap_position_days": book.risk_position_days,
        "risk_cap_position_day_frequency_pct": round(
            100.0 * book.risk_position_days / book.position_days, 2
        )
        if book.position_days
        else 0.0,
        "favorable_days": book.favorable_days,
        "hostile_days": book.hostile_days,
        "favorable_share_pct": round(
            100.0 * book.favorable_days / (book.favorable_days + book.hostile_days), 2
        )
        if book.favorable_days + book.hostile_days
        else 0.0,
        "drawdown_ladder_days": dict(sorted(book.ladder_days.items())),
        "stop_exits": book.stop_exits,
        "regime_exits": book.regime_exits,
    }
    payload = {
        "config": {
            key: (value.isoformat() if isinstance(value, date) else value)
            for key, value in CONFIG.items()
            if key != "exclude"
        }
        | {"exclude": list(CONFIG["exclude"])},
        "data": {
            "source": "data/yahoo",
            "tickers": sorted(snapshot.bars),
            "first_session": min(series[0].date for series in snapshot.bars.values() if series).isoformat(),
            "last_session": max(series[-1].date for series in snapshot.bars.values() if series).isoformat(),
            "cash_vehicle": "uninvested cash at 0% (BIL/SGOV absent)",
        },
        "folds": fold_rows,
        "aggregate_oos": aggregate,
        "full_period": full,
        "monte_carlo_oos": _monte_carlo(monthly_oos),
        "monte_carlo_full": _monte_carlo(monthly_full),
        "trades": _trade_stats(book),
        "diagnostics": diagnostics,
    }
    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="")
    args = parser.parse_args(argv)
    payload = run()
    text = json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
