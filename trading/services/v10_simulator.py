"""Event-driven backtest host for Strategy V10.

The simulator owns the clock and the accounting, the strategy owns the
decision.  A decision made from session ``N``'s close is
executed at session ``N+1``'s open — structurally, because ``pending`` is only
ever consumed on the session after it was produced.

Per-session timeline for session ``t``:

1. mark positions at ``t``'s open
2. reconcile to the targets produced at the close of ``t-1``
3. mark at ``t``'s close
4. record equity and the decision for ``t+1``

Because V10 never exceeds 1.0x account gross (leverage lives inside the fund),
a debit cash balance cannot occur; margin interest is therefore exactly zero
and is asserted rather than accrued.  Costs come from the shared
:class:`trading.services.execution_costs.CostModel`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from trading.services.strategy_v10 import (
    DEFAULT_V10_CONFIG,
    V10Decision,
    V10Frame,
    V10State,
    generate_v10_decision,
)
from trading.services.execution_costs import CostModel

MONEY = Decimal("0.01")
# Per-share prices are kept at micro-cent precision.  A split/dividend adjusted
# series quotes far below a dollar in the 2010s, where rounding the mark to a
# cent would misstate equity by almost a percent.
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


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------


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


class V10Series:
    """One fund's bars plus the indicators V10 reads, computed once."""

    def __init__(self, ticker: str, bars: Sequence[Any]):
        self.ticker = ticker
        ordered = sorted(bars, key=lambda bar: bar.date)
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
        self.sma_fast = _rolling_mean(self.close, 50)
        self.sma_slow = _rolling_mean(self.close, 200)
        self.high252 = np.full(n, np.nan)
        if n >= 252:
            for index in range(251, n):
                self.high252[index] = float(
                    np.max(self.close[index - 251 : index + 1])
                )
        self.adv20 = _rolling_mean(self.close * self.volume.astype(float), 20)

        log_returns = np.full(n, np.nan)
        if n > 1:
            with np.errstate(divide="ignore", invalid="ignore"):
                log_returns[1:] = np.diff(np.log(self.close))
        self.vol20 = self._annualised_vol(log_returns, 20)
        self.vol60 = self._annualised_vol(log_returns, 60)

        # 2-day RSI on simple average gains/losses.
        self.rsi2 = np.full(n, 50.0)
        if n > 2:
            deltas = np.diff(self.close)
            gains = np.concatenate(([0.0], np.maximum(deltas, 0.0)))
            losses = np.concatenate(([0.0], np.maximum(-deltas, 0.0)))
            avg_gain = _rolling_mean(gains, 2)
            avg_loss = _rolling_mean(losses, 2)
            span = avg_gain + avg_loss
            with np.errstate(divide="ignore", invalid="ignore"):
                self.rsi2 = np.where(span > 0, 100.0 * avg_gain / span, 50.0)

    @staticmethod
    def _annualised_vol(log_returns: np.ndarray, window: int) -> np.ndarray:
        n = len(log_returns)
        out = np.full(n, np.nan)
        if n <= window:
            return out
        body = log_returns[1:]
        std = _rolling_std(body, window)
        out[1:] = std * math.sqrt(TRADING_DAYS)
        return out

    def __len__(self) -> int:
        return len(self.dates)


