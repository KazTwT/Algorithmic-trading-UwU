#!/usr/bin/env python3
"""Strategy V18: custom composite + V6 lifecycle research engine.

This module is research-only.  It never places orders, reads credentials or
touches V10.1 / the execution path.  It reuses the pinned Yahoo snapshot loader
and the shared execution CostModel, then applies one a-priori configuration:

* 17-ETF real universe from ``data/yahoo``;
* SPY SMA200 + trailing 80th-percentile 20-session volatility regime gate;
* 0.45 * 126-session return + 0.30 * 63-session return + 0.25 * clipped trend;
* positive 126-session return required, top 8, inverse 20-session vol;
* 8 % / 20 % per-name bounds, 20 % portfolio vol target, 1.25x gross cap;
* V6 pyramid, breakeven ratchet, chandelier and hard stop;
* drawdown gross ladder 1.25 / 1.00 / 0.75 / 0.50 with one-step recovery.

Session-N close decisions execute at session-N+1 open.  All indicators are read
from bars at or before the decision close.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel  # noqa: E402
from trading.services.historical_simulator import (  # noqa: E402
    V11Feed,
    compute_metrics,
    feed_from_snapshot,
    load_yahoo_snapshot,
)

BUY = "BUY"
SELL = "SELL"
PRICE_TICK = Decimal("0.000001")
MONEY_TICK = Decimal("0.01")


def _d(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_TICK, rounding="ROUND_HALF_UP")


def _price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_TICK, rounding="ROUND_HALF_UP")


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class V18Config:
    start: date = date(2011, 1, 3)
    end: date = date(2026, 12, 2)
    initial_capital: Decimal = Decimal("250000")

    top_n: int = 8
    min_history: int = 200
    score_w126: float = 0.45
    score_w63: float = 0.30
    score_wtrend: float = 0.25

    vol_window: int = 20
    risk_vol_window: int = 20
    risk_vol_percentile_window: int = 252
    risk_vol_percentile: float = 0.80
    rebalance_weekday_anchor: int = 4  # Friday-anchored weekly refresh

    vol_target: float = 0.20
    assumed_correlation: float = 0.35
    name_floor: float = 0.08
    name_cap: float = 0.20
    sector_cap: float = 0.50
    gross_cap: float = 1.25
    base_ladder_gross: float = 1.25

    pyramid_thresholds: Tuple[float, ...] = (0.10, 0.20)
    pyramid_add_fraction: float = 0.25
    breakeven_gain: float = 0.08
    chandelier_atr_multiple: float = 3.0
    atr_window: int = 14
    hard_stop_pct: float = 0.15

    dd_step1: float = 0.08
    dd_step2: float = 0.14
    dd_step3: float = 0.20
    ladder_gross: Tuple[float, ...] = (1.25, 1.00, 0.75, 0.50)
    recovery_step: float = 0.05

    rebalance_band: float = 0.20
    min_trade_pct: float = 0.01
    max_participation: Decimal = Decimal("0.05")

    costs: CostModel = field(
        default_factory=lambda: CostModel(
            half_spread_bps=Decimal("5"),
            price_tick=PRICE_TICK,
        )
    )


@dataclass
class V18Position:
    ticker: str
    quantity: int
    original_entry_price: Decimal
    avg_entry_price: Decimal
    entry_date: date
    entry_session: int
    last_price: Decimal
    peak_close: float
    base_weight: float
    max_stage: int = 0
    sector: str = "Unknown"

    @property
    def notional(self) -> Decimal:
        return _money(self.last_price * Decimal(self.quantity))


@dataclass
class V18Result:
    start: date
    end: date
    sessions: int
    initial_capital: Decimal
    final_equity: Decimal
    metrics: Dict[str, Any]
    equity_curve: List[Dict[str, Any]]
    trades: List[Dict[str, Any]]
    closed_trades: List[Dict[str, Any]]
    costs: Dict[str, Any]
    yearly: Dict[str, Any]
    diagnostics: Dict[str, Any]


def bounded_normalise(
    values: Sequence[float], floor: float, cap: float, target: float = 1.0
) -> List[float]:
    """Normalise positive weights to ``target`` with per-item floor/cap bounds."""

    count = len(values)
    if count == 0:
        return []
    raw = [max(0.0, float(v)) for v in values]
    total = sum(raw)
    if total <= 0:
        raw = [1.0 / count] * count
        total = 1.0
    weights = [v / total * target for v in raw]
    fixed: Dict[int, float] = {}
    for _ in range(100):
        changed = False
        for index in range(count):
            if index in fixed:
                continue
            if weights[index] <= floor + 1e-12:
                weights[index] = floor
                fixed[index] = floor
                changed = True
            elif weights[index] >= cap - 1e-12:
                weights[index] = cap
                fixed[index] = cap
                changed = True
        free = [i for i in range(count) if i not in fixed]
        remaining = target - sum(fixed.values())
        if not free:
            break
        free_total = sum(weights[i] for i in free)
        if remaining <= 0 or free_total <= 0:
            for i in free:
                weights[i] = max(floor, remaining / len(free))
        else:
            for i in free:
                weights[i] = weights[i] / free_total * remaining
        if not changed:
            break
    # A final clip keeps a pathological tiny book inside the hard envelope.
    return [min(cap, max(floor if target > floor * count else 0.0, w)) for w in weights]


class V18CompositeEngine:
    def __init__(self, feed: V11Feed, config: Optional[V18Config] = None):
        self.feed = feed
        self.cfg = config or V18Config()
        self.costs = self.cfg.costs
        self.series = feed.series
        self.regime = feed.regime_series
        self._risk_p80 = self._expanding_percentile(
            self.regime.vol20,
            self.cfg.risk_vol_percentile_window,
            self.cfg.risk_vol_percentile,
        )

        self.cash = self.cfg.initial_capital
        self.positions: Dict[str, V18Position] = {}
        self.trades: List[Dict[str, Any]] = []
        self.closed_trades: List[Dict[str, Any]] = []
        self.equity_curve: List[Dict[str, Any]] = []
        self.cost_totals = {
            "commission": Decimal("0.00"),
            "regulatory": Decimal("0.00"),
            "margin_interest": Decimal("0.00"),
            "borrow": Decimal("0.00"),
            "slippage": Decimal("0.00"),
        }
        self._session_index = 0
        self._last_session: Optional[date] = None
        self._last_week: Optional[Tuple[int, int]] = None
        self._selection: Tuple[str, ...] = ()
        self._pending_weights: Dict[str, float] = {}
        self._pending_forced: set[str] = set()
        self.peak_equity = self.cfg.initial_capital
        self.peak_equity_float = float(self.cfg.initial_capital)
        self.ladder_step = 0
        self.ladder_trough = float(self.cfg.initial_capital)
        self._last_ladder_gross = float(self.cfg.base_ladder_gross)
        self._last_regime_mult = 1.0
        self.decision_errors: List[str] = []
        self.regime_counts: Dict[str, int] = {}
        self.max_gross_seen = 0.0

    # ------------------------------------------------------------------
    # indicators
    # ------------------------------------------------------------------
    @staticmethod
    def _expanding_percentile(values: np.ndarray, window: int, pct: float) -> np.ndarray:
        out = np.full(len(values), np.nan)
        for index, value in enumerate(values):
            if not _finite(value):
                continue
            start = max(0, index - window + 1)
            sample = values[start : index + 1]
            sample = sample[np.isfinite(sample)]
            if len(sample) >= 20:
                out[index] = float(np.percentile(sample, pct * 100.0))
        return out

    def _regime_multiplier(self, index: int) -> Tuple[float, str]:
        close = float(self.regime.close[index])
        sma200 = float(self.regime.sma200[index])
        vol20 = float(self.regime.vol20[index])
        p80 = float(self._risk_p80[index]) if _finite(self._risk_p80[index]) else float("nan")
        trend_ok = _finite(sma200) and sma200 > 0 and close > sma200
        vol_ok = _finite(vol20) and _finite(p80) and vol20 < p80
        if trend_ok and vol_ok:
            return 1.0, "RISK_ON"
        if trend_ok or vol_ok:
            return 0.5, "HALF"
        return 0.0, "CASH"

    def _score_row(self, ticker: str, session: date) -> Optional[Tuple[float, Dict[str, float]]]:
        series = self.series.get(ticker)
        if series is None:
            return None
        index = series.position.get(session)
        if index is None:
            return None
        close = float(series.close[index])
        sma200 = float(series.sma200[index])
        ret126 = float(series.returns[126][index])
        ret63 = float(series.returns[63][index])
        if not all(_finite(x) for x in (close, sma200, ret126, ret63)):
            return None
        if ret126 <= 0 or close <= 0 or sma200 <= 0:
            return None
        trend_raw = close / sma200 - 1.0
        trend = max(-1.0, min(1.0, trend_raw))
        score = (
            self.cfg.score_w126 * ret126
            + self.cfg.score_w63 * ret63
            + self.cfg.score_wtrend * trend
        )
        return score, {
            "ret126": ret126,
            "ret63": ret63,
            "trend": trend,
            "close": close,
            "vol20": float(series.vol20[index]) if _finite(series.vol20[index]) else 0.0,
            "vol63": float(series.vol63[index]) if _finite(series.vol63[index]) else 0.0,
        }

    def _select(self, session: date) -> Tuple[str, ...]:
        rows: List[Tuple[float, str]] = []
        for ticker in self.feed.active_tickers(session):
            got = self._score_row(ticker, session)
            if got is None:
                continue
            rows.append((got[0], ticker))
        rows.sort(key=lambda item: (-round(item[0], 12), item[1]))
        return tuple(ticker for _, ticker in rows[: self.cfg.top_n])

    def _realized_vol(self, tickers: Sequence[str], weights: Sequence[float], session: date) -> float:
        """Annualised ex-ante vol from trailing 63 daily log returns."""

        lookback = 63
        if not tickers:
            return 0.0
        series_list = [self.series[t] for t in tickers]
        indices = [s.position.get(session) for s in series_list]
        usable = all(idx is not None and idx - lookback >= 0 for idx in indices)
        if not usable:
            vols = []
            for ticker, idx in zip(tickers, indices):
                if idx is None:
                    vols.append(0.20)
                else:
                    value = self.series[ticker].vol20[idx]
                    vols.append(max(0.01, float(value)) if _finite(value) else 0.20)
            rho = self.cfg.assumed_correlation
            variance = 0.0
            for i, wi in enumerate(weights):
                variance += wi * wi * vols[i] * vols[i]
                for j, wj in enumerate(weights):
                    if i != j:
                        variance += wi * wj * vols[i] * vols[j] * rho
            return math.sqrt(max(0.0, variance))
        returns = []
        for series, idx in zip(series_list, indices):
            assert idx is not None
            start = idx - lookback
            closes = np.asarray(series.close[start : idx + 1], dtype=float)
            returns.append(np.diff(np.log(closes)))
        matrix = np.vstack(returns)
        w = np.asarray(weights, dtype=float)
        if matrix.shape[0] < 2:
            vol = float(np.std(matrix[0]) * math.sqrt(252.0))
            return abs(float(w[0])) * vol
        cov = np.cov(matrix) * 252.0
        cov = np.atleast_2d(cov)
        variance = float(w @ cov @ w)
        return math.sqrt(max(0.0, variance))

    def _ladder_update(self, equity: float) -> float:
        if equity > self.peak_equity_float:
            self.peak_equity_float = equity
        dd = 1.0 - equity / self.peak_equity_float if self.peak_equity_float > 0 else 0.0
        target_step = 0
        if dd >= self.cfg.dd_step3:
            target_step = 3
        elif dd >= self.cfg.dd_step2:
            target_step = 2
        elif dd >= self.cfg.dd_step1:
            target_step = 1

        if target_step > self.ladder_step:
            self.ladder_step = target_step
            self.ladder_trough = equity
        elif self.ladder_step > 0 and equity >= self.ladder_trough * (1.0 + self.cfg.recovery_step):
            self.ladder_step -= 1
            self.ladder_trough = equity
        gross = self.cfg.ladder_gross[min(self.ladder_step, len(self.cfg.ladder_gross) - 1)]
        self._last_ladder_gross = gross
        return gross

    # ------------------------------------------------------------------
    # accounting
    # ------------------------------------------------------------------
    def _mark(self, session: date, *, at_open: bool = False) -> None:
        for position in self.positions.values():
            bar = self.feed.bar(position.ticker, session)
            if bar is None:
                continue
            price = bar.open if at_open else bar.close
            if price and price > 0:
                position.last_price = _price(_d(price))
                if not at_open and price > position.peak_close:
                    position.peak_close = float(price)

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
        if self.cash < Decimal("0.00"):
            interest = self.costs.margin_interest(-self.cash, calendar_days)
            if interest > 0:
                self.cash -= interest
                self.cost_totals["margin_interest"] += interest

    def _execute(
        self, side: str, ticker: str, session: date, quantity: int, reference: Decimal, reason: str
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
        quantity = min(quantity, self.costs.volume_cap(cap_volume, self.cfg.max_participation))
        if quantity <= 0:
            return 0
        is_buy = side == BUY
        adv = _d(round(self.feed.adv_before(ticker, session), 2))
        fill = self.costs.execution_price(reference, is_buy=is_buy, shares=quantity, adv_usd=adv)
        if fill <= 0:
            return 0
        notional = _money(fill * Decimal(quantity))
        commission = self.costs.commission(quantity)
        regulatory = Decimal("0.00") if is_buy else self.costs.regulatory_fees(shares=quantity, price=fill)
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
                    position.avg_entry_price * Decimal(position.quantity) + fill * Decimal(quantity)
                ) / Decimal(total)
                position.avg_entry_price = _price(blended)
                position.quantity = total
            else:
                self.positions[ticker] = V18Position(
                    ticker=ticker,
                    quantity=quantity,
                    original_entry_price=fill,
                    avg_entry_price=fill,
                    entry_date=session,
                    entry_session=self._session_index,
                    last_price=fill,
                    peak_close=float(fill),
                    base_weight=0.0,
                    sector=self.feed.sectors.get(ticker, "Unknown"),
                )
        else:
            assert position is not None
            self.cash += notional - fees
            realized = (fill - position.avg_entry_price) * Decimal(quantity) - fees
            entry_notional = position.avg_entry_price * Decimal(quantity)
            self.closed_trades.append(
                {
                    "ticker": ticker,
                    "side": "LONG",
                    "entry_date": position.entry_date,
                    "exit_date": session,
                    "sessions_held": self._session_index - position.entry_session,
                    "quantity": quantity,
                    "entry_price": float(position.avg_entry_price),
                    "exit_price": float(fill),
                    "entry_notional": float(entry_notional),
                    "pnl": float(_money(realized)),
                    "pnl_pct": float(realized / entry_notional) if entry_notional > 0 else 0.0,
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

    # ------------------------------------------------------------------
    # signals / targets
    # ------------------------------------------------------------------
    def _desired_targets(self, session: date) -> Tuple[Dict[str, float], Dict[str, str]]:
        regime_index = self.regime.position[session]
        regime_mult, regime_label = self._regime_multiplier(regime_index)
        self._last_regime_mult = regime_mult
        equity = float(self.equity())
        ladder_gross = self._ladder_update(equity)

        week = session.isocalendar()[:2]
        if self._last_week != week:
            self._selection = self._select(session)
            self._last_week = week
        selected = list(self._selection)

        forced: Dict[str, str] = {}
        for ticker, position in self.positions.items():
            series = self.series.get(ticker)
            index = series.position.get(session) if series is not None else None
            if index is None:
                continue
            close = float(series.close[index])
            if close <= 0:
                continue
            if close > position.peak_close:
                position.peak_close = close
            gain = close / float(position.original_entry_price) - 1.0
            stage = 0
            for threshold in self.cfg.pyramid_thresholds:
                if gain >= threshold:
                    stage += 1
            position.max_stage = max(position.max_stage, stage)

            atr = float(series.atr14[index]) if _finite(series.atr14[index]) else 0.0
            hard_stop = float(position.original_entry_price) * (1.0 - self.cfg.hard_stop_pct)
            chandelier = position.peak_close - self.cfg.chandelier_atr_multiple * atr if atr > 0 else -math.inf
            breakeven = (
                float(position.original_entry_price)
                if position.peak_close / float(position.original_entry_price) - 1.0 >= self.cfg.breakeven_gain
                else -math.inf
            )
            stop = max(hard_stop, chandelier, breakeven)
            if close <= stop:
                forced[ticker] = "chandelier" if stop == chandelier else "breakeven" if stop == breakeven else "hard_stop"

        if regime_mult <= 0:
            return {}, forced

        # Inverse-vol equal-risk allocation among the selected names.
        candidates: List[Tuple[str, float]] = []
        for ticker in selected:
            if ticker in forced:
                continue
            series = self.series.get(ticker)
            index = series.position.get(session) if series is not None else None
            if series is None or index is None:
                continue
            vol = float(series.vol20[index]) if _finite(series.vol20[index]) else 0.0
            if vol <= 0:
                vol = float(series.vol63[index]) if _finite(series.vol63[index]) else 0.20
            candidates.append((ticker, max(0.01, vol)))
        if not candidates:
            return {}, forced
        tickers = [t for t, _ in candidates]
        vols = [v for _, v in candidates]
        base = bounded_normalise(
            [1.0 / v for v in vols], self.cfg.name_floor, self.cfg.name_cap, 1.0
        )
        gross_budget = max(0.0, min(self.cfg.gross_cap, regime_mult * ladder_gross))

        # Scale the whole book down if trailing realised vol exceeds the target.
        abs_weights = [w * gross_budget for w in base]
        est_vol = self._realized_vol(tickers, abs_weights, session)
        if est_vol > self.cfg.vol_target > 0:
            scale = self.cfg.vol_target / est_vol
            abs_weights = [w * scale for w in abs_weights]
            gross_budget *= scale

        targets: Dict[str, float] = {}
        for ticker, weight in zip(tickers, abs_weights):
            weight = min(self.cfg.name_cap, weight)
            if weight > 0:
                targets[ticker] = weight

        # V6 pyramid: add 0.25x of the original tranche at +10 % and +20 %,
        # never above the per-name cap or the regime/ladder gross budget.
        for ticker, weight in list(targets.items()):
            position = self.positions.get(ticker)
            if position is None or position.max_stage <= 0:
                continue
            extra = position.base_weight * self.cfg.pyramid_add_fraction * position.max_stage
            targets[ticker] = min(self.cfg.name_cap, weight + extra)

        total = sum(targets.values())
        cap_total = min(self.cfg.gross_cap, max(0.0, regime_mult * ladder_gross))
        if total > cap_total and total > 0:
            factor = cap_total / total
            targets = {ticker: weight * factor for ticker, weight in targets.items()}

        # Sector cap 50 % of equity.
        by_sector: Dict[str, List[str]] = {}
        for ticker in targets:
            by_sector.setdefault(self.feed.sectors.get(ticker, "Unknown"), []).append(ticker)
        for portfolio_sector, names in by_sector.items():
            total_sector = sum(targets[t] for t in names)
            if total_sector > self.cfg.sector_cap and total_sector > 0:
                factor = self.cfg.sector_cap / total_sector
                for ticker in names:
                    targets[ticker] *= factor
        return targets, forced

    # ------------------------------------------------------------------
    # execution
    # ------------------------------------------------------------------
    def _reconcile(self, session: date) -> None:
        equity_ref = float(self.equity())
        if equity_ref <= 0:
            return
        targets = dict(self._pending_weights)
        forced = set(self._pending_forced)
        band = self.cfg.rebalance_band
        min_notional = self.cfg.min_trade_pct * equity_ref

        # Sells first: forced exits, dropped names, then band trims.
        for ticker in list(self.positions):
            position = self.positions[ticker]
            bar = self.feed.bar(ticker, session)
            if bar is None:
                continue
            price = _d(bar.open)
            if price <= 0:
                continue
            target_weight = targets.get(ticker, 0.0)
            if ticker in forced or target_weight <= 0:
                self._execute(SELL, ticker, session, position.quantity, price, "STOP" if ticker in forced else "EXIT")
                continue
            want = max(0, int(target_weight * equity_ref / float(price)))
            if want >= position.quantity:
                continue
            delta = position.quantity - want
            held_notional = float(position.quantity) * float(price)
            reference_notional = max(target_weight * equity_ref, held_notional)
            if float(delta) * float(price) < band * reference_notional:
                continue
            self._execute(SELL, ticker, session, delta, price, "TRIM")

        # Buys second, largest target first so the strongest names get room.
        gross_cap = min(self.cfg.gross_cap, sum(targets.values())) * equity_ref
        worst_bps = float(self.costs.max_half_spread_bps + self.costs.impact_coefficient_bps) / 10000.0
        for ticker in sorted(targets, key=lambda t: targets[t], reverse=True):
            if ticker in forced:
                continue
            target_weight = targets[ticker]
            if target_weight <= 0:
                continue
            bar = self.feed.bar(ticker, session)
            if bar is None:
                continue
            price = _d(bar.open)
            if price <= 0:
                continue
            position = self.positions.get(ticker)
            held = position.quantity if position is not None else 0
            price_bound = 1.0 + worst_bps + float(self.costs.price_tick) / float(price)
            want = int(target_weight * equity_ref / (float(price) * price_bound))
            if want <= held:
                continue
            delta = want - held
            target_notional = target_weight * equity_ref
            if held > 0 and float(delta) * float(price) < band * target_notional:
                continue
            if held == 0 and target_notional < min_notional:
                continue
            gross_room = max(0.0, gross_cap - float(self.long_value()))
            room = min(gross_room, float(self.cash) * 0.997) if sum(targets.values()) <= 1.0 + 1e-12 else gross_room
            if room <= 0:
                continue
            quantity = min(delta, int(room / (float(price) * price_bound)))
            if quantity <= 0:
                continue

            before_qty = held
            filled = self._execute(BUY, ticker, session, quantity, price, "ENTRY" if held == 0 else "ADD")
            if filled > 0:
                position = self.positions.get(ticker)
                if position is not None and before_qty == 0:
                    position.base_weight = float(filled) * float(price) / equity_ref

        # Hard gross guard: fills can gap above the target by a few bps, so
        # trim the largest line back to the regime/ladder target at this open.
        cap = min(self.cfg.gross_cap, max(0.0, sum(targets.values())))
        for _ in range(20):
            equity = self.equity()
            gross = float(self.long_value() / max(equity, Decimal("0.01")))
            if gross <= cap + 1e-9:
                break
            if not self.positions:
                break
            ticker, position = max(
                self.positions.items(),
                key=lambda item: float(item[1].last_price * Decimal(item[1].quantity)),
            )
            bar = self.feed.bar(ticker, session)
            if bar is None or bar.open <= 0:
                break
            price = _d(bar.open)
            excess = float(self.long_value() - equity * Decimal(str(cap)))
            quantity = int(excess / (float(price) * (1.0 + worst_bps))) + 1
            quantity = min(max(1, quantity), position.quantity)
            self._execute(SELL, ticker, session, quantity, price, "TRIM")

        gross = float(self.long_value() / max(self.equity(), Decimal("0.01")))
        if gross > self.max_gross_seen:
            self.max_gross_seen = gross

    def run(self) -> V18Result:
        sessions = self.feed.sessions_between(self.cfg.start, self.cfg.end)
        if not sessions:
            raise ValueError("no sessions in the requested window")
        benchmark_start = self.feed.close("SPY", sessions[0]) or 0.0
        for index, session in enumerate(sessions):
            self._session_index = index
            self._mark(session, at_open=True)
            if self._pending_weights or self._pending_forced or self.positions:
                self._reconcile(session)
            self._accrue_margin(session)
            self._mark(session)
            equity = self.equity()
            if equity > self.peak_equity:
                self.peak_equity = equity
            drawdown = (
                (self.peak_equity - equity) / self.peak_equity if self.peak_equity > 0 else Decimal("0.00")
            )
            drawdown = max(Decimal("0.00"), drawdown)
            label = self._last_regime_mult and ("RISK_ON" if self._last_regime_mult >= 1.0 else "HALF" if self._last_regime_mult > 0 else "CASH") or "CASH"
            self.regime_counts[label] = self.regime_counts.get(label, 0) + 1
            row: Dict[str, Any] = {
                "date": session,
                "equity": float(equity),
                "cash": float(_money(self.cash)),
                "long_value": float(self.long_value()),
                "gross_leverage": float(self.long_value() / equity) if equity > 0 else 0.0,
                "positions": len(self.positions),
                "regime": label,
                "gross_target": sum(self._pending_weights.values()),
                "brake_multiplier": self._last_ladder_gross,
                "drawdown": float(drawdown),
            }
            spy_close = self.feed.close("SPY", session)
            if benchmark_start > 0 and spy_close:
                row["spy"] = float(self.cfg.initial_capital) * (spy_close / benchmark_start)
            self.equity_curve.append(row)

            if index < len(sessions) - 1:
                targets, forced = self._desired_targets(session)
                self._pending_weights = targets
                self._pending_forced = set(forced)

        return self._finalize(sessions)

    def _finalize(self, sessions: Sequence[date]) -> V18Result:
        final_equity = _money(self.equity())
        if self.equity_curve:
            self.equity_curve[-1]["equity"] = float(final_equity)
        metrics = compute_metrics(
            self.equity_curve,
            self.closed_trades,
            self.trades,
            float(self.cfg.initial_capital),
            float(final_equity),
        )
        yearly = _yearly(self.equity_curve)
        total_cost = sum(self.cost_totals.values())
        costs = {key: float(value) for key, value in self.cost_totals.items()}
        costs["total"] = float(total_cost)
        costs["pct_of_initial"] = (
            float(total_cost / self.cfg.initial_capital * Decimal("100"))
            if self.cfg.initial_capital > 0
            else 0.0
        )
        return V18Result(
            start=sessions[0],
            end=sessions[-1],
            sessions=len(sessions),
            initial_capital=self.cfg.initial_capital,
            final_equity=final_equity,
            metrics=metrics,
            equity_curve=self.equity_curve,
            trades=self.trades,
            closed_trades=self.closed_trades,
            costs=costs,
            yearly=yearly,
            diagnostics={
                "max_gross_leverage_seen": round(self.max_gross_seen, 4),
                "regime_counts": dict(self.regime_counts),
                "ladder_step_final": self.ladder_step,
                "decision_errors": len(self.decision_errors),
            },
        )


def _yearly(curve: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    grouped: Dict[int, List[Mapping[str, Any]]] = {}
    for row in curve:
        grouped.setdefault(row["date"].year, []).append(row)
    out: Dict[str, Any] = {}
    previous: Optional[float] = None
    for year in sorted(grouped):
        rows = grouped[year]
        start_equity = previous if previous is not None else float(rows[0]["equity"])
        end_equity = float(rows[-1]["equity"])
        previous = end_equity
        values = [start_equity] + [float(r["equity"]) for r in rows]
        daily = [
            values[i] / values[i - 1] - 1.0 for i in range(1, len(values)) if values[i - 1] > 0
        ]
        peak = values[0] if values else 0.0
        max_dd = 0.0
        for value in values:
            peak = max(peak, value)
            if peak > 0:
                max_dd = max(max_dd, (peak - value) / peak)
        mean = sum(daily) / len(daily) if daily else 0.0
        var = sum((x - mean) ** 2 for x in daily) / len(daily) if daily else 0.0
        sharpe = (mean / math.sqrt(var) * math.sqrt(252.0)) if var > 0 else 0.0
        out[str(year)] = {
            "return_pct": round((end_equity / start_equity - 1.0) * 100.0, 2) if start_equity > 0 else 0.0,
            "sharpe": round(sharpe, 2),
            "max_drawdown_pct": round(max_dd * 100.0, 2),
            "sessions": len(rows),
        }
    return out


def load_feed(data_dir: Path = ROOT / "data" / "yahoo") -> V11Feed:
    snapshot = load_yahoo_snapshot(data_dir)
    return feed_from_snapshot(snapshot)


def run_window(
    feed: V11Feed, start: date, end: date, config: Optional[V18Config] = None
) -> V18Result:
    base = config or V18Config()
    cfg = V18Config(
        **{
            **{k: getattr(base, k) for k in base.__dataclass_fields__ if k not in {"start", "end"}},
            "start": start,
            "end": end,
        }
    )
    return V18CompositeEngine(feed, cfg).run()


__all__ = [
    "V18CompositeEngine",
    "V18Config",
    "V18Position",
    "V18Result",
    "bounded_normalise",
    "load_feed",
    "run_window",
]
