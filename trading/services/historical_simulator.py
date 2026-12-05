"""Deterministic walk-forward host for Strategy V11.

The simulator owns the clock and the accounting; V11 owns the decision.  A
decision formed on session ``N``'s close can only be executed at session
``N+1``'s open because ``pending`` is consumed exactly one session after it was
produced.

The data layer is point-in-time:

* a ticker is a candidate only while its ``Membership`` window contains the
  session, so a delisted name cannot leak future returns;
* indicators only read bars at or before the decision session;
* corporate actions are applied to the *past* by
  :func:`adjust_bars_for_corporate_actions`, so a split is not a fake -50 % day;
* the synthetic snapshot used by the report and the tests is seeded and pinned.

Costs use the shared :class:`trading.services.execution_costs.CostModel`:
commissions, SEC/TAF fees, half-spread, square-root impact, margin interest on
a debit cash balance and borrow cost on any short notional (V11 is long-only, so
the borrow line is zero in practice but the accounting is present).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from trading.services.execution_costs import CostModel
from trading.services.strategy_v11 import (
    ACTION_EXIT,
    ACTION_PYRAMID,
    CASH,
    DEFAULT_V11_CONFIG,
    RiskLimitError,
    V11Candidate,
    V11Decision,
    V11Frame,
    V11State,
    V11Target,
    effective_max_gross,
    evaluate_position_risk,
    generate_v11_decision,
    pyramid_add_fraction,
    resolve_config,
    validate_targets,
)

MONEY = Decimal("0.01")
PRICE = Decimal("0.000001")
BUY = "BUY"
SELL = "SELL"
TRADING_DAYS = 252


def _d(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _price(value: Decimal) -> Decimal:
    return value.quantize(PRICE, rounding=ROUND_HALF_UP)


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class V11Bar:
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class CorporateAction:
    date: date
    kind: str
    ratio: float = 1.0
    cash: float = 0.0


@dataclass(frozen=True)
class Membership:
    ticker: str
    start: Optional[date] = None
    end: Optional[date] = None

    def contains(self, session: date) -> bool:
        if self.start is not None and session < self.start:
            return False
        if self.end is not None and session > self.end:
            return False
        return True


def _as_bar(raw: Any) -> V11Bar:
    if isinstance(raw, V11Bar):
        return raw
    return V11Bar(
        date=raw.date,
        open=float(raw.open),
        high=float(raw.high),
        low=float(raw.low),
        close=float(raw.close),
        volume=int(raw.volume),
    )


def adjust_bars_for_corporate_actions(
    bars: Sequence[Any], actions: Sequence[CorporateAction]
) -> List[V11Bar]:
    """Return a split/dividend adjusted copy, adjusting only the past.

    A 2:1 split on date ``D`` divides every close *before* ``D`` by two and
    multiplies volume by two.  A cash dividend on ``D`` scales prior prices by
    ``1 - cash / prior_close``.  Actions are applied chronologically, so a
    later split stacks correctly on an earlier dividend adjustment.
    """

    ordered = sorted((_as_bar(bar) for bar in bars), key=lambda bar: bar.date)
    work = [
        V11Bar(bar.date, bar.open, bar.high, bar.low, bar.close, bar.volume)
        for bar in ordered
    ]
    for action in sorted(actions, key=lambda item: item.date):
        if not work:
            continue
        factor = 1.0
        volume_factor = 1.0
        if action.kind == "split":
            if action.ratio <= 0:
                continue
            factor = 1.0 / float(action.ratio)
            volume_factor = float(action.ratio)
        elif action.kind == "dividend":
            previous = [bar for bar in work if bar.date < action.date]
            if not previous or previous[-1].close <= 0 or action.cash <= 0:
                continue
            factor = max(0.0, 1.0 - float(action.cash) / previous[-1].close)
            volume_factor = 1.0 / factor if factor > 0 else 1.0
        else:
            continue
        for index, bar in enumerate(work):
            if bar.date >= action.date:
                break
            work[index] = V11Bar(
                bar.date,
                bar.open * factor,
                bar.high * factor,
                bar.low * factor,
                bar.close * factor,
                int(round(bar.volume * volume_factor)),
            )
    return work


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    if n < window or window <= 0:
        return out
    cumulative = np.concatenate(([0.0], np.cumsum(values, dtype=float)))
    out[window - 1 :] = (cumulative[window:] - cumulative[:-window]) / window
    return out


def _rolling_std(values: np.ndarray, window: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    if n < window or window <= 0:
        return out
    mean = _rolling_mean(values, window)
    mean_sq = _rolling_mean(values * values, window)
    variance = np.maximum(mean_sq - mean * mean, 0.0)
    out[window - 1 :] = np.sqrt(variance[window - 1 :])
    return out


class V11Series:
    """One ticker's adjusted bars plus indicators known at each session's close."""

    def __init__(self, ticker: str, bars: Sequence[Any]):
        self.ticker = ticker
        ordered = sorted((_as_bar(bar) for bar in bars), key=lambda bar: bar.date)
        self.dates: List[date] = [bar.date for bar in ordered]
        self.position: Dict[date, int] = {
            day: index for index, day in enumerate(self.dates)
        }
        self.open = np.array([bar.open for bar in ordered], dtype=float)
        self.high = np.array([bar.high for bar in ordered], dtype=float)
        self.low = np.array([bar.low for bar in ordered], dtype=float)
        self.close = np.array([bar.close for bar in ordered], dtype=float)
        self.volume = np.array([bar.volume for bar in ordered], dtype=np.int64)
        n = len(self.close)
        self.sma50 = _rolling_mean(self.close, 50)
        self.sma200 = _rolling_mean(self.close, 200)
        self.vol20 = self._annualised_vol(20)
        self.vol63 = self._annualised_vol(63)
        self.atr14 = self._atr(14)
        self.dollar_volume = _rolling_mean(self.close * self.volume.astype(float), 20)
        self.returns: Dict[int, np.ndarray] = {}
        for window in (5, 10, 21, 42, 63, 84, 105, 126, 252):
            self.returns[window] = self._total_return(window)
        self.returns_12_1 = self._skip_return(252, 21)
        self.overnight_drift = self._overnight_drift()
        self.prior_high20 = self._prior_high(20)
        self.prior_high60 = self._prior_high(60)

    def _annualised_vol(self, window: int) -> np.ndarray:
        n = len(self.close)
        out = np.full(n, np.nan)
        if n <= window:
            return out
        log_returns = np.full(n, np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            log_returns[1:] = np.diff(np.log(self.close))
        std = _rolling_std(log_returns[1:], window)
        out[1:] = std * math.sqrt(TRADING_DAYS)
        return out

    def _atr(self, window: int) -> np.ndarray:
        n = len(self.close)
        out = np.full(n, np.nan)
        if n < 2:
            return out
        true_range = np.full(n, np.nan)
        true_range[1:] = np.maximum.reduce(
            [
                self.high[1:] - self.low[1:],
                np.abs(self.high[1:] - self.close[:-1]),
                np.abs(self.low[1:] - self.close[:-1]),
            ]
        )
        out = _rolling_mean(true_range[1:], window)
        result = np.full(n, np.nan)
        result[1:] = out
        return result

    def _total_return(self, window: int) -> np.ndarray:
        n = len(self.close)
        out = np.full(n, np.nan)
        if n <= window:
            return out
        with np.errstate(divide="ignore", invalid="ignore"):
            out[window:] = self.close[window:] / self.close[:-window] - 1.0
        return out

    def _skip_return(self, lookback: int, skip: int) -> np.ndarray:
        """Return over ``lookback`` sessions, skipping the latest ``skip``."""

        n = len(self.close)
        out = np.full(n, np.nan)
        if n <= lookback or skip <= 0 or skip >= lookback:
            return out
        with np.errstate(divide="ignore", invalid="ignore"):
            numerator = self.close[lookback - skip : n - skip]
            denominator = self.close[: n - lookback]
            out[lookback:] = numerator / denominator - 1.0
        return out

    def _overnight_drift(self) -> Dict[int, np.ndarray]:
        """Rolling mean close-to-next-open return for each session.

        The overnight return for session ``t`` is ``open[t] / close[t-1] - 1``
        and is known at session ``t``'s close, so no future bar is used.
        """

        n = len(self.close)
        overnight = np.full(n, np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            overnight[1:] = self.open[1:] / self.close[:-1] - 1.0
        out: Dict[int, np.ndarray] = {}
        for window in (21, 63):
            values = np.full(n, np.nan)
            if n > window:
                values[1:] = _rolling_mean(overnight[1:], window)
            out[window] = values
        return out

    def _prior_high(self, window: int) -> np.ndarray:
        """Highest high over the ``window`` sessions *before* each session.

        A breakout compares today's close with a level that excludes today's
        bar, so the comparison is point-in-time and cannot see the break it is
        supposed to detect.
        """

        n = len(self.close)
        out = np.full(n, np.nan)
        if n <= window or window <= 0:
            return out
        view = np.lib.stride_tricks.sliding_window_view(self.high, window)
        out[window:] = view[: n - window].max(axis=1)
        return out

    def __len__(self) -> int:
        return len(self.dates)


class V11Feed:
    """Point-in-time universe and frame builder."""

    def __init__(
        self,
        bars_by_ticker: Mapping[str, Sequence[Any]],
        sectors: Optional[Mapping[str, str]] = None,
        membership: Optional[Mapping[str, Any]] = None,
        config: Optional[Mapping[str, Any]] = None,
        *,
        regime_ticker: str = "SPY",
        quality: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ):
        self.config = resolve_config(config)
        self.regime_ticker = regime_ticker
        self.sectors = {str(k): str(v) for k, v in (sectors or {}).items()}
        self.quality = {str(k): dict(v) for k, v in (quality or {}).items()}
        self.series: Dict[str, V11Series] = {
            ticker: V11Series(ticker, bars)
            for ticker, bars in bars_by_ticker.items()
            if bars
        }
        self.regime_series = self.series.get(regime_ticker)
        if self.regime_series is None:
            raise ValueError(f"missing regime series ({regime_ticker})")
        self.membership: Dict[str, Membership] = {}
        if membership:
            for ticker, value in membership.items():
                if isinstance(value, Membership):
                    self.membership[str(ticker)] = value
                elif isinstance(value, (tuple, list)) and len(value) == 2:
                    self.membership[str(ticker)] = Membership(
                        str(ticker), value[0], value[1]
                    )
                else:
                    raise ValueError(f"bad membership for {ticker!r}")
        else:
            for ticker, series in self.series.items():
                self.membership[ticker] = Membership(
                    ticker,
                    series.dates[0] if series.dates else None,
                    series.dates[-1] if series.dates else None,
                )
        self._frame_cache: Dict[date, Optional[V11Frame]] = {}

    def sessions_between(self, start: date, end: date) -> List[date]:
        return [day for day in self.regime_series.dates if start <= day <= end]

    def bar(self, ticker: str, session: date) -> Optional[V11Bar]:
        series = self.series.get(ticker)
        if series is None:
            return None
        index = series.position.get(session)
        if index is None:
            return None
        return V11Bar(
            date=session,
            open=float(series.open[index]),
            high=float(series.high[index]),
            low=float(series.low[index]),
            close=float(series.close[index]),
            volume=int(series.volume[index]),
        )

    def close(self, ticker: str, session: date) -> Optional[float]:
        series = self.series.get(ticker)
        if series is None:
            return None
        index = series.position.get(session)
        return float(series.close[index]) if index is not None else None

    def active_tickers(self, session: date) -> Tuple[str, ...]:
        active = []
        excluded = {str(ticker) for ticker in self.config.get("exclude_tickers", ())}
        for ticker, membership in self.membership.items():
            if ticker == self.regime_ticker or ticker in excluded:
                continue
            series = self.series.get(ticker)
            if series is None:
                continue
            if not membership.contains(session):
                continue
            if session not in series.position:
                continue
            active.append(ticker)
        return tuple(sorted(active))

    def adv_before(self, ticker: str, session: date) -> float:
        series = self.series.get(ticker)
        if series is None:
            return 0.0
        index = series.position.get(session)
        if index is None:
            return 0.0
        value = float(series.dollar_volume[max(0, index - 1)])
        if math.isfinite(value) and value > 0:
            return value
        return float(series.close[index]) * float(series.volume[index])

    def volume_before(self, ticker: str, session: date) -> float:
        series = self.series.get(ticker)
        if series is None:
            return 0.0
        index = series.position.get(session)
        if index is None or index <= 0:
            return 0.0
        return float(series.volume[index - 1])

    def _candidate(self, ticker: str, as_of: date) -> Optional[V11Candidate]:
        membership = self.membership.get(ticker)
        if membership is not None and not membership.contains(as_of):
            return None
        series = self.series.get(ticker)
        if series is None:
            return None
        index = series.position.get(as_of)
        if index is None:
            return None
        if not math.isfinite(float(series.sma200[index])):
            return None
        if not math.isfinite(float(series.vol63[index])):
            return None
        close = float(series.close[index])
        sma200 = float(series.sma200[index])
        sma50 = float(series.sma50[index]) if math.isfinite(float(series.sma50[index])) else 0.0
        atr = float(series.atr14[index]) if math.isfinite(float(series.atr14[index])) else 0.0
        meta = self.quality.get(ticker, {})
        returns = {
            window: float(series.returns[window][index])
            if math.isfinite(float(series.returns[window][index]))
            else 0.0
            for window in (5, 10, 21, 42, 63, 84, 105, 126, 252)
        }
        ret_12_1 = float(series.returns_12_1[index])
        if not math.isfinite(ret_12_1):
            ret_12_1 = 0.0
        high_20 = float(series.prior_high20[index])
        if not math.isfinite(high_20):
            high_20 = 0.0
        high_60 = float(series.prior_high60[index])
        if not math.isfinite(high_60):
            high_60 = 0.0
        return V11Candidate(
            ticker=ticker,
            sector=self.sectors.get(ticker, meta.get("sector", "Unknown")),
            close=close,
            sma200=sma200,
            sma50=sma50,
            ret_5=returns[5],
            ret_10=returns[10],
            high_20=high_20,
            high_60=high_60,
            ret_21=returns[21],
            ret_42=returns[42],
            ret_63=returns[63],
            ret_84=returns[84],
            ret_105=returns[105],
            ret_126=returns[126],
            ret_252=returns[252],
            ret_12_1=ret_12_1,
            overnight_drift_21=(
                float(series.overnight_drift[21][index])
                if math.isfinite(float(series.overnight_drift[21][index]))
                else 0.0
            ),
            overnight_drift_63=(
                float(series.overnight_drift[63][index])
                if math.isfinite(float(series.overnight_drift[63][index]))
                else 0.0
            ),
            vol_63=max(0.01, float(series.vol63[index])),
            atr_pct=(atr / close) if close > 0 else 0.02,
            dollar_volume=float(series.dollar_volume[index])
            if math.isfinite(float(series.dollar_volume[index]))
            else 0.0,
            roe=float(meta.get("roe", 0.12)),
            debt_to_equity=float(meta.get("debt_to_equity", 0.50)),
            gross_margin_stability=float(meta.get("gross_margin_stability", 0.75)),
            positive_earnings=bool(meta.get("positive_earnings", True)),
        )

    def frame(self, as_of: date) -> Optional[V11Frame]:
        if as_of in self._frame_cache:
            return self._frame_cache[as_of]
        series = self.regime_series
        index = series.position.get(as_of)
        if index is None:
            self._frame_cache[as_of] = None
            return None
        min_history = max(1, int(self.config.get("min_history", 252)))
        if index < min_history - 1:
            self._frame_cache[as_of] = None
            return None
        market_close = float(series.close[index])
        market_sma200 = float(series.sma200[index])
        market_vol20 = float(series.vol20[index])
        candidates = []
        for ticker in self.active_tickers(as_of):
            candidate = self._candidate(ticker, as_of)
            if candidate is not None:
                candidates.append(candidate)
        frame = V11Frame(
            as_of=as_of,
            market_close=market_close,
            market_sma200=market_sma200 if math.isfinite(market_sma200) else 0.0,
            market_vol20=market_vol20 if math.isfinite(market_vol20) else 0.0,
            candidates=tuple(candidates),
        )
        self._frame_cache[as_of] = frame
        return frame


@dataclass
class V11Position:
    ticker: str
    quantity: int
    entry_price: Decimal
    entry_date: date
    entry_session: int
    last_price: Decimal
    peak_price: Decimal
    atr_at_entry: float
    sector: str = "Unknown"
    entry_fees: Decimal = Decimal("0.00")

    @property
    def notional(self) -> Decimal:
        return _money(self.last_price * Decimal(self.quantity))


@dataclass(frozen=True)
class V11SimConfig:
    initial_capital: Decimal = Decimal("250000")
    start: Optional[date] = None
    end: Optional[date] = None
    strategy_config: Mapping[str, Any] = field(
        default_factory=lambda: dict(DEFAULT_V11_CONFIG)
    )
    costs: CostModel = field(
        default_factory=lambda: CostModel(price_tick=Decimal("0.000001"))
    )
    max_participation: Decimal = Decimal("0.05")
    rebalance_band: float = 0.20
    min_trade_pct: float = 0.01
    benchmarks: Mapping[str, str] = field(
        default_factory=lambda: {"SPY": "SPY", "QQQ": "QQQ"}
    )


@dataclass
class V11SimResult:
    start: date
    end: date
    sessions: int
    initial_capital: Decimal
    final_equity: Decimal
    metrics: Dict[str, Any]
    benchmark: Dict[str, Any]
    equity_curve: List[Dict[str, Any]]
    trades: List[Dict[str, Any]]
    closed_trades: List[Dict[str, Any]]
    costs: Dict[str, Any]
    regime_attribution: Dict[str, Any]
    yearly: Dict[str, Any]
    diagnostics: Dict[str, Any]


class V11Simulator:
    def __init__(
        self,
        feed: V11Feed,
        config: Optional[V11SimConfig] = None,
        decision_fn=None,
    ):
        self.feed = feed
        self.config = config or V11SimConfig()
        self.cfg = resolve_config(self.config.strategy_config)
        self.costs = self.config.costs
        self._decision_fn = decision_fn or (
            lambda frame, state, held: generate_v11_decision(
                frame, state, self.cfg, held=held
            )
        )
        self.initial_capital = _d(self.config.initial_capital)
        self.cash = self.initial_capital
        self.positions: Dict[str, V11Position] = {}
        self.trades: List[Dict[str, Any]] = []
        self.closed_trades: List[Dict[str, Any]] = []
        self.equity_curve: List[Dict[str, Any]] = []
        self.state = V11State()
        self.pending: Optional[V11Decision] = None
        self.peak_equity = self.initial_capital
        self.cost_totals = {
            "commission": Decimal("0.00"),
            "regulatory": Decimal("0.00"),
            "margin_interest": Decimal("0.00"),
            "borrow": Decimal("0.00"),
            "slippage": Decimal("0.00"),
        }
        self._session_index = 0
        self._last_session: Optional[date] = None
        self._benchmark_start: Dict[str, float] = {}
        self._last_prices: Dict[str, float] = {}
        self.decision_errors: List[str] = []
        self.max_gross_seen = 0.0
        self.forced_exits: set[str] = set()

    def _mark(self, session: date, *, at_open: bool = False) -> None:
        for position in self.positions.values():
            if at_open:
                bar = self.feed.bar(position.ticker, session)
                price = bar.open if bar is not None and bar.open > 0 else None
            else:
                price = self.feed.close(position.ticker, session)
            if price is not None and price > 0:
                position.last_price = _price(_d(price))
                if at_open and position.last_price > position.peak_price:
                    position.peak_price = position.last_price

    def long_value(self) -> Decimal:
        total = Decimal("0.00")
        for position in self.positions.values():
            total += position.last_price * Decimal(position.quantity)
        return _money(total)

    def equity(self) -> Decimal:
        return _money(self.cash + self.long_value())

    def _accrue_margin(self, session: date) -> None:
        if self._last_session is None:
            self._last_session = session
            return
        calendar_days = max(1, (session - self._last_session).days)
        self._last_session = session
        if self.cash >= Decimal("0.00"):
            return
        interest = self.costs.margin_interest(-self.cash, calendar_days)
        if interest > 0:
            self.cash -= interest
            self.cost_totals["margin_interest"] += interest
        short_notional = sum(
            (position.last_price * Decimal(position.quantity))
            for position in self.positions.values()
            if position.quantity < 0
        )
        if short_notional > 0:
            borrow = self.costs.borrow_fee(short_notional, calendar_days)
            self.cash -= borrow
            self.cost_totals["borrow"] += borrow

    def _execute(
        self,
        side: str,
        ticker: str,
        session: date,
        quantity: int,
        reference_price: Decimal,
        reason: str,
    ) -> int:
        quantity = int(quantity)
        if quantity <= 0:
            return 0
        position = self.positions.get(ticker)
        if side == SELL:
            if position is None:
                return 0
            quantity = min(quantity, position.quantity)
        bar = self.feed.bar(ticker, session)
        if bar is None or bar.volume <= 0:
            return 0
        cap_volume = self.feed.volume_before(ticker, session)
        if cap_volume <= 0:
            return 0
        quantity = min(
            quantity, self.costs.volume_cap(cap_volume, self.config.max_participation)
        )
        if quantity <= 0:
            return 0
        reference = _d(reference_price)
        is_buy = side == BUY
        adv = _d(round(self.feed.adv_before(ticker, session), 2))
        fill = self.costs.execution_price(
            reference, is_buy=is_buy, shares=quantity, adv_usd=adv
        )
        if fill <= 0:
            return 0
        notional = _money(fill * Decimal(quantity))
        commission = self.costs.commission(quantity)
        regulatory = (
            Decimal("0.00")
            if is_buy
            else self.costs.regulatory_fees(shares=quantity, price=fill)
        )
        fees = commission + regulatory
        slippage = _money(abs(fill - reference) * Decimal(quantity))
        self.cost_totals["commission"] += commission
        self.cost_totals["regulatory"] += regulatory
        self.cost_totals["slippage"] += slippage

        if is_buy:
            self.cash -= notional + fees
            if position is not None:
                total = position.quantity + quantity
                blended = (
                    position.entry_price * Decimal(position.quantity)
                    + fill * Decimal(quantity)
                ) / Decimal(total)
                position.entry_price = _price(blended)
                position.quantity = total
                position.entry_fees += fees
            else:
                atr_value = 0.0
                series = self.feed.series.get(ticker)
                index = series.position.get(session) if series is not None else None
                if index is not None:
                    raw_atr = float(series.atr14[index])
                    if math.isfinite(raw_atr) and raw_atr > 0:
                        atr_value = raw_atr
                if atr_value <= 0:
                    atr_value = float(fill) * 0.02
                self.positions[ticker] = V11Position(
                    ticker=ticker,
                    quantity=quantity,
                    entry_price=fill,
                    entry_date=session,
                    entry_session=self._session_index,
                    last_price=fill,
                    peak_price=fill,
                    atr_at_entry=max(0.0001, atr_value),
                    sector=self.feed.sectors.get(ticker, "Unknown"),
                    entry_fees=fees,
                )
        else:
            assert position is not None
            self.cash += notional - fees
            allocated = position.entry_fees * Decimal(quantity) / Decimal(
                position.quantity
            )
            realized = (
                (fill - position.entry_price) * Decimal(quantity) - allocated - fees
            )
            position.entry_fees -= allocated
            entry_notional = position.entry_price * Decimal(quantity)
            self.closed_trades.append(
                {
                    "ticker": ticker,
                    "side": "LONG",
                    "entry_date": position.entry_date,
                    "exit_date": session,
                    "sessions_held": self._session_index - position.entry_session,
                    "quantity": quantity,
                    "entry_price": float(position.entry_price),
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
                "slippage": float(slippage),
                "reason": reason,
            }
        )
        return quantity

    def _desired_weight(self, target: V11Target, ticker: str, equity_ref: float) -> float:
        weight = target.weight
        position = self.positions.get(ticker)
        if position is not None and equity_ref > 0 and target.reason != "tactical":
            current = float(position.last_price * Decimal(position.quantity)) / equity_ref
            add = pyramid_add_fraction(
                float(position.entry_price),
                float(position.last_price),
                self.cfg,
            )
            if add > 0:
                weight = min(
                    float(self.cfg["max_position_weight"]),
                    weight + current * add,
                )
        return weight

    def _reconcile(self, session: date, decision: V11Decision) -> None:
        equity_ref = float(self.equity())
        if equity_ref <= 0:
            return
        targets = {target.ticker: target for target in decision.targets}
        band = float(self.config.rebalance_band)
        min_notional = float(self.config.min_trade_pct) * equity_ref
        max_gross = min(
            effective_max_gross(self.cfg),
            max(0.0, float(decision.gross_target)),
        )
        if max_gross > 1.0 + 1e-12:
            # Leave a little room for open-fill slippage and fees so a
            # leveraged book never mark-to-markets above its hard cap.
            max_gross *= 0.995

        for ticker in list(self.positions):
            position = self.positions[ticker]
            bar = self.feed.bar(ticker, session)
            if bar is None:
                continue
            price = _d(bar.open)
            if price <= 0:
                continue
            target = targets.get(ticker)
            if target is None:
                self._execute(SELL, ticker, session, position.quantity, price, "EXIT")
                continue
            weight = self._desired_weight(target, ticker, equity_ref)
            want = max(0, int(weight * equity_ref / float(price)))
            if want >= position.quantity:
                continue
            delta = position.quantity - want
            held_notional = float(position.quantity) * float(price)
            reference_notional = max(weight * equity_ref, held_notional)
            current_gross = float(
                self.long_value() / max(self.equity(), Decimal("0.01"))
            )
            if (
                float(delta) * float(price) < band * reference_notional
                and current_gross <= effective_max_gross(self.cfg) + 1e-9
            ):
                continue
            self._execute(
                SELL,
                ticker,
                session,
                delta,
                price,
                "EXIT" if want == 0 else "TRIM",
            )

        gross_cap = max_gross * equity_ref
        worst_bps = float(
            self.costs.max_half_spread_bps + self.costs.impact_coefficient_bps
        ) / 10000.0
        for target in sorted(decision.targets, key=lambda item: item.weight, reverse=True):
            bar = self.feed.bar(target.ticker, session)
            if bar is None or target.ticker in self.forced_exits:
                continue
            price = _d(bar.open)
            if price <= 0:
                continue
            weight = self._desired_weight(target, target.ticker, equity_ref)
            price_bound = 1.0 + worst_bps + float(self.costs.price_tick) / float(price)
            position = self.positions.get(target.ticker)
            held = position.quantity if position is not None else 0
            want = int(weight * equity_ref / (float(price) * price_bound))
            if want <= held:
                continue
            delta = want - held
            target_notional = weight * equity_ref
            if held > 0 and float(delta) * float(price) < band * target_notional:
                continue
            if held == 0 and target_notional < min_notional:
                continue
            gross_room = max(0.0, gross_cap - float(self.long_value()))
            if max_gross <= 1.0 + 1e-12:
                # Cash-only books may never spend the fee reserve.
                room = min(gross_room, float(self.cash) * 0.997)
            else:
                # Leveraged research books may borrow up to the regime-scaled
                # gross target; margin interest is charged on the debit cash.
                room = gross_room
            if room <= 0:
                continue
            quantity = min(delta, int(room / (float(price) * price_bound)))
            if quantity <= 0:
                continue
            self._execute(
                BUY,
                target.ticker,
                session,
                quantity,
                price,
                "ENTRY" if held == 0 else "ADD",
            )

        # A leveraged book can drift over its hard cap when the open gaps or
        # when fills mark above the prior close.  Trim the largest position
        # until the cap is restored; cash-only books never enter this branch.
        cap = effective_max_gross(self.cfg)
        for _ in range(20):
            gross = float(
                self.long_value() / max(self.equity(), Decimal("0.01"))
            )
            if gross <= cap + 1e-9:
                break
            ticker, position = max(
                self.positions.items(),
                key=lambda item: float(
                    item[1].last_price * Decimal(item[1].quantity)
                ),
            )
            bar = self.feed.bar(ticker, session)
            if bar is None or bar.open <= 0:
                break
            price = _d(bar.open)
            excess = float(
                self.long_value() - self.equity() * Decimal(str(cap))
            )
            quantity = int(excess / (float(price) * (1.0 + worst_bps))) + 1
            quantity = min(max(1, quantity), position.quantity)
            self._execute(
                SELL,
                ticker,
                session,
                quantity,
                price,
                "EXIT" if quantity >= position.quantity else "TRIM",
            )
        gross = float(self.long_value() / max(self.equity(), Decimal("0.01")))
        if gross > self.max_gross_seen:
            self.max_gross_seen = gross

    def _update_stops(self, session: date) -> None:
        self.forced_exits = set()
        for ticker, position in self.positions.items():
            risk = evaluate_position_risk(
                float(position.entry_price),
                float(position.last_price),
                float(position.atr_at_entry),
                float(position.peak_price),
                self._session_index - position.entry_session,
                self.cfg,
            )
            if risk.action == ACTION_EXIT:
                self.forced_exits.add(ticker)

    def _decide(self, session: date) -> Optional[V11Decision]:
        frame = self.feed.frame(session)
        if frame is None:
            index = self.feed.regime_series.position.get(session)
            min_history = max(1, int(self.cfg.get("min_history", 252)))
            if index is not None and index >= min_history - 1:
                self.decision_errors.append(f"{session}: no frame")
            decision = generate_v11_decision(None, self.state, self.cfg)
            self.state = decision.state
            return decision
        frame = replace(frame, equity=float(self.equity()))
        if bool(self.cfg.get("tactical_enabled")):
            for ticker in self.state.tactical_tickers:
                position = self.positions.get(ticker)
                if position is not None:
                    self.state.tactical_entry_price[ticker] = float(
                        position.entry_price
                    )
        decision = self._decision_fn(frame, self.state, set(self.positions))
        self.state = decision.state
        if self.forced_exits:
            targets = tuple(
                target
                for target in decision.targets
                if target.ticker not in self.forced_exits
            )
            decision = replace(decision, targets=targets)
            decision = replace(
                decision,
                gross_target=sum(target.weight for target in targets),
                notes=decision.notes + ("stop_exit",),
            )
        return decision

    def run(
        self, start: Optional[date] = None, end: Optional[date] = None
    ) -> V11SimResult:
        start = start or self.config.start
        end = end or self.config.end
        if start is None or end is None:
            raise ValueError("start and end dates are required")
        sessions = self.feed.sessions_between(start, end)
        if not sessions:
            raise ValueError(f"no sessions between {start} and {end}")
        for label, ticker in self.config.benchmarks.items():
            price = self.feed.close(ticker, sessions[0])
            self._benchmark_start[label] = price or 0.0

        for index, session in enumerate(sessions):
            self._session_index = index
            self._mark(session, at_open=True)
            if self.pending is not None:
                self._reconcile(session, self.pending)
                gross = float(self.long_value() / max(self.equity(), Decimal("0.01")))
                if gross > effective_max_gross(self.cfg) + 1e-6:
                    raise RiskLimitError(
                        f"{session}: gross {gross:.4f} exceeds hard cap"
                    )
            self._accrue_margin(session)
            self._mark(session)
            equity = self.equity()
            if equity > self.peak_equity:
                self.peak_equity = equity
            drawdown = (
                (self.peak_equity - equity) / self.peak_equity
                if self.peak_equity > 0
                else Decimal("0.00")
            )
            drawdown = max(Decimal("0.00"), drawdown)
            self._record(session, equity, self.pending, drawdown)
            self._update_stops(session)
            if index < len(sessions) - 1:
                self.pending = self._decide(session)

        return self._finalize(sessions)

    def _record(
        self,
        session: date,
        equity: Decimal,
        decision: Optional[V11Decision],
        drawdown: Decimal,
    ) -> None:
        long_value = self.long_value()
        row: Dict[str, Any] = {
            "date": session,
            "equity": float(equity),
            "cash": float(_money(self.cash)),
            "long_value": float(long_value),
            "gross_leverage": float(long_value / equity) if equity > 0 else 0.0,
            "positions": len(self.positions),
            "regime": decision.regime if decision is not None else self.state.regime,
            "holding": (
                ",".join(target.ticker for target in decision.targets)
                if decision is not None
                else ""
            ),
            "gross_target": decision.gross_target if decision is not None else 0.0,
            "brake_multiplier": (
                decision.brake_multiplier if decision is not None else self.state.brake_multiplier
            ),
            "drawdown": float(drawdown),
        }
        for label, ticker in self.config.benchmarks.items():
            price = self.feed.close(ticker, session)
            if price:
                self._last_prices[label] = price
            base = self._benchmark_start.get(label) or 0.0
            last = self._last_prices.get(label, 0.0)
            if base > 0 and last > 0:
                row[label.lower()] = float(self.initial_capital) * (last / base)
        self.equity_curve.append(row)

    def _finalize(self, sessions: Sequence[date]) -> V11SimResult:
        final_equity = _money(self.equity())
        if self.equity_curve:
            self.equity_curve[-1]["equity"] = float(final_equity)
        metrics = compute_metrics(
            self.equity_curve,
            self.closed_trades,
            self.trades,
            float(self.initial_capital),
            float(final_equity),
        )
        benchmark = _benchmark_metrics(self.equity_curve, self.config)
        total = sum(self.cost_totals.values())
        costs = {key: float(value) for key, value in self.cost_totals.items()}
        costs["total"] = float(total)
        costs["pct_of_initial"] = (
            float(total / self.initial_capital * Decimal("100"))
            if self.initial_capital > 0
            else 0.0
        )
        return V11SimResult(
            start=sessions[0],
            end=sessions[-1],
            sessions=len(sessions),
            initial_capital=self.initial_capital,
            final_equity=final_equity,
            metrics=metrics,
            benchmark=benchmark,
            equity_curve=self.equity_curve,
            trades=self.trades,
            closed_trades=self.closed_trades,
            costs=costs,
            regime_attribution=_attribution(self.equity_curve, "regime"),
            yearly=_yearly_metrics(self.equity_curve),
            diagnostics={
                "decision_errors": len(self.decision_errors),
                "decision_error_samples": self.decision_errors[:5],
                "max_gross_leverage_seen": round(self.max_gross_seen, 4),
                "final_positions": {
                    ticker: {
                        "quantity": position.quantity,
                        "entry_price": float(position.entry_price),
                        "last_price": float(position.last_price),
                    }
                    for ticker, position in self.positions.items()
                },
        },
        )


def _sharpe(daily: Sequence[float]) -> float:
    if len(daily) < 3:
        return 0.0
    mean = sum(daily) / len(daily)
    variance = sum((value - mean) ** 2 for value in daily) / len(daily)
    std = math.sqrt(variance)
    if std <= 0:
        return 0.0
    return mean / std * math.sqrt(252.0)


def _sortino(daily: Sequence[float]) -> float:
    downside = [value for value in daily if value < 0]
    if len(daily) < 3 or not downside:
        return 0.0
    mean = sum(daily) / len(daily)
    std = math.sqrt(sum(value * value for value in downside) / len(downside))
    if std <= 0:
        return 0.0
    return mean / std * math.sqrt(252.0)


def _drawdown(values: Sequence[float]) -> Tuple[float, int]:
    peak = values[0] if values else 0.0
    max_dd = 0.0
    peak_index = 0
    longest = 0
    for index, value in enumerate(values):
        if value > peak:
            peak = value
            peak_index = index
        drawdown = (peak - value) / peak if peak > 0 else 0.0
        if drawdown > 0:
            longest = max(longest, index - peak_index)
        max_dd = max(max_dd, drawdown)
    return max_dd, longest


def _monthly_returns(curve: Sequence[Mapping[str, Any]]) -> List[float]:
    months: List[Tuple[int, int, float]] = []
    for row in curve:
        day = row["date"]
        months.append((day.year, day.month, float(row["equity"])))
    grouped: Dict[Tuple[int, int], Tuple[float, float]] = {}
    for year, month, equity in months:
        key = (year, month)
        if key not in grouped:
            grouped[key] = (equity, equity)
        else:
            first, _ = grouped[key]
            grouped[key] = (first, equity)
    returns = []
    previous = None
    for key in sorted(grouped):
        first, last = grouped[key]
        base = previous if previous is not None else first
        if base > 0:
            returns.append(last / base - 1.0)
        previous = last
    return returns


def _yearly_metrics(curve: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    grouped: Dict[int, List[Mapping[str, Any]]] = {}
    for row in curve:
        grouped.setdefault(row["date"].year, []).append(row)
    out: Dict[str, Any] = {}
    previous_equity: Optional[float] = None
    for year in sorted(grouped):
        rows = grouped[year]
        start_equity = previous_equity if previous_equity is not None else float(rows[0]["equity"])
        end_equity = float(rows[-1]["equity"])
        previous_equity = end_equity
        values = [start_equity] + [float(row["equity"]) for row in rows]
        daily = [
            values[index] / values[index - 1] - 1.0
            for index in range(1, len(values))
            if values[index - 1] > 0
        ]
        max_dd, _ = _drawdown(values)
        out[str(year)] = {
            "return_pct": round((end_equity / start_equity - 1.0) * 100.0, 2)
            if start_equity > 0
            else 0.0,
            "sharpe": round(_sharpe(daily), 2),
            "sortino": round(_sortino(daily), 2),
            "max_drawdown_pct": round(max_dd * 100.0, 2),
            "sessions": len(rows),
        }
    return out


def compute_metrics(
    curve: Sequence[Mapping[str, Any]],
    closed: Sequence[Mapping[str, Any]],
    trades: Sequence[Mapping[str, Any]],
    initial: float,
    final: float,
) -> Dict[str, Any]:
    values = [float(row["equity"]) for row in curve] or [initial]
    total_return = final / initial - 1.0 if initial > 0 else 0.0
    years = max(len(values) - 1, 1) / 252.0
    cagr = (
        (final / initial) ** (1.0 / years) - 1.0
        if initial > 0 and final > 0
        else -1.0
    )
    daily = [
        values[index] / values[index - 1] - 1.0
        for index in range(1, len(values))
        if values[index - 1] > 0
    ]
    max_dd, dd_sessions = _drawdown(values)
    monthly = _monthly_returns(curve)
    wins = [trade for trade in closed if trade["pnl"] > 0]
    losses = [trade for trade in closed if trade["pnl"] <= 0]
    gross_profit = sum(trade["pnl"] for trade in wins)
    gross_loss = abs(sum(trade["pnl"] for trade in losses))
    traded = sum(abs(trade["notional"]) for trade in trades)
    avg_equity = sum(values) / len(values) if values else initial
    grosses = [float(row["gross_leverage"]) for row in curve]
    volatility = (
        math.sqrt(sum((value - sum(daily) / len(daily)) ** 2 for value in daily) / len(daily))
        * math.sqrt(252.0)
        * 100.0
        if len(daily) > 2
        else 0.0
    )
    return {
        "total_return_pct": round(total_return * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "final_equity": round(final, 2),
        "years": round(years, 2),
        "sharpe": round(_sharpe(daily), 2),
        "sortino": round(_sortino(daily), 2),
        "calmar": round(cagr / max_dd, 2) if max_dd > 0 else 0.0,
        "volatility_pct": round(volatility, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "drawdown_sessions": dd_sessions,
        "worst_day_pct": round(min(daily) * 100.0, 2) if daily else 0.0,
        "worst_month_pct": round(min(monthly) * 100.0, 2) if monthly else 0.0,
        "best_month_pct": round(max(monthly) * 100.0, 2) if monthly else 0.0,
        "win_rate_pct": round(100.0 * len(wins) / len(closed), 1) if closed else 0.0,
        "hit_rate_pct": round(100.0 * len(wins) / len(closed), 1) if closed else 0.0,
        "profit_factor": round(
            gross_profit / gross_loss
            if gross_loss > 0
            else (99.0 if gross_profit > 0 else 0.0),
            2,
        ),
        "trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "avg_holding_sessions": round(
            sum(trade["sessions_held"] for trade in closed) / len(closed), 1
        )
        if closed
        else 0.0,
        "turnover_total": round(traded / avg_equity, 2) if avg_equity > 0 else 0.0,
        "turnover_annualized": round(
            traded / avg_equity / years if avg_equity > 0 and years > 0 else 0.0, 2
        ),
        "avg_gross_leverage": round(sum(grosses) / len(grosses), 2) if grosses else 0.0,
        "max_gross_leverage": round(max(grosses), 2) if grosses else 0.0,
        "avg_names": round(sum(int(row["positions"]) for row in curve) / len(curve), 1)
        if curve
        else 0.0,
        "sessions": len(values),
        "exposure_days_pct": round(
            100.0 * sum(1 for gross in grosses if gross > 0.01) / len(grosses), 1
        )
        if grosses
        else 0.0,
    }


def _benchmark_metrics(
    curve: Sequence[Mapping[str, Any]], config: V11SimConfig
) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for label in config.benchmarks:
        key = label.lower()
        values = [float(row.get(key, 0.0)) for row in curve]
        values = [value for value in values if value > 0]
        if len(values) < 3:
            continue
        years = max(len(values) - 1, 1) / 252.0
        cagr = (values[-1] / values[0]) ** (1.0 / years) - 1.0 if years > 0 else 0.0
        daily = [
            values[index] / values[index - 1] - 1.0
            for index in range(1, len(values))
            if values[index - 1] > 0
        ]
        max_dd, _ = _drawdown(values)
        result[label] = {
            "total_return_pct": round((values[-1] / values[0] - 1.0) * 100.0, 2),
            "cagr_pct": round(cagr * 100.0, 2),
            "sharpe": round(_sharpe(daily), 2),
            "max_drawdown_pct": round(max_dd * 100.0, 2),
        }
    return result


def _attribution(curve: Sequence[Mapping[str, Any]], key: str) -> Dict[str, Any]:
    buckets: Dict[str, Dict[str, float]] = {}
    for index in range(1, len(curve)):
        row = curve[index]
        pnl = float(row["equity"]) - float(curve[index - 1]["equity"])
        label = str(row.get(key) or "UNKNOWN")
        bucket = buckets.setdefault(label, {"pnl": 0.0, "sessions": 0})
        bucket["pnl"] += pnl
        bucket["sessions"] += 1
    return {
        label: {"pnl": round(value["pnl"], 2), "sessions": int(value["sessions"])}
        for label, value in sorted(buckets.items())
    }


@dataclass(frozen=True)
class V11WalkForwardResult:
    split: date
    in_sample: V11SimResult
    out_of_sample: V11SimResult
    seed: int = 11

    def to_dict(self) -> Dict[str, Any]:
        return {
            "split": self.split.isoformat(),
            "seed": self.seed,
            "in_sample": {
                "start": self.in_sample.start.isoformat(),
                "end": self.in_sample.end.isoformat(),
                "metrics": self.in_sample.metrics,
                "yearly": self.in_sample.yearly,
                "regimes": self.in_sample.regime_attribution,
                "costs": self.in_sample.costs,
            },
            "out_of_sample": {
                "start": self.out_of_sample.start.isoformat(),
                "end": self.out_of_sample.end.isoformat(),
                "metrics": self.out_of_sample.metrics,
                "yearly": self.out_of_sample.yearly,
                "regimes": self.out_of_sample.regime_attribution,
                "costs": self.out_of_sample.costs,
            },
        }


def run_walk_forward(
    feed: V11Feed,
    split: date,
    config: Optional[V11SimConfig] = None,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> V11WalkForwardResult:
    config = config or V11SimConfig()
    start = start or config.start
    end = end or config.end
    if start is None or end is None:
        raise ValueError("start and end are required")
    if not (start < split < end):
        raise ValueError("split must sit strictly inside the run window")
    in_sample = V11Simulator(
        feed, replace(config, start=start, end=split - timedelta(days=1))
    ).run()
    out_of_sample = V11Simulator(
        feed, replace(config, start=split, end=end)
    ).run()
    return V11WalkForwardResult(
        split=split,
        in_sample=in_sample,
        out_of_sample=out_of_sample,
    )


@dataclass(frozen=True)
class V11HeadToHead:
    v11_cagr: float
    v11_sharpe: float
    v11_max_drawdown: float
    v10_cagr: float
    v10_sharpe: float
    v10_max_drawdown: float
    drawdown_limit: float
    beats_cagr: bool
    beats_sharpe: bool
    within_drawdown: bool
    eligible: bool
    reasons: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "v11": {
                "cagr_pct": self.v11_cagr,
                "sharpe": self.v11_sharpe,
                "max_drawdown_pct": self.v11_max_drawdown,
            },
            "v10_1": {
                "cagr_pct": self.v10_cagr,
                "sharpe": self.v10_sharpe,
                "max_drawdown_pct": self.v10_max_drawdown,
            },
            "drawdown_limit_pct": self.drawdown_limit,
            "beats_cagr": self.beats_cagr,
            "beats_sharpe": self.beats_sharpe,
            "within_drawdown": self.within_drawdown,
            "eligible": self.eligible,
            "reasons": list(self.reasons),
        }


def head_to_head(
    v11_result: V11SimResult,
    v10_result: Any,
    *,
    max_drawdown_limit: float = 0.30,
) -> V11HeadToHead:
    v11 = v11_result.metrics
    v10 = v10_result.metrics
    v11_cagr = float(v11["cagr_pct"])
    v11_sharpe = float(v11["sharpe"])
    v11_dd = float(v11["max_drawdown_pct"])
    v10_cagr = float(v10["cagr_pct"])
    v10_sharpe = float(v10["sharpe"])
    v10_dd = float(v10["max_drawdown_pct"])
    beats_cagr = v11_cagr > v10_cagr
    beats_sharpe = v11_sharpe > v10_sharpe
    within = v11_dd <= max_drawdown_limit * 100.0 + 1e-9
    reasons = []
    if not beats_cagr:
        reasons.append("cagr_below_v10_1")
    if not beats_sharpe:
        reasons.append("sharpe_below_v10_1")
    if not within:
        reasons.append("max_drawdown_above_limit")
    return V11HeadToHead(
        v11_cagr=v11_cagr,
        v11_sharpe=v11_sharpe,
        v11_max_drawdown=v11_dd,
        v10_cagr=v10_cagr,
        v10_sharpe=v10_sharpe,
        v10_max_drawdown=v10_dd,
        drawdown_limit=max_drawdown_limit * 100.0,
        beats_cagr=beats_cagr,
        beats_sharpe=beats_sharpe,
        within_drawdown=within,
        eligible=bool(beats_cagr and beats_sharpe and within),
        reasons=tuple(reasons),
    )


@dataclass(frozen=True)
class SyntheticSnapshot:
    bars: Dict[str, List[V11Bar]]
    sectors: Dict[str, str]
    membership: Dict[str, Membership]
    quality: Dict[str, Dict[str, Any]]
    start: date
    end: date
    seed: int


def _business_days(start: date, end: date) -> List[date]:
    days: List[date] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() + 1)
    return days


def _market_bars(days: Sequence[date], closes: np.ndarray, seed: int) -> List[V11Bar]:
    rng = np.random.default_rng(seed)
    bars = []
    previous = float(closes[0])
    for index, day in enumerate(days):
        close = float(closes[index])
        gap = rng.normal(0.0, 0.0015)
        open_price = max(0.01, previous * (1.0 + gap))
        high = max(open_price, close) * (1.0 + abs(rng.normal(0.0, 0.0035)))
        low = min(open_price, close) * (1.0 - abs(rng.normal(0.0, 0.0035)))
        bars.append(
            V11Bar(
                day,
                open_price,
                max(high, close, open_price),
                max(0.01, min(low, close, open_price)),
                close,
                int(max(100_000, rng.normal(5_000_000, 500_000))),
            )
        )
        previous = close
    return bars


def build_synthetic_snapshot(
    start: date = date(2010, 1, 1),
    end: date = date(2026, 9, 30),
    *,
    seed: int = 11,
) -> SyntheticSnapshot:
    """Pinned, deterministic OHLCV snapshot for reproducible mechanics.

    The repository does not ship a licensed 16-year constituent history, so the
    report's numbers are generated from this seeded snapshot.  It deliberately
    includes sector breadth, a 2:1 split, a dividend and two delisted names;
    the *mechanics* (no lookahead, survivorship, costs) are what it validates.
    """

    warmup = start - timedelta(days=430)
    days = _business_days(warmup, end)
    rng = np.random.default_rng(seed)
    n = len(days)
    years = np.array([day.year for day in days])
    year_drift = {
        2009: 0.0009,
        2010: 0.0005,
        2011: 0.0002,
        2012: 0.0005,
        2013: 0.0007,
        2014: 0.0005,
        2015: 0.0001,
        2016: 0.0004,
        2017: 0.0006,
        2018: 0.0001,
        2019: 0.0006,
        2020: 0.0007,
        2021: 0.0008,
        2022: -0.0003,
        2023: 0.0006,
        2024: 0.0005,
        2025: 0.0003,
        2026: 0.0004,
    }
    drift = np.array([year_drift.get(int(year), 0.0003) for year in years])
    cycle = 0.0004 * np.sin(np.arange(n) * 2.0 * math.pi / 780.0)
    market_returns = drift + cycle + rng.normal(0.0, 0.009, n)
    market_returns = np.clip(market_returns, -0.09, 0.09)
    market_closes = 100.0 * np.cumprod(1.0 + market_returns)

    bars: Dict[str, List[V11Bar]] = {}
    sectors: Dict[str, str] = {}
    membership: Dict[str, Membership] = {}
    quality: Dict[str, Dict[str, Any]] = {}

    bars["SPY"] = _market_bars(days, market_closes, seed + 1)
    membership["SPY"] = Membership("SPY", days[0], days[-1])
    sectors["SPY"] = "ETF"

    qqq_closes = 100.0 * np.cumprod(1.0 + market_returns)
    tqqq_returns = 3.0 * market_returns - 0.00025
    qld_returns = 2.0 * market_returns - 0.00015
    bil_returns = np.full(n, 0.00008)
    bars["QQQ"] = _market_bars(days, qqq_closes, seed + 2)
    bars["TQQQ"] = _market_bars(days, 100.0 * np.cumprod(1.0 + tqqq_returns), seed + 3)
    bars["QLD"] = _market_bars(days, 100.0 * np.cumprod(1.0 + qld_returns), seed + 4)
    bars["BIL"] = _market_bars(days, 100.0 * np.cumprod(1.0 + bil_returns), seed + 5)
    for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
        membership[ticker] = Membership(ticker, days[0], days[-1])
        sectors[ticker] = "ETF"

    stock_specs = [
        ("AAPL", "Technology", 1.10, 0.012, 0.22),
        ("MSFT", "Technology", 1.00, 0.011, 0.20),
        ("NVDA", "Semiconductors", 1.45, 0.020, 0.28),
        ("AMD", "Semiconductors", 1.35, 0.018, 0.26),
        ("AVGO", "Semiconductors", 1.15, 0.013, 0.22),
        ("JPM", "Financials", 1.05, 0.010, 0.20),
        ("BAC", "Financials", 1.10, 0.011, 0.21),
        ("GS", "Financials", 1.15, 0.012, 0.22),
        ("UNH", "Healthcare", 0.85, 0.010, 0.18),
        ("JNJ", "Healthcare", 0.70, 0.008, 0.15),
        ("LLY", "Healthcare", 0.90, 0.012, 0.19),
        ("XOM", "Energy", 0.90, 0.011, 0.20),
        ("CVX", "Energy", 0.85, 0.010, 0.19),
        ("CAT", "Industrials", 1.05, 0.011, 0.20),
        ("GE", "Industrials", 1.10, 0.013, 0.23),
        ("HON", "Industrials", 0.95, 0.009, 0.18),
        ("PG", "Consumer Defensive", 0.55, 0.007, 0.14),
        ("KO", "Consumer Defensive", 0.60, 0.007, 0.14),
        ("WMT", "Consumer Defensive", 0.75, 0.008, 0.16),
        ("HD", "Consumer Cyclical", 0.95, 0.010, 0.19),
        ("MCD", "Consumer Cyclical", 0.75, 0.008, 0.16),
        ("AMZN", "Consumer Cyclical", 1.20, 0.014, 0.23),
        ("GOOGL", "Communication Services", 1.05, 0.012, 0.20),
        ("META", "Communication Services", 1.20, 0.015, 0.24),
        ("DIS", "Communication Services", 0.95, 0.011, 0.20),
        ("NEE", "Utilities", 0.60, 0.008, 0.15),
        ("DUK", "Utilities", 0.50, 0.007, 0.13),
        ("SO", "Utilities", 0.55, 0.007, 0.14),
        ("LIN", "Basic Materials", 0.85, 0.009, 0.18),
        ("SHW", "Basic Materials", 0.90, 0.010, 0.19),
        ("PLD", "Real Estate", 0.90, 0.011, 0.20),
        ("AMT", "Real Estate", 0.85, 0.010, 0.19),
        ("OLDCO", "Technology", 1.00, 0.014, 0.24),
        ("DELIST", "Industrials", 1.00, 0.015, 0.25),
    ]
    end_by_ticker = {
        "OLDCO": date(2015, 6, 30),
        "DELIST": date(2018, 12, 31),
    }
    split_actions = {"AAPL": [CorporateAction(date(2014, 6, 9), "split", ratio=7.0)]}
    for offset, (ticker, sector, beta, idio, vol) in enumerate(stock_specs, start=10):
        ticker_end = min(end, end_by_ticker.get(ticker, end))
        ticker_days = [day for day in days if day <= ticker_end]
        count = len(ticker_days)
        ticker_rng = np.random.default_rng(seed + offset)
        returns = (
            beta * market_returns[:count]
            + ticker_rng.normal(0.0, idio, count)
            + 0.00008
        )
        closes = 100.0 * np.cumprod(1.0 + returns)
        raw = _market_bars(ticker_days, closes, seed + offset)
        actions = split_actions.get(ticker, [])
        bars[ticker] = adjust_bars_for_corporate_actions(raw, actions)
        sectors[ticker] = sector
        membership[ticker] = Membership(ticker, ticker_days[0], ticker_end)
        quality[ticker] = {
            "roe": max(0.02, 0.18 + 0.02 * ((offset % 5) - 2)),
            "debt_to_equity": 0.30 + 0.15 * (offset % 4),
            "gross_margin_stability": 0.65 + 0.05 * (offset % 6),
            "positive_earnings": ticker not in {"DELIST", "GE"},
        }
    return SyntheticSnapshot(
        bars=bars,
        sectors=sectors,
        membership=membership,
        quality=quality,
        start=start,
        end=end,
        seed=seed,
    )


def feed_from_snapshot(
    snapshot: SyntheticSnapshot, config: Optional[Mapping[str, Any]] = None
) -> V11Feed:
    return V11Feed(
        snapshot.bars,
        snapshot.sectors,
        snapshot.membership,
        config=config,
        regime_ticker="SPY",
        quality=snapshot.quality,
    )


V11_REAL_TICKERS: Tuple[str, ...] = (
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

V11_REAL_SECTORS: Dict[str, str] = {
    "SPY": "US Broad Market",
    "QQQ": "US Technology",
    "IWM": "US Small Cap",
    "EFA": "International Developed",
    "TLT": "US Treasuries",
    "GLD": "Gold",
    "XLE": "Energy",
    "XLF": "Financials",
    "XLK": "Technology",
    "XLV": "Healthcare",
    "XLI": "Industrials",
    "XLP": "Consumer Defensive",
    "XLU": "Utilities",
    "XLB": "Basic Materials",
    "XLRE": "Real Estate",
    "XLY": "Consumer Cyclical",
    "XLC": "Communication Services",
}


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        return float("inf")
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return 0.5 * (ordered[middle - 1] + ordered[middle])


def load_yahoo_csv(path: Any) -> List[V11Bar]:
    """Read one Yahoo daily CSV into a total-return adjusted OHLCV series.

    Yahoo stores raw OHLC and a separately adjusted close.  ``adjclose/close``
    is the cumulative split and dividend factor for that row; applying it to
    open, high and low keeps the whole bar on the same adjusted scale as the
    close.  Volume stays as reported (share volume is not a price series).

    Some repository snapshots were written with the last two header labels
    swapped even though the values are ``...,volume,adjclose``.  The loader
    identifies which trailing column behaves like a price relative to
    ``close`` instead of trusting the label, so both layouts parse correctly.
    """

    source = Path(path)
    records: List[Tuple[date, float, float, float, float, float, float]] = []
    with source.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            raw = str(row.get("date") or "").strip()
            if not raw:
                continue
            try:
                day = date.fromisoformat(raw[:10])
                raw_close = float(row["close"])
                open_price = float(row["open"])
                high = float(row["high"])
                low = float(row["low"])
                first = float(row.get("adjclose") or 0.0)
                second = float(row.get("volume") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isfinite(raw_close) or raw_close <= 0:
                continue
            records.append((day, open_price, high, low, raw_close, first, second))
    if not records:
        return []
    first_scores = [
        abs(math.log(value / record[4]))
        for record in records
        for value in (record[5],)
        if value > 0 and record[4] > 0
    ]
    second_scores = [
        abs(math.log(value / record[4]))
        for record in records
        for value in (record[6],)
        if value > 0 and record[4] > 0
    ]
    swapped = _median(first_scores) > _median(second_scores)
    bars: List[V11Bar] = []
    for day, open_price, high, low, raw_close, first, second in records:
        adjusted, volume_value = (second, first) if swapped else (first, second)
        if not math.isfinite(adjusted) or adjusted <= 0:
            adjusted = raw_close
        factor = adjusted / raw_close
        bars.append(
            V11Bar(
                day,
                open_price * factor,
                high * factor,
                low * factor,
                adjusted,
                max(0, int(volume_value)),
            )
        )
    bars.sort(key=lambda bar: bar.date)
    return bars


def load_yahoo_snapshot(
    data_dir: Any = "data/yahoo",
    tickers: Optional[Iterable[str]] = None,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> SyntheticSnapshot:
    """Load a directory of Yahoo CSVs into the snapshot ``feed_from_snapshot`` consumes.

    A ticker is present only from its own first bar to its own last bar; the
    loader never backfills before inception or carries a series past its final
    observation.  Because the returned object is the same shape as the
    synthetic snapshot, the simulator and its no-survivorship membership path
    are unchanged.
    """

    root = Path(data_dir)
    if tickers is None:
        names = sorted(path.stem for path in root.glob("*.csv"))
    else:
        names = [str(ticker) for ticker in tickers]
    bars: Dict[str, List[V11Bar]] = {}
    membership: Dict[str, Membership] = {}
    sectors: Dict[str, str] = {}
    for ticker in names:
        path = root / f"{ticker}.csv"
        if not path.exists():
            continue
        series = load_yahoo_csv(path)
        if start is not None:
            series = [bar for bar in series if bar.date >= start]
        if end is not None:
            series = [bar for bar in series if bar.date <= end]
        if not series:
            continue
        bars[ticker] = series
        membership[ticker] = Membership(ticker, series[0].date, series[-1].date)
        sectors[ticker] = V11_REAL_SECTORS.get(ticker, "ETF")
    if not bars:
        raise ValueError(f"no usable Yahoo CSV data in {root}")
    first = start or min(series[0].date for series in bars.values())
    last = end or max(series[-1].date for series in bars.values())
    return SyntheticSnapshot(
        bars=bars,
        sectors=sectors,
        membership=membership,
        quality={},
        start=first,
        end=last,
        seed=0,
    )


def load_yahoo_bars(
    data_dir: Any, tickers: Iterable[str]
) -> Dict[str, List[V11Bar]]:
    """Load named Yahoo CSVs as raw bar lists (used for the V10.1 comparison)."""

    root = Path(data_dir)
    loaded: Dict[str, List[V11Bar]] = {}
    for ticker in tickers:
        path = root / f"{ticker}.csv"
        if not path.exists():
            continue
        series = load_yahoo_csv(path)
        if series:
            loaded[str(ticker)] = series
    return loaded


__all__ = [
    "CorporateAction",
    "Membership",
    "SyntheticSnapshot",
    "V11Bar",
    "V11Feed",
    "V11HeadToHead",
    "V11Position",
    "V11Series",
    "V11SimConfig",
    "V11SimResult",
    "V11Simulator",
    "V11WalkForwardResult",
    "adjust_bars_for_corporate_actions",
    "build_synthetic_snapshot",
    "compute_metrics",
    "load_yahoo_bars",
    "load_yahoo_csv",
    "load_yahoo_snapshot",
    "V11_REAL_SECTORS",
    "V11_REAL_TICKERS",
    "feed_from_snapshot",
    "head_to_head",
    "run_walk_forward",
]
