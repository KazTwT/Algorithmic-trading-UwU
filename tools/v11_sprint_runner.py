#!/usr/bin/env python3
"""T-V11SPRINT: one deterministic ETF-family test bench.

This runner is deliberately separate from the production V11 strategy and from
the V10.1 live path.  It only reads the pinned ``data/yahoo`` CSVs, applies one
simple family rule at a time, and charges the shared
:class:`trading.services.execution_costs.CostModel`.  A signal formed on
session ``N``'s close is filled at session ``N+1``'s open.

The families are intentionally plain, pre-declared rules -- not tuned grids.
Run it with::

    python tools/v11_sprint_runner.py --output /tmp/v11_sprint.json

It never trades, never downloads data and never touches credentials.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel  # noqa: E402
from trading.services.historical_simulator import (  # noqa: E402
    V11Bar,
    V11Series,
    _yearly_metrics,
    compute_metrics,
    load_yahoo_snapshot,
)

START = date(2010, 1, 4)
SPLIT = date(2019, 1, 1)
END = date(2026, 12, 2)
CAPITAL = Decimal("250000")
TRADING_DAYS = 252
BUY = "BUY"
SELL = "SELL"

ALL_ETFS = (
    "SPY",
    "QQQ",
    "IWM",
    "EFA",
    "TLT",
    "GLD",
    "XLE",
    "XLF",
    "XLK",
    "XLV",
    "XLI",
    "XLP",
    "XLU",
    "XLB",
    "XLRE",
    "XLY",
    "XLC",
)
SECTOR_ETFS = (
    "XLE",
    "XLF",
    "XLK",
    "XLV",
    "XLI",
    "XLP",
    "XLU",
    "XLB",
    "XLRE",
    "XLY",
    "XLC",
)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _d(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass
class Dataset:
    series: Dict[str, V11Series]
    sessions: List[date]
    costs: CostModel = field(default_factory=CostModel)

    def index(self, ticker: str, session: date) -> Optional[int]:
        series = self.series.get(ticker)
        if series is None:
            return None
        return series.position.get(session)

    def price(self, ticker: str, session: date) -> Optional[float]:
        index = self.index(ticker, session)
        if index is None:
            return None
        value = float(self.series[ticker].close[index])
        return value if value > 0 else None

    def value(self, ticker: str, session: date, field_name: str) -> Optional[float]:
        index = self.index(ticker, session)
        if index is None:
            return None
        series = self.series[ticker]
        if field_name == "ret_12_1":
            value = series.returns_12_1[index]
        elif field_name.startswith("ret_"):
            window = int(field_name.split("_", 1)[1])
            value = series.returns.get(window, np.array([np.nan]))[index]
        else:
            value = getattr(series, field_name)[index]
        if not _finite(value):
            return None
        return float(value)


class Strategy:
    name = "base"
    stop_pct: Optional[float] = None
    hard_stop = False

    def __init__(self, data: Dataset, sessions: Sequence[date]):
        self.data = data
        self.sessions = list(sessions)
        self.state: Dict[str, Any] = {}

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        return {}

    def on_stop(self, session: date, ticker: str) -> None:
        return None


def _inverse_vol(data: Dataset, session: date, tickers: Iterable[str]) -> Dict[str, float]:
    raw: Dict[str, float] = {}
    for ticker in tickers:
        vol = data.value(ticker, session, "vol63")
        if vol is None or vol <= 0:
            continue
        raw[ticker] = 1.0 / vol
    total = sum(raw.values())
    if total <= 0:
        return {}
    return {ticker: value / total for ticker, value in raw.items()}


def _month_end(session: date, next_session: Optional[date]) -> bool:
    return next_session is None or (next_session.year, next_session.month) != (
        session.year,
        session.month,
    )


class CrossSectionalMomentum(Strategy):
    """Family 1: 12-minus-1 rank, top five positive names, monthly, inverse vol."""

    name = "cross_sectional_12_1"

    def __init__(self, data: Dataset, sessions: Sequence[date], *, top: int = 5):
        super().__init__(data, sessions)
        self.top = top
        self.weights: Dict[str, float] = {}
        self.last_select: Optional[Tuple[int, int]] = None

    def _select(self, session: date) -> None:
        ranked: List[Tuple[float, str]] = []
        for ticker in ALL_ETFS:
            moment = self.data.value(ticker, session, "ret_12_1")
            if moment is None:
                continue
            if self.data.price(ticker, session) is None:
                continue
            ranked.append((moment, ticker))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        chosen = [ticker for moment, ticker in ranked[: self.top] if moment > 0]
        self.weights = _inverse_vol(self.data, session, chosen)

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        key = (session.year, session.month)
        if self.last_select is None or _month_end(session, next_session):
            if self.last_select != key:
                self._select(session)
                self.last_select = key
        return dict(self.weights)


class DualMomentum(Strategy):
    """Family 3: absolute 12-1 > 0 AND relative top three, monthly, equal weight."""

    name = "dual_momentum"

    def __init__(self, data: Dataset, sessions: Sequence[date], *, top: int = 3):
        super().__init__(data, sessions)
        self.top = top
        self.weights: Dict[str, float] = {}
        self.last_select: Optional[Tuple[int, int]] = None

    def _select(self, session: date) -> None:
        ranked: List[Tuple[float, str]] = []
        for ticker in ALL_ETFS:
            moment = self.data.value(ticker, session, "ret_12_1")
            if moment is None or moment <= 0:
                continue
            if self.data.price(ticker, session) is None:
                continue
            ranked.append((moment, ticker))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        chosen = [ticker for _, ticker in ranked[: self.top]]
        self.weights = {ticker: 1.0 / len(chosen) for ticker in chosen} if chosen else {}

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        key = (session.year, session.month)
        if self.last_select is None or _month_end(session, next_session):
            if self.last_select != key:
                self._select(session)
                self.last_select = key
        return dict(self.weights)


class ShortTermReversal(Strategy):
    """Family 2: worst five-day performers above SMA200, four-session hold."""

    name = "short_term_reversal"
    stop_pct = 0.05
    hard_stop = True

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        lookback: int = 5,
        hold: int = 4,
        top: int = 3,
    ):
        super().__init__(data, sessions)
        self.lookback = lookback
        self.hold = hold
        self.top = top
        self.calls = 0
        self.last_select_call: Optional[int] = None
        self.weights: Dict[str, float] = {}
        self.blocked: set[str] = set()

    def _select(self, session: date) -> None:
        ranked: List[Tuple[float, str]] = []
        for ticker in ALL_ETFS:
            close = self.data.price(ticker, session)
            sma200 = self.data.value(ticker, session, "sma200")
            ret = self.data.value(ticker, session, f"ret_{self.lookback}")
            if close is None or sma200 is None or ret is None:
                continue
            if close <= sma200 or ret >= 0:
                continue
            if ticker in self.blocked:
                continue
            ranked.append((ret, ticker))
        ranked.sort(key=lambda item: (item[0], item[1]))
        chosen = [ticker for _, ticker in ranked[: self.top]]
        self.weights = {ticker: 1.0 / len(chosen) for ticker in chosen} if chosen else {}

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        due = self.last_select_call is None or (self.calls - self.last_select_call) >= self.hold
        if due:
            self.blocked = set()
            self._select(session)
            self.last_select_call = self.calls
        self.calls += 1
        return dict(self.weights)

    def on_stop(self, session: date, ticker: str) -> None:
        self.blocked.add(ticker)
        self.weights.pop(ticker, None)
        total = sum(self.weights.values())
        if total > 0:
            self.weights = {t: w / total for t, w in self.weights.items()}


class SectorRotation(Strategy):
    """Family 4: top three 63-session sectors, monthly, cash below SPY SMA200."""

    name = "sector_rotation"

    def __init__(self, data: Dataset, sessions: Sequence[date], *, top: int = 3):
        super().__init__(data, sessions)
        self.top = top
        self.weights: Dict[str, float] = {}
        self.last_select: Optional[Tuple[int, int]] = None

    def _select(self, session: date) -> None:
        spy_close = self.data.price("SPY", session)
        spy_sma = self.data.value("SPY", session, "sma200")
        if spy_close is None or spy_sma is None or spy_close <= spy_sma:
            self.weights = {}
            return
        ranked: List[Tuple[float, str]] = []
        for ticker in SECTOR_ETFS:
            moment = self.data.value(ticker, session, "ret_63")
            if moment is None or self.data.price(ticker, session) is None:
                continue
            ranked.append((moment, ticker))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        chosen = [ticker for _, ticker in ranked[: self.top]]
        self.weights = {ticker: 1.0 / len(chosen) for ticker in chosen} if chosen else {}

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        key = (session.year, session.month)
        if self.last_select is None or _month_end(session, next_session):
            if self.last_select != key:
                self._select(session)
                self.last_select = key
        return dict(self.weights)


class RiskParity(Strategy):
    """Family 5: inverse-vol SPY/TLT/GLD, monthly; optional SMA200 filter."""

    name = "risk_parity"

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        trend_filter: bool = False,
        assets: Sequence[str] = ("SPY", "TLT", "GLD"),
    ):
        super().__init__(data, sessions)
        self.trend_filter = trend_filter
        self.assets = tuple(assets)
        self.weights: Dict[str, float] = {}
        self.last_select: Optional[Tuple[int, int]] = None

    def _select(self, session: date) -> None:
        chosen: List[str] = []
        for ticker in self.assets:
            close = self.data.price(ticker, session)
            if close is None:
                continue
            if self.trend_filter:
                sma200 = self.data.value(ticker, session, "sma200")
                if sma200 is None or close <= sma200:
                    continue
            chosen.append(ticker)
        self.weights = _inverse_vol(self.data, session, chosen)

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        key = (session.year, session.month)
        if self.last_select is None or _month_end(session, next_session):
            if self.last_select != key:
                self._select(session)
                self.last_select = key
        return dict(self.weights)


class PairsStatArb(Strategy):
    """Family 6: z-score pairs, dollar-neutral, exit at z=0.

    The requested GLD/SLV pair cannot be formed because SLV is not in the
    pinned ETF snapshot.  The two available, economically related pairs are
    used instead: SPY/QQQ and XLE/XLB.
    """

    name = "pairs_stat_arb"

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        pairs: Sequence[Tuple[str, str]] = (("SPY", "QQQ"), ("XLE", "XLB")),
        lookback: int = 60,
        entry_z: float = 2.0,
        exit_z: float = 0.0,
    ):
        super().__init__(data, sessions)
        self.pairs = tuple(pairs)
        self.lookback = lookback
        self.entry_z = entry_z
        self.exit_z = exit_z
        self.positions: Dict[Tuple[str, str], int] = {}

    def _zscore(self, pair: Tuple[str, str], session: date) -> Optional[float]:
        left, right = pair
        series_left = self.data.series.get(left)
        series_right = self.data.series.get(right)
        if series_left is None or series_right is None:
            return None
        index = series_left.position.get(session)
        if index is None or index < self.lookback:
            return None
        spreads: List[float] = []
        for offset in range(self.lookback + 1):
            day = series_left.dates[index - offset]
            left_index = series_left.position.get(day)
            right_index = series_right.position.get(day)
            if left_index is None or right_index is None:
                return None
            left_price = float(series_left.close[left_index])
            right_price = float(series_right.close[right_index])
            if left_price <= 0 or right_price <= 0:
                return None
            spreads.append(math.log(left_price / right_price))
        window = np.array(spreads, dtype=float)
        mean = float(window.mean())
        std = float(window.std(ddof=1))
        if std <= 0:
            return None
        return (spreads[0] - mean) / std

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        active: List[Tuple[str, str, int]] = []
        for pair in self.pairs:
            z = self._zscore(pair, session)
            if z is None:
                continue
            current = self.positions.get(pair, 0)
            if current == 0:
                if z >= self.entry_z:
                    current = -1
                elif z <= -self.entry_z:
                    current = 1
            else:
                if (current > 0 and z >= -self.exit_z) or (
                    current < 0 and z <= self.exit_z
                ):
                    current = 0
            self.positions[pair] = current
            if current != 0:
                active.append((pair[0], pair[1], current))
        if not active:
            return {}
        budget = 0.5 / len(active)
        weights: Dict[str, float] = {}
        for left, right, sign in active:
            weights[left] = weights.get(left, 0.0) + sign * budget
            weights[right] = weights.get(right, 0.0) - sign * budget
        return weights


class FastSlowTrend(Strategy):
    """Family 7: 6m and 12m votes, full size only when both are positive."""

    name = "fast_slow_trend"

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        universe: Sequence[str] = ALL_ETFS,
    ):
        super().__init__(data, sessions)
        self.universe = tuple(universe)
        self.weights: Dict[str, float] = {}
        self.last_select: Optional[Tuple[int, int]] = None

    def _select(self, session: date) -> None:
        base = 1.0 / len(self.universe)
        weights: Dict[str, float] = {}
        for ticker in self.universe:
            fast = self.data.value(ticker, session, "ret_126")
            slow = self.data.value(ticker, session, "ret_252")
            if fast is None or slow is None:
                continue
            if fast > 0 and slow > 0:
                weights[ticker] = base
            elif fast > 0 or slow > 0:
                weights[ticker] = base * 0.5
        self.weights = weights

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        key = (session.year, session.month)
        if self.last_select is None or _month_end(session, next_session):
            if self.last_select != key:
                self._select(session)
                self.last_select = key
        return dict(self.weights)


class TurnOfMonth(Strategy):
    """Family 8: long SPY only in the first three and last two sessions of a month."""

    name = "turn_of_month"

    def _month_positions(self) -> Dict[date, Tuple[int, int]]:
        months: Dict[Tuple[int, int], List[date]] = {}
        for session in self.data.sessions:
            months.setdefault((session.year, session.month), []).append(session)
        out: Dict[date, Tuple[int, int]] = {}
        for days in months.values():
            for index, session in enumerate(days):
                out[session] = (index, len(days))
        return out

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        if "positions" not in self.state:
            self.state["positions"] = self._month_positions()
        positions = self.state["positions"]
        if next_session is None:
            return {}
        index, length = positions.get(next_session, (0, 0))
        if index < 3 or index >= length - 2:
            return {"SPY": 1.0}
        return {}


class CrashProtectedTrend(Strategy):
    """Family 9: family-7 trend book plus a fixed inverse-vol TLT/GLD sleeve."""

    name = "crash_protected_trend"

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        sleeve_fraction: float = 0.30,
    ):
        super().__init__(data, sessions)
        self.trend = FastSlowTrend(data, sessions)
        self.sleeve_fraction = sleeve_fraction
        self.last_sleeve: Optional[Tuple[int, int]] = None
        self.sleeve: Dict[str, float] = {}

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        trend_weights = self.trend.target(session, next_session)
        key = (session.year, session.month)
        if self.last_sleeve is None or _month_end(session, next_session):
            if self.last_sleeve != key:
                sleeve = _inverse_vol(self.data, session, ("TLT", "GLD"))
                self.sleeve = {
                    ticker: weight * self.sleeve_fraction
                    for ticker, weight in sleeve.items()
                }
                self.last_sleeve = key
        combined: Dict[str, float] = {}
        for ticker, weight in trend_weights.items():
            combined[ticker] = combined.get(ticker, 0.0) + weight * (
                1.0 - self.sleeve_fraction
            )
        for ticker, weight in self.sleeve.items():
            combined[ticker] = combined.get(ticker, 0.0) + weight
        return combined


class VolTargeted(Strategy):
    """Family 10 wrapper: scale a base family to an ex-ante volatility target."""

    def __init__(
        self,
        data: Dataset,
        sessions: Sequence[date],
        *,
        base: Strategy,
        target_vol: float,
        max_leverage: float,
    ):
        super().__init__(data, sessions)
        self.base = base
        self.target_vol = target_vol
        self.max_leverage = max_leverage
        self.last_base: Optional[Dict[str, float]] = None
        self.last_scaled: Dict[str, float] = {}
        self.last_scale_month: Optional[Tuple[int, int]] = None

    def on_stop(self, session: date, ticker: str) -> None:
        self.base.on_stop(session, ticker)

    @property
    def stop_pct(self) -> Optional[float]:
        return self.base.stop_pct

    @property
    def hard_stop(self) -> bool:
        return self.base.hard_stop

    def _forecast_vol(self, session: date, weights: Mapping[str, float]) -> Optional[float]:
        tickers = [ticker for ticker, weight in weights.items() if abs(weight) > 0]
        if not tickers:
            return None
        spy = self.data.series.get("SPY")
        if spy is None:
            return None
        index = spy.position.get(session)
        if index is None or index < 64:
            return None
        dates = spy.dates[index - 63 : index + 1]
        columns: List[np.ndarray] = []
        for ticker in tickers:
            series = self.data.series.get(ticker)
            if series is None:
                return None
            values: List[float] = []
            for day in dates:
                ticker_index = series.position.get(day)
                if ticker_index is None or ticker_index <= 0:
                    return None
                previous = float(series.close[ticker_index - 1])
                current = float(series.close[ticker_index])
                if previous <= 0 or current <= 0:
                    return None
                values.append(math.log(current / previous))
            columns.append(np.array(values, dtype=float))
        matrix = np.column_stack(columns)
        if matrix.shape[0] < 3:
            return None
        vector = np.array([weights[ticker] for ticker in tickers], dtype=float)
        if matrix.shape[1] == 1:
            variance = float(np.var(matrix[:, 0], ddof=1)) * TRADING_DAYS
        else:
            covariance = np.cov(matrix, rowvar=False)
            variance = float(vector @ covariance @ vector) * TRADING_DAYS
        if variance <= 0:
            return None
        return math.sqrt(variance)

    def target(self, session: date, next_session: Optional[date]) -> Dict[str, float]:
        base_weights = self.base.target(session, next_session)
        month_key = (session.year, session.month)
        changed = base_weights != self.last_base
        due = self.last_scale_month != month_key or _month_end(session, next_session)
        if not changed and not due:
            return dict(self.last_scaled)
        self.last_base = dict(base_weights)
        if not base_weights:
            self.last_scaled = {}
            self.last_scale_month = month_key
            return {}
        forecast = self._forecast_vol(session, base_weights)
        if forecast is None or forecast <= 0:
            scale = 1.0
        else:
            scale = min(self.max_leverage, max(0.0, self.target_vol / forecast))
        self.last_scaled = {
            ticker: weight * scale for ticker, weight in base_weights.items()
        }
        self.last_scale_month = month_key
        return dict(self.last_scaled)


@dataclass
class RunResult:
    metrics: Dict[str, Any]
    yearly: Dict[str, Any]
    costs: Dict[str, Any]
    curve: List[Dict[str, Any]]
    trades: List[Dict[str, Any]]
    strategy: str


class Simulator:
    def __init__(
        self,
        data: Dataset,
        strategy: Strategy,
        *,
        initial: Decimal = CAPITAL,
        max_gross: float = 1.0,
        band: float = 0.20,
        min_trade_pct: float = 0.005,
        max_participation: float = 0.05,
    ):
        self.data = data
        self.strategy = strategy
        self.initial = initial
        self.max_gross = max_gross
        self.band = band
        self.min_trade_pct = min_trade_pct
        self.max_participation = max_participation
        self.cash = initial
        self.positions: Dict[str, int] = {}
        self.entry: Dict[str, Dict[str, Any]] = {}
        self.trades: List[Dict[str, Any]] = []
        self.closed: List[Dict[str, Any]] = []
        self.curve: List[Dict[str, Any]] = []
        self.cost_totals = {
            "commission": Decimal("0.00"),
            "regulatory": Decimal("0.00"),
            "slippage": Decimal("0.00"),
            "margin_interest": Decimal("0.00"),
            "borrow": Decimal("0.00"),
        }
        self._last_session: Optional[date] = None
        self._last_target: Optional[Dict[str, float]] = None
        self._session_index = 0
        self.max_gross_seen = 0.0

    def _open_price(self, ticker: str, session: date) -> Optional[float]:
        index = self.data.index(ticker, session)
        if index is None:
            return None
        value = float(self.data.series[ticker].open[index])
        return value if value > 0 else None

    def _close_price(self, ticker: str, session: date) -> Optional[float]:
        return self.data.price(ticker, session)

    def _equity(self, session: date, *, at_open: bool) -> Decimal:
        total = self.cash
        for ticker, quantity in self.positions.items():
            if quantity == 0:
                continue
            price = (
                self._open_price(ticker, session)
                if at_open
                else self._close_price(ticker, session)
            )
            if price is None:
                continue
            total += _d(price) * Decimal(quantity)
        return total.quantize(Decimal("0.01"))

    def _gross_value(self, session: date, *, at_open: bool) -> Decimal:
        total = Decimal("0.00")
        for ticker, quantity in self.positions.items():
            if quantity == 0:
                continue
            price = (
                self._open_price(ticker, session)
                if at_open
                else self._close_price(ticker, session)
            )
            if price is None:
                continue
            total += abs(_d(price) * Decimal(quantity))
        return total

    def _accrue_carry(self, session: date, *, at_open: bool) -> None:
        if self._last_session is not None:
            days = max(1, (session - self._last_session).days)
            if self.cash < 0:
                interest = self.data.costs.margin_interest(-self.cash, days)
                if interest > 0:
                    self.cash -= interest
                    self.cost_totals["margin_interest"] += interest
            short_notional = Decimal("0.00")
            for ticker, quantity in self.positions.items():
                if quantity >= 0:
                    continue
                price = (
                    self._open_price(ticker, session)
                    if at_open
                    else self._close_price(ticker, session)
                )
                if price is not None:
                    short_notional += _d(price) * Decimal(-quantity)
            if short_notional > 0:
                borrow = self.data.costs.borrow_fee(short_notional, days)
                if borrow > 0:
                    self.cash -= borrow
                    self.cost_totals["borrow"] += borrow
        self._last_session = session

    def _volume_before(self, ticker: str, session: date) -> int:
        index = self.data.index(ticker, session)
        if index is None or index <= 0:
            return 0
        return int(self.data.series[ticker].volume[index - 1])

    def _adv_before(self, ticker: str, session: date) -> Decimal:
        index = self.data.index(ticker, session)
        if index is None:
            return Decimal("0.00")
        series = self.data.series[ticker]
        value = float(series.dollar_volume[max(0, index - 1)])
        if not _finite(value) or value <= 0:
            value = float(series.close[index]) * float(series.volume[index])
        return _d(round(value, 2))

    def _execute(self, ticker: str, session: date, delta: int, reason: str) -> None:
        if delta == 0:
            return
        price = self._open_price(ticker, session)
        if price is None:
            return
        volume = self._volume_before(ticker, session)
        if volume <= 0:
            return
        cap = self.data.costs.volume_cap(volume, _d(self.max_participation))
        quantity = min(abs(delta), cap)
        if quantity <= 0:
            return
        side = BUY if delta > 0 else SELL
        reference = _d(price)
        fill = self.data.costs.execution_price(
            reference,
            is_buy=side == BUY,
            shares=quantity,
            adv_usd=self._adv_before(ticker, session),
        )
        if fill <= 0:
            return
        signed_quantity = quantity if side == BUY else -quantity
        notional = (fill * Decimal(quantity)).quantize(Decimal("0.01"))
        commission = self.data.costs.commission(quantity)
        regulatory = (
            Decimal("0.00")
            if side == BUY
            else self.data.costs.regulatory_fees(shares=quantity, price=fill)
        )
        fees = commission + regulatory
        slippage = (abs(fill - reference) * Decimal(quantity)).quantize(
            Decimal("0.01")
        )
        self.cost_totals["commission"] += commission
        self.cost_totals["regulatory"] += regulatory
        self.cost_totals["slippage"] += slippage

        if side == BUY:
            self.cash -= notional + fees
        else:
            self.cash += notional - fees

        previous = self.positions.get(ticker, 0)
        new_quantity = previous + signed_quantity
        self._update_entry(ticker, previous, signed_quantity, fill, session, fees, reason)
        if new_quantity == 0:
            self.positions.pop(ticker, None)
        else:
            self.positions[ticker] = new_quantity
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
                "slippage": float(slippage),
                "reason": reason,
            }
        )

    def _update_entry(
        self,
        ticker: str,
        previous: int,
        delta: int,
        fill: Decimal,
        session: date,
        fees: Decimal,
        reason: str,
    ) -> None:
        if delta == 0:
            return
        entry = self.entry.get(ticker)
        if previous == 0 or entry is None or (previous > 0) == (delta > 0):
            if entry is None or previous == 0:
                self.entry[ticker] = {
                    "entry_price": fill,
                    "entry_date": session,
                    "entry_session": self._session_index,
                    "entry_fees": fees,
                    "quantity": abs(delta),
                    "side": "LONG" if delta > 0 else "SHORT",
                }
            else:
                total = abs(previous) + abs(delta)
                entry["entry_price"] = (
                    entry["entry_price"] * Decimal(abs(previous)) + fill * Decimal(abs(delta))
                ) / Decimal(total)
                entry["entry_fees"] += fees
                entry["quantity"] = total
            return
        closing = min(abs(previous), abs(delta))
        if closing <= 0:
            return
        allocated = entry["entry_fees"] * Decimal(closing) / Decimal(max(1, entry["quantity"]))
        if entry["side"] == "LONG":
            realized = (
                (fill - entry["entry_price"]) * Decimal(closing) - allocated - fees
            )
        else:
            realized = (
                (entry["entry_price"] - fill) * Decimal(closing) - allocated - fees
            )
        notional = entry["entry_price"] * Decimal(closing)
        self.closed.append(
            {
                "ticker": ticker,
                "side": entry["side"],
                "entry_date": entry["entry_date"],
                "exit_date": session,
                "sessions_held": self._session_index - entry["entry_session"],
                "quantity": closing,
                "entry_price": float(entry["entry_price"]),
                "exit_price": float(fill),
                "entry_notional": float(notional),
                "pnl": float(realized.quantize(Decimal("0.01"))),
                "pnl_pct": float(realized / notional) if notional > 0 else 0.0,
                "reason": reason,
            }
        )
        entry["entry_fees"] -= allocated
        entry["quantity"] -= closing
        if previous > 0:
            remaining = delta + previous if delta < -previous else 0
        else:
            remaining = delta + previous if delta > -previous else 0
        if entry["quantity"] <= 0:
            self.entry.pop(ticker, None)
        if remaining != 0:
            self._update_entry(ticker, 0, remaining, fill, session, fees - allocated, reason)

    def _apply_target(self, session: date, target: Mapping[str, float]) -> None:
        equity = self._equity(session, at_open=True)
        if equity <= 0:
            return
        gross = sum(abs(weight) for weight in target.values())
        if gross > self.max_gross and gross > 0:
            target = {
                ticker: weight * self.max_gross / gross
                for ticker, weight in target.items()
            }
        changed = dict(target) != self._last_target
        self._last_target = dict(target)
        current_equity = self._equity(session, at_open=True)
        current_gross = self._gross_value(session, at_open=True)
        over_cap = (
            current_equity > 0
            and float(current_gross) > self.max_gross * float(current_equity) * 1.01
        )
        desired: Dict[str, int] = {}
        for ticker, weight in target.items():
            if abs(weight) < 1e-9:
                continue
            price = self._open_price(ticker, session)
            if price is None:
                continue
            quantity = int(round(weight * float(equity) / price))
            if quantity != 0:
                desired[ticker] = quantity
        tickers = set(self.positions) | set(desired)
        deltas: List[Tuple[str, int, str]] = []
        band = 0.0 if (changed or over_cap) else self.band
        min_trade = self.min_trade_pct * float(equity)
        for ticker in tickers:
            current = self.positions.get(ticker, 0)
            want = desired.get(ticker, 0)
            delta = want - current
            if delta == 0:
                continue
            price = self._open_price(ticker, session)
            if price is None:
                continue
            reference_notional = max(
                abs(current) * price, abs(want) * price
            )
            if (
                want != 0
                and current != 0
                and band > 0
                and abs(delta) * price < band * reference_notional
            ):
                continue
            if current == 0 and abs(delta) * price < min_trade:
                continue
            reason = "ENTRY" if current == 0 else ("EXIT" if want == 0 else "REBALANCE")
            deltas.append((ticker, delta, reason))

        sells = [item for item in deltas if item[1] < 0]
        buys = [item for item in deltas if item[1] > 0]

        # Selling a long or opening a short both add cash.  Opening a short is
        # the only sell-side action that raises gross, but the target has
        # already been normalised to the gross cap, so the full set is applied.
        for ticker, delta, reason in sorted(sells, key=lambda item: item[0]):
            self._execute(ticker, session, delta, reason)

        # Covering a short reduces gross, so it must run before the room check;
        # otherwise the still-open short falsely consumes the whole budget.
        covers = [
            item for item in buys if self.positions.get(item[0], 0) < 0
        ]
        opens = [
            item for item in buys if self.positions.get(item[0], 0) >= 0
        ]
        for ticker, delta, reason in sorted(covers, key=lambda item: item[0]):
            self._execute(ticker, session, delta, reason)

        equity = self._equity(session, at_open=True)
        gross_after = self._gross_value(session, at_open=True)
        if equity <= 0:
            return
        room = max(0.0, self.max_gross * float(equity) - float(gross_after))
        if self.max_gross <= 1.0 + 1e-12:
            room = min(room, max(0.0, float(self.cash)) * 0.999)
        opens.sort(key=lambda item: item[0])
        for ticker, delta, reason in opens:
            price = self._open_price(ticker, session)
            if price is None or price <= 0:
                continue
            cost = abs(delta) * price
            if cost > room:
                delta = int(abs(delta) * (room / cost)) if cost > 0 else 0
                if delta <= 0:
                    continue
                cost = abs(delta) * price
            self._execute(ticker, session, delta, reason)
            room = max(0.0, room - cost)

    def _check_stops(self, session: date) -> None:
        if self.strategy.stop_pct is None:
            return
        stop = self.strategy.stop_pct
        for ticker, quantity in list(self.positions.items()):
            if quantity <= 0:
                continue
            entry = self.entry.get(ticker)
            price = self._close_price(ticker, session)
            if entry is None or price is None or entry["entry_price"] <= 0:
                continue
            pnl = price / float(entry["entry_price"]) - 1.0
            if pnl <= -stop:
                self.strategy.on_stop(session, ticker)

    def run(self, start: date, end: date) -> RunResult:
        sessions = [day for day in self.data.sessions if start <= day <= end]
        if not sessions:
            raise ValueError("no sessions in window")
        pending: Optional[Dict[str, float]] = None
        for index, session in enumerate(sessions):
            self._session_index = index
            if pending is not None:
                self._apply_target(session, pending)
                pending = None
            self._accrue_carry(session, at_open=False)
            self._check_stops(session)
            equity = self._equity(session, at_open=False)
            gross = self._gross_value(session, at_open=False)
            gross_leverage = float(gross / equity) if equity > 0 else 0.0
            self.max_gross_seen = max(self.max_gross_seen, gross_leverage)
            self.curve.append(
                {
                    "date": session,
                    "equity": float(equity),
                    "cash": float(self.cash),
                    "long_value": float(gross),
                    "gross_leverage": gross_leverage,
                    "positions": sum(1 for q in self.positions.values() if q != 0),
                    "holding": ",".join(sorted(self.positions)),
                }
            )
            next_session = sessions[index + 1] if index + 1 < len(sessions) else None
            pending = self.strategy.target(session, next_session)

        final = self._equity(sessions[-1], at_open=False)
        metrics = compute_metrics(
            self.curve, self.closed, self.trades, float(self.initial), float(final)
        )
        total_cost = sum(self.cost_totals.values())
        costs = {key: float(value) for key, value in self.cost_totals.items()}
        costs["total"] = float(total_cost)
        costs["pct_of_initial"] = (
            float(total_cost / self.initial * Decimal("100")) if self.initial > 0 else 0.0
        )
        return RunResult(
            metrics=metrics,
            yearly=_yearly_metrics(self.curve),
            costs=costs,
            curve=self.curve,
            trades=self.trades,
            strategy=self.strategy.name,
        )


def _worst_year(yearly: Mapping[str, Any]) -> Tuple[Optional[str], Optional[float]]:
    if not yearly:
        return None, None
    year, row = min(yearly.items(), key=lambda item: float(item[1]["return_pct"]))
    return year, float(row["return_pct"])


def _summary(run: RunResult) -> Dict[str, Any]:
    metrics = run.metrics
    year, worst = _worst_year(run.yearly)
    return {
        "cagr_pct": float(metrics["cagr_pct"]),
        "sharpe": float(metrics["sharpe"]),
        "max_drawdown_pct": float(metrics["max_drawdown_pct"]),
        "worst_year": year,
        "worst_year_pct": worst,
        "turnover_total": float(metrics["turnover_total"]),
        "turnover_annualized": float(metrics["turnover_annualized"]),
        "cost_total": float(run.costs["total"]),
        "cost_pct_of_initial": float(run.costs["pct_of_initial"]),
        "max_gross_leverage": float(metrics["max_gross_leverage"]),
        "avg_gross_leverage": float(metrics["avg_gross_leverage"]),
        "final_equity": float(metrics["final_equity"]),
        "yearly": run.yearly,
    }


def _run_family(
    data: Dataset,
    strategy_factory,
    *,
    max_gross: float = 1.0,
) -> Dict[str, Any]:
    in_sessions = [day for day in data.sessions if START <= day < SPLIT]
    out_sessions = [day for day in data.sessions if SPLIT <= day <= END]
    in_sample = Simulator(
        data, strategy_factory(data, in_sessions), max_gross=max_gross
    ).run(START, SPLIT.replace(day=SPLIT.day - 1) if SPLIT.day > 1 else SPLIT)
    out_sample = Simulator(
        data, strategy_factory(data, out_sessions), max_gross=max_gross
    ).run(SPLIT, END)
    return {
        "in_sample": _summary(in_sample),
        "out_of_sample": _summary(out_sample),
        "in_sample_curve": in_sample.curve,
        "out_sample_curve": out_sample.curve,
        "trades": {"in_sample": len(in_sample.trades), "out_of_sample": len(out_sample.trades)},
    }


def load_data(data_dir: Path) -> Dataset:
    snapshot = load_yahoo_snapshot(data_dir)
    series = {
        ticker: V11Series(ticker, bars)
        for ticker, bars in snapshot.bars.items()
        if bars
    }
    sessions = [bar.date for bar in snapshot.bars["SPY"]]
    return Dataset(series=series, sessions=sessions)


def _verdict(row: Mapping[str, Any]) -> Tuple[str, bool]:
    ins = row["in_sample"]
    oos = row["out_of_sample"]
    reasons: List[str] = []
    if float(ins["cagr_pct"]) < 7.90:
        reasons.append(f"IS CAGR {ins['cagr_pct']:.2f}%")
    if float(oos["sharpe"]) <= 1.0:
        reasons.append(f"OOS Sharpe {oos['sharpe']:.2f}")
    if float(oos["max_drawdown_pct"]) > 30.0:
        reasons.append(f"OOS MaxDD {oos['max_drawdown_pct']:.2f}%")
    if oos["worst_year_pct"] is not None and oos["worst_year_pct"] < 0:
        reasons.append(f"negative year {oos['worst_year']} {oos['worst_year_pct']:.2f}%")
    if reasons:
        return "fail: " + ", ".join(reasons), False
    return "PASS", True


def run_all(data: Dataset) -> Dict[str, Any]:
    families: List[Dict[str, Any]] = []

    def add(key: str, label: str, factory, description: str) -> Dict[str, Any]:
        result = _run_family(data, factory)
        verdict, passed = _verdict(result)
        row = {
            "key": key,
            "family": label,
            "description": description,
            **result,
            "verdict": verdict,
            "passed": passed,
        }
        families.append(row)
        return row

    add(
        "1",
        "Cross-sectional 12-1 momentum",
        lambda d, s: CrossSectionalMomentum(d, s, top=5),
        "12-minus-1 rank, top five positive, monthly, inverse-vol weights.",
    )
    add(
        "2",
        "Short-term reversal",
        lambda d, s: ShortTermReversal(d, s, lookback=5, hold=4, top=3),
        "Worst five-day names above SMA200, three names, four-session hold, 5% stop.",
    )
    add(
        "3",
        "Dual momentum",
        lambda d, s: DualMomentum(d, s, top=3),
        "Absolute 12-1 > 0 and relative top three, monthly, equal weight.",
    )
    add(
        "4",
        "Sector rotation",
        lambda d, s: SectorRotation(d, s, top=3),
        "Top three of eleven sectors by 63-session return, monthly; cash below SPY SMA200.",
    )
    add(
        "5a",
        "Risk parity (no trend)",
        lambda d, s: RiskParity(d, s, trend_filter=False),
        "Inverse-vol SPY/TLT/GLD, monthly, always invested.",
    )
    add(
        "5b",
        "Risk parity + trend",
        lambda d, s: RiskParity(d, s, trend_filter=True),
        "Inverse-vol SPY/TLT/GLD, monthly, only assets above SMA200.",
    )
    add(
        "6",
        "Pairs / stat-arb",
        lambda d, s: PairsStatArb(d, s),
        "SPY/QQQ and XLE/XLB log-spread z-score, 60 sessions, enter |z|>=2, exit z=0, dollar-neutral.",
    )
    add(
        "7",
        "Fast/slow trend blend",
        lambda d, s: FastSlowTrend(d, s),
        "6m and 12m votes per ETF; full size when both positive, half when split, monthly.",
    )
    add(
        "8",
        "Turn-of-month",
        lambda d, s: TurnOfMonth(d, s),
        "Long SPY in last two and first three sessions of each month, flat otherwise.",
    )
    add(
        "9",
        "Crash-protected trend",
        lambda d, s: CrashProtectedTrend(d, s, sleeve_fraction=0.30),
        "Family-7 trend book at 70% plus 30% inverse-vol TLT/GLD sleeve.",
    )

    best = max(
        families,
        key=lambda row: (
            float(row["out_of_sample"]["cagr_pct"]),
            float(row["out_of_sample"]["sharpe"]),
        ),
    )
    best_factory = {
        "1": lambda d, s: CrossSectionalMomentum(d, s, top=5),
        "2": lambda d, s: ShortTermReversal(d, s, lookback=5, hold=4, top=3),
        "3": lambda d, s: DualMomentum(d, s, top=3),
        "4": lambda d, s: SectorRotation(d, s, top=3),
        "5a": lambda d, s: RiskParity(d, s, trend_filter=False),
        "5b": lambda d, s: RiskParity(d, s, trend_filter=True),
        "6": lambda d, s: PairsStatArb(d, s),
        "7": lambda d, s: FastSlowTrend(d, s),
        "8": lambda d, s: TurnOfMonth(d, s),
        "9": lambda d, s: CrashProtectedTrend(d, s, sleeve_fraction=0.30),
    }[best["key"]]

    frontier: List[Dict[str, Any]] = []
    for leverage_cap in (1.25, 2.0):
        for target_vol in (0.10, 0.15, 0.20, 0.25, 0.30, 0.35):
            def factory(d, s, tv=target_vol, cap=leverage_cap):
                return VolTargeted(
                    d,
                    s,
                    base=best_factory(d, s),
                    target_vol=tv,
                    max_leverage=cap,
                )

            result = _run_family(
                data, factory, max_gross=max(1.0, leverage_cap)
            )
            oos = result["out_of_sample"]
            max_gross = float(oos["max_gross_leverage"])
            promotable = (
                leverage_cap <= 1.25 + 1e-9
                and max_gross <= 1.25 + 1e-9
                and float(oos["max_drawdown_pct"]) <= 40.0
            )
            frontier.append(
                {
                    "target_vol_pct": target_vol * 100.0,
                    "leverage_cap": leverage_cap,
                    "in_sample": result["in_sample"],
                    "out_of_sample": oos,
                    "promotable": promotable,
                    "label": "promotable" if promotable else "diagnostic",
                }
            )

    return {
        "start": START.isoformat(),
        "split": SPLIT.isoformat(),
        "end": END.isoformat(),
        "capital": float(CAPITAL),
        "families": families,
        "best_family_key": best["key"],
        "best_family": best["family"],
        "best_family_out_of_sample": best["out_of_sample"],
        "best_family_in_sample": best["in_sample"],
        "frontier": frontier,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=str(ROOT / "data" / "yahoo"))
    parser.add_argument("--output", default="")
    args = parser.parse_args(argv)
    data = load_data(Path(args.data_dir))
    payload = run_all(data)
    if args.output:
        Path(args.output).write_text(
            json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
        )
    for row in payload["families"]:
        ins = row["in_sample"]
        oos = row["out_of_sample"]
        print(
            f"{row['key']:>3s} {row['family'][:34]:34s} "
            f"IS {ins['cagr_pct']:6.2f}% Sh {ins['sharpe']:.2f} | "
            f"OOS {oos['cagr_pct']:6.2f}% Sh {oos['sharpe']:.2f} "
            f"DD {oos['max_drawdown_pct']:5.2f}% | {row['verdict']}"
        )
    print(f"best family: {payload['best_family_key']} {payload['best_family']}")
    for row in payload["frontier"]:
        oos = row["out_of_sample"]
        print(
            f"vol {row['target_vol_pct']:4.0f}% OOS {oos['cagr_pct']:6.2f}% "
            f"Sh {oos['sharpe']:.2f} DD {oos['max_drawdown_pct']:5.2f}% "
            f"gross {oos['max_gross_leverage']:.2f} {row['label']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