class V10Feed:
    """Point-in-time frame builder for the V10 ETF universe."""

    def __init__(
        self,
        bars_by_ticker: Mapping[str, Sequence[Any]],
        config: Optional[Mapping[str, Any]] = None,
        *,
        regime_ticker: str = "QQQ",
    ):
        merged = dict(DEFAULT_V10_CONFIG)
        if config:
            merged.update(dict(config))
        self.config = merged
        self.regime_ticker = regime_ticker
        self.series: Dict[str, V10Series] = {
            ticker: V10Series(ticker, bars)
            for ticker, bars in bars_by_ticker.items()
            if bars
        }
        self.regime_series = self.series.get(regime_ticker)
        if self.regime_series is None:
            raise ValueError(f"missing regime series ({regime_ticker})")
        self._frame_cache: Dict[date, V10Frame] = {}

    # -- helpers -----------------------------------------------------------

    def sessions_between(
        self, start: date, end: date, *, calendar: str = "regime"
    ) -> List[date]:
        """Sessions to run, in ascending order.

        The strategy can only be evaluated on sessions the *regime* fund
        actually traded: a date that exists only in another series (a stale or
        extra bar in BIL/SPY) is not a V10 session and must never produce a
        decision.  Passing ``calendar="union"`` keeps the old union-of-series
        behaviour for diagnostics that deliberately want every date.
        """

        if calendar == "regime":
            return [day for day in self.regime_series.dates if start <= day <= end]
        if calendar != "union":
            raise ValueError(
                f"unknown session calendar {calendar!r}; expected 'regime' or 'union'"
            )
        days = set()
        for series in self.series.values():
            for day in series.dates:
                if start <= day <= end:
                    days.add(day)
        return sorted(days)

    def bar(self, ticker: str, session: date) -> Optional[Any]:
        series = self.series.get(ticker)
        if series is None:
            return None
        index = series.position.get(session)
        if index is None:
            return None
        return _SimpleBar(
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
        if index is None:
            return None
        return float(series.close[index])

    def adv_before(self, ticker: str, session: date) -> float:
        series = self.series.get(ticker)
        if series is None:
            return 0.0
        index = series.position.get(session)
        if index is None:
            return 0.0
        value = float(series.adv20[max(0, index - 1)])
        if math.isfinite(value) and value > 0:
            return value
        # Not enough history for a 20-day average: fall back to this bar's own
        # dollar volume rather than pretending the fund is illiquid.
        return float(series.close[index]) * float(series.volume[index])

    def volume_before(self, ticker: str, session: date) -> float:
        """Prior-session share volume, known before the current open.

        The execution cap must not use the current session's full volume: that
        number is only known at the close, while the order is filled at the
        open.  Use the immediately preceding session's volume instead.
        """

        series = self.series.get(ticker)
        if series is None:
            return 0.0
        index = series.position.get(session)
        if index is None or index <= 0:
            return 0.0
        return float(series.volume[index - 1])


    # -- frame -------------------------------------------------------------

    def frame(self, as_of: date) -> Optional[V10Frame]:
        cached = self._frame_cache.get(as_of)
        if cached is not None:
            return cached
        series = self.regime_series
        index = series.position.get(as_of)
        if index is None:
            return None
        min_history = max(0, int(self.config["min_history"]))
        # ``min_history`` is the number of stored sessions required, so the
        # last of those sessions (index min_history - 1) already has a
        # complete SMA200/vol window.  Requiring index >= min_history made a
        # 200-row history wait for a 201st bar.
        if index < min_history - 1:
            return None
        slow = float(series.sma_slow[index])
        fast = float(series.sma_fast[index])
        vol20 = float(series.vol20[index])
        vol60 = float(series.vol60[index])
        if not (math.isfinite(vol20) and vol20 > 0):
            vol20 = vol60 if math.isfinite(vol60) and vol60 > 0 else 0.0
        close = float(series.close[index])
        high252 = float(series.high252[index]) if index >= 251 else float("nan")
        ret20 = (
            close / float(series.close[index - 20]) - 1.0
            if index >= 20 and float(series.close[index - 20]) > 0
            else 0.0
        )
        ready = (
            math.isfinite(slow)
            and slow > 0
            and math.isfinite(close)
            and close > 0
            and vol20 > 0
        )
        def_ticker = str(self.config.get("risk_off_asset") or "")
        def_above = False
        if def_ticker and def_ticker != str(self.config["cash_asset"]):
            sleeve = self.series.get(def_ticker)
            sleeve_index = sleeve.position.get(as_of) if sleeve is not None else None
            if sleeve_index is not None and sleeve_index >= 199:
                sleeve_close = float(sleeve.close[sleeve_index])
                sleeve_sma = float(sleeve.sma_slow[sleeve_index])
                def_above = bool(
                    math.isfinite(sleeve_sma)
                    and sleeve_sma > 0
                    and sleeve_close > sleeve_sma
                )
        frame = V10Frame(
            as_of=as_of,
            qqq_close=close,
            qqq_sma_fast=fast if math.isfinite(fast) else slow,
            qqq_sma_slow=slow if math.isfinite(slow) else 0.0,
            qqq_vol20=vol20,
            qqq_vol60=vol60 if math.isfinite(vol60) else vol20,
            qqq_rsi=float(series.rsi2[index]),
            qqq_ret20=ret20,
            qqq_dist_high=(
                close / high252 - 1.0 if math.isfinite(high252) and high252 > 0 else 0.0
            ),
            ready=bool(ready),
            def_ticker=def_ticker,
            def_above_slow=def_above,
        )
        self._frame_cache[as_of] = frame
        return frame


@dataclass(frozen=True)
class _SimpleBar:
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------


@dataclass
class V10Position:
    ticker: str
    quantity: int
    entry_price: Decimal
    entry_date: date
    entry_session: int
    last_price: Decimal
    entry_fees: Decimal = Decimal("0.00")

    @property
    def notional(self) -> Decimal:
        return _money(self.last_price * Decimal(self.quantity))


@dataclass(frozen=True)
class V10SimConfig:
    initial_capital: Decimal = Decimal("250000")
    start: Optional[date] = None
    end: Optional[date] = None
    strategy_config: Mapping[str, Any] = field(
        default_factory=lambda: dict(DEFAULT_V10_CONFIG)
    )
    # The simulator is always fed a split/dividend adjusted series, so the
    # default fill tick must be the micro-cent one.  Leaving this at the live
    # one-cent tick would make a sub-dollar adjusted quote pay hundreds of bps
    # of fake rounding slippage (scorecard §14, bug 3).
    costs: CostModel = field(
        default_factory=lambda: CostModel(price_tick=Decimal("0.000001"))
    )
    max_participation: Decimal = Decimal("0.05")
    rebalance_band: float = 0.15
    min_trade_pct: float = 0.01
    benchmarks: Mapping[str, str] = field(
        default_factory=lambda: {"SPY": "SPY", "QQQ": "QQQ", "TQQQ": "TQQQ"}
    )


@dataclass
class V10SimResult:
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
    diagnostics: Dict[str, Any]


class V10Simulator:
    def __init__(
        self,
        feed: V10Feed,
        config: Optional[V10SimConfig] = None,
        decision_fn=None,
    ):
        self.feed = feed
        self.config = config or V10SimConfig()
        self.cfg = dict(DEFAULT_V10_CONFIG)
        self.cfg.update(dict(self.config.strategy_config))
        self.costs = self.config.costs
        self._decision_fn = decision_fn or (
            lambda frame, state: generate_v10_decision(frame, state, self.cfg)
        )
        self.initial_capital = _d(self.config.initial_capital)
        self.cash = self.initial_capital
        self.positions: Dict[str, V10Position] = {}
        self.trades: List[Dict[str, Any]] = []
        self.closed_trades: List[Dict[str, Any]] = []
        self.equity_curve: List[Dict[str, Any]] = []
        self.state = V10State()
        self.pending: Optional[V10Decision] = None
        self.peak_equity = self.initial_capital
        self.cost_totals = {
            "commission": Decimal("0.00"),
            "regulatory": Decimal("0.00"),
            "margin_interest": Decimal("0.00"),
            "slippage": Decimal("0.00"),
        }
        self._session_index = 0
        self._benchmark_start: Dict[str, float] = {}
        self._last_prices: Dict[str, float] = {}
        self.decision_errors: List[str] = []
        self.max_gross_seen = 0.0

    # -- accounting --------------------------------------------------------

    def _mark(self, session: date, *, at_open: bool = False) -> None:
        """Mark positions at a session's open or close.

        The pre-trade mark **must** be the open: the reconcile that follows
        fills at the open, so sizing off the close would quietly use the rest
        of the session's move to decide how many shares to buy at its start.
        """
        for position in self.positions.values():
            if at_open:
                bar = self.feed.bar(position.ticker, session)
                price = bar.open if bar is not None and bar.open > 0 else None
            else:
                price = self.feed.close(position.ticker, session)
            if price is not None and price > 0:
                position.last_price = _price(_d(price))

    def long_value(self) -> Decimal:
        total = Decimal("0.00")
        for position in self.positions.values():
            total += position.last_price * Decimal(position.quantity)
        return _money(total)

    def equity(self) -> Decimal:
        return _money(self.cash + self.long_value())

    # -- execution ---------------------------------------------------------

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
            # No prior-session volume means the tradable size is unknown at
            # this session's open.  Filling on the execution session's own
            # volume would be a look-ahead, so the order is refused instead.
            # (A missing bar skips the trade rather than inventing liquidity.)
            return 0
        cap = self.costs.volume_cap(cap_volume, self.config.max_participation)
        quantity = min(quantity, cap)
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
                self.positions[ticker] = V10Position(
                    ticker=ticker,
                    quantity=quantity,
                    entry_price=fill,
                    entry_date=session,
                    entry_session=self._session_index,
                    last_price=fill,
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

    # -- reconciliation ----------------------------------------------------

    def _reconcile(self, session: date, decision: V10Decision) -> None:
        equity_ref = float(self.equity())
        if equity_ref <= 0:
            return
        targets = {target.ticker: target for target in decision.targets}
        band = float(self.config.rebalance_band)
        min_notional = float(self.config.min_trade_pct) * equity_ref

        # 1. positions that are no longer wanted, or need trimming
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
                self._execute(
                    SELL, ticker, session, position.quantity, price, "EXIT"
                )
                continue
            want = max(0, int(target.weight * equity_ref / float(price)))
            if want >= position.quantity:
                continue
            delta = position.quantity - want
            held_notional = float(position.quantity) * float(price)
            reference_notional = max(
                target.weight * equity_ref, held_notional
            )
            if float(delta) * float(price) < band * reference_notional:
                continue
            self._execute(
                SELL,
                ticker,
                session,
                delta,
                price,
                "EXIT" if want == 0 else "TRIM",
            )

        # 2. entries and top-ups.  Each buy is capped by the settled cash left
        # at that moment: V10 must never run a debit balance, and a 0.3%
        # cushion absorbs the open-gap plus spread/impact on the fill itself.
        gross_cap = float(decision.gross_target) * equity_ref * 0.997
        # Size every buy at the worst-case fill: the model's widest half-spread
        # plus its full impact allowance plus one whole quoting tick.  A
        # cushion that is narrower than the tick would let the cent rounding of
        # a cheap quote eat the cash buffer and push the account into debit.
        worst_bps = float(
            self.costs.max_half_spread_bps + self.costs.impact_coefficient_bps
        ) / 10000.0
        for target in sorted(decision.targets, key=lambda t: t.weight, reverse=True):
            bar = self.feed.bar(target.ticker, session)
            if bar is None:
                continue
            price = _d(bar.open)
            if price <= 0:
                continue
            price_bound = 1.0 + worst_bps + float(self.costs.price_tick) / float(price)
            position = self.positions.get(target.ticker)
            held = position.quantity if position is not None else 0
            want = int(target.weight * equity_ref / (float(price) * price_bound))
            if want <= held:
                continue
            delta = want - held
            target_notional = target.weight * equity_ref
            if held > 0 and float(delta) * float(price) < band * target_notional:
                continue
            if held == 0 and target_notional < min_notional:
                continue
            room = min(gross_cap - float(self.long_value()), float(self.cash) * 0.997)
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

        gross = float(self.long_value() / max(self.equity(), Decimal("0.01")))
        if gross > self.max_gross_seen:
            self.max_gross_seen = gross

    # -- decision ----------------------------------------------------------

    def _decide(self, session: date) -> Optional[V10Decision]:
        frame = self.feed.frame(session)
        if frame is None:
            # A frame can only be missing inside a run for a warm-up session:
            # the simulator's clock is the regime fund's own calendar, so an
            # in-range session always has a frame.  Warm-up is expected, not a
            # decision error, and must not pollute the diagnostics count.
            index = self.feed.regime_series.position.get(session)
            min_history = max(0, int(self.cfg["min_history"]))
            if index is not None and index >= min_history - 1:
                self.decision_errors.append(f"{session}: no frame")
            decision = generate_v10_decision(None, self.state, self.cfg)
            self.state = decision.state
            return decision
        decision = self._decision_fn(frame, self.state)
        self.state = decision.state
        return decision

    # -- run ---------------------------------------------------------------

    def run(
        self, start: Optional[date] = None, end: Optional[date] = None
    ) -> V10SimResult:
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
                # Gross > 1.0x is the same fact as a negative cash balance, so
                # this single guard pins both invariants for every session.
                if self.cash < Decimal("-0.01"):
                    raise AssertionError(
                        f"{session}: debit cash balance {self.cash} after "
                        "reconcile; V10 must never exceed 1.0x gross"
                    )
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

            if index < len(sessions) - 1:
                self.pending = self._decide(session)

        if self.cash < Decimal("-0.01"):
            raise AssertionError(
                "V10 went to a debit cash balance; it must never exceed 1.0x gross"
            )
        return self._finalize(sessions)

    def _record(
        self,
        session: date,
        equity: Decimal,
        decision: Optional[V10Decision],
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
                ",".join(t.ticker for t in decision.targets)
                if decision is not None
                else ""
            ),
            "gross_target": decision.gross_target if decision is not None else 0.0,
            "qqq_vol20": decision.qqq_vol20 if decision is not None else 0.0,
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

    # -- results -----------------------------------------------------------

    def _finalize(self, sessions: Sequence[date]) -> V10SimResult:
        final_equity = _money(self.equity())
        if self.equity_curve:
            self.equity_curve[-1]["equity"] = float(final_equity)

        metrics = _metrics(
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
        gross_pnl = final_equity - self.initial_capital
        costs["pct_of_gross_pnl"] = (
            float(total / abs(gross_pnl) * Decimal("100")) if gross_pnl != 0 else 0.0
        )
        return V10SimResult(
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
                "cost_multiplier": str(getattr(self.costs, "_multiplier", "1.0")),
            },
        )


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _sharpe(daily: Sequence[float]) -> float:
    if len(daily) < 3:
        return 0.0
    mean = sum(daily) / len(daily)
    variance = sum((r - mean) ** 2 for r in daily) / len(daily)
    std = math.sqrt(variance)
    if std <= 0:
        return 0.0
    return mean / std * math.sqrt(252.0)


def _sortino(daily: Sequence[float]) -> float:
    downside = [r for r in daily if r < 0]
    if len(daily) < 3 or not downside:
        return 0.0
    mean = sum(daily) / len(daily)
    std = math.sqrt(sum(r * r for r in downside) / len(downside))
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


def _metrics(
    curve: Sequence[Dict[str, Any]],
    closed: Sequence[Dict[str, Any]],
    trades: Sequence[Dict[str, Any]],
    initial: float,
    final: float,
) -> Dict[str, Any]:
    values = [row["equity"] for row in curve] or [initial]
    total_return = final / initial - 1.0 if initial > 0 else 0.0
    years = max(len(values) - 1, 1) / 252.0
    cagr = (
        (final / initial) ** (1.0 / years) - 1.0 if initial > 0 and final > 0 else -1.0
    )
    daily = [
        values[i] / values[i - 1] - 1.0
        for i in range(1, len(values))
        if values[i - 1] > 0
    ]
    max_dd, dd_sessions = _drawdown(values)
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    traded = sum(abs(t["notional"]) for t in trades)
    avg_equity = sum(values) / len(values) if values else initial
    grosses = [row["gross_leverage"] for row in curve]
    vol = (
        math.sqrt(sum((r - sum(daily) / len(daily)) ** 2 for r in daily) / len(daily))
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
        "volatility_pct": round(vol, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "drawdown_sessions": dd_sessions,
        "win_rate_pct": round(100.0 * len(wins) / len(closed), 1) if closed else 0.0,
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
            sum(t["sessions_held"] for t in closed) / len(closed), 1
        )
        if closed
        else 0.0,
        "turnover_total": round(traded / avg_equity, 2) if avg_equity > 0 else 0.0,
        "turnover_annualized": round(
            (traded / avg_equity / years) if avg_equity > 0 and years > 0 else 0.0, 2
        ),
        "avg_gross_leverage": round(sum(grosses) / len(grosses), 2) if grosses else 0.0,
        "max_gross_leverage": round(max(grosses), 2) if grosses else 0.0,
        "avg_names": round(sum(row["positions"] for row in curve) / len(curve), 1)
        if curve
        else 0.0,
        "sessions": len(values),
        "exposure_days_pct": round(
            100.0 * sum(1 for g in grosses if g > 0.01) / len(grosses), 1
        )
        if grosses
        else 0.0,
    }


def _benchmark_metrics(
    curve: Sequence[Dict[str, Any]], config: V10SimConfig
) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for label in config.benchmarks:
        key = label.lower()
        values = [row.get(key, 0.0) for row in curve]
        values = [v for v in values if v > 0]
        if len(values) < 3:
            continue
        years = max(len(values) - 1, 1) / 252.0
        cagr = (values[-1] / values[0]) ** (1.0 / years) - 1.0 if years > 0 else 0.0
        daily = [
            values[i] / values[i - 1] - 1.0
            for i in range(1, len(values))
            if values[i - 1] > 0
        ]
        max_dd, _ = _drawdown(values)
        result[label] = {
            "total_return_pct": round((values[-1] / values[0] - 1.0) * 100.0, 2),
            "cagr_pct": round(cagr * 100.0, 2),
            "sharpe": round(_sharpe(daily), 2),
            "max_drawdown_pct": round(max_dd * 100.0, 2),
        }
    return result


def _attribution(curve: Sequence[Dict[str, Any]], key: str) -> Dict[str, Any]:
    buckets: Dict[str, Dict[str, float]] = {}
    for index in range(1, len(curve)):
        row = curve[index]
        pnl = row["equity"] - curve[index - 1]["equity"]
        label = str(row.get(key) or "UNKNOWN")
        bucket = buckets.setdefault(label, {"pnl": 0.0, "sessions": 0})
        bucket["pnl"] += pnl
        bucket["sessions"] += 1
    return {
        label: {"pnl": round(value["pnl"], 2), "sessions": value["sessions"]}
        for label, value in sorted(buckets.items())
    }


__all__ = [
    "V10Feed",
    "V10Position",
    "V10Series",
    "V10SimConfig",
    "V10SimResult",
    "V10Simulator",
]
