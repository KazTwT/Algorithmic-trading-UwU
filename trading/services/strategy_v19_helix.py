"""V19 HELIX: incremental-capital compounding crossed with net share retirement.

The engine is a deterministic annual state machine over point-in-time
fundamentals and session-level prices.  It is research code only and is not
imported by the live V10.1 engine, broker, execution or risk modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
import math
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


NORMAL = "NORMAL"
HALF = "HALF"
CASH = "CASH"


@dataclass(frozen=True)
class HelixConfig:
    target_names: int = 3
    cash_buffer: float = 0.10
    max_weight: float = 0.35
    max_per_sector: int = 1
    horizon_years: int = 3
    min_inc_roic: float = 0.15
    min_share_shrink: float = 0.0
    max_accrual: float = 0.05
    max_net_debt_ebitda: float = 2.50
    rebalance_month: int = 5
    rebalance_day: int = 1
    cost_bps: float = 20.0
    overnight_extra_bps: float = 10.0
    stress_cost_multiplier: float = 1.0
    trim_trigger: float = 0.40
    trim_months: Tuple[int, ...] = (2, 8, 11)
    dd_half: float = 0.25
    dd_cash: float = 0.35
    recovery: float = 0.10
    exclude_sectors: Tuple[str, ...] = ("Financials", "Real Estate")


@dataclass(frozen=True)
class Fundamental:
    ticker: str
    fiscal_year: int
    filed: date
    nopat: float
    invested_capital: float
    shares: float
    cfo: float
    net_income: float
    total_assets: float
    net_debt: float
    ebitda: float
    sector: str = ""


@dataclass(frozen=True)
class ScoredName:
    ticker: str
    score: float
    inc_roic: float
    share_shrink: float
    accrual: float
    net_debt_ebitda: float
    sector: str = ""


@dataclass(frozen=True)
class Order:
    ticker: str
    target_weight: float
    action: str


@dataclass(frozen=True)
class BacktestMetrics:
    cagr: float
    max_drawdown: float
    worst_day: float
    worst_month: float
    overnight_pnl: float
    intraday_pnl: float
    turnover: float
    stress_cost_pnl: float
    start: date
    end: date


class FundamentalPanel:
    """Point-in-time annual fundamentals keyed by ticker."""

    def __init__(self, rows: Iterable[Fundamental]):
        by_ticker: Dict[str, List[Fundamental]] = {}
        for row in rows:
            if not (math.isfinite(row.nopat) and math.isfinite(row.invested_capital)):
                continue
            by_ticker.setdefault(row.ticker, []).append(row)
        self._rows = {
            ticker: sorted(items, key=lambda r: (r.fiscal_year, r.filed))
            for ticker, items in by_ticker.items()
        }

    def tickers(self) -> Sequence[str]:
        return sorted(self._rows)

    def latest(self, ticker: str, asof: date) -> Optional[Fundamental]:
        candidates = [r for r in self._rows.get(ticker, ()) if r.filed <= asof]
        return max(candidates, key=lambda r: (r.fiscal_year, r.filed)) if candidates else None

    def at_year(self, ticker: str, fiscal_year: int, asof: date) -> Optional[Fundamental]:
        candidates = [
            r
            for r in self._rows.get(ticker, ())
            if r.filed <= asof and r.fiscal_year == fiscal_year
        ]
        return max(candidates, key=lambda r: r.filed) if candidates else None


def _zscore(values: Mapping[str, float]) -> Dict[str, float]:
    if not values:
        return {}
    mean = sum(values.values()) / len(values)
    variance = sum((v - mean) ** 2 for v in values.values()) / len(values)
    std = math.sqrt(variance)
    if std <= 1e-12:
        return {key: 0.0 for key in values}
    return {key: (value - mean) / std for key, value in values.items()}


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def score_universe(
    panel: FundamentalPanel,
    asof: date,
    config: HelixConfig = HelixConfig(),
) -> List[ScoredName]:
    raw: Dict[str, Tuple[float, float, float, float, str, str]] = {}
    excluded = {sector.lower() for sector in config.exclude_sectors}
    for ticker in panel.tickers():
        latest = panel.latest(ticker, asof)
        if latest is None:
            continue
        if latest.sector.lower() in excluded:
            continue
        if latest.shares <= 0 or latest.ebitda <= 0 or latest.total_assets <= 0:
            continue
        base = panel.at_year(ticker, latest.fiscal_year - config.horizon_years, asof)
        if base is None or base.shares <= 0:
            continue
        delta_nopat = latest.nopat - base.nopat
        delta_capital = latest.invested_capital - base.invested_capital
        if delta_capital <= 0:
            continue
        inc_roic = _clip(delta_nopat / delta_capital, -1.0, 3.0)
        share_shrink = _clip(1.0 - latest.shares / base.shares, -0.50, 0.50)
        accrual = _clip((latest.net_income - latest.cfo) / latest.total_assets, -0.50, 0.50)
        leverage = latest.net_debt / latest.ebitda
        if inc_roic < config.min_inc_roic:
            continue
        if share_shrink < config.min_share_shrink:
            continue
        if accrual > config.max_accrual:
            continue
        if leverage > config.max_net_debt_ebitda:
            continue
        raw[ticker] = (inc_roic, share_shrink, accrual, leverage, latest.sector, ticker)
    z_roic = _zscore({t: v[0] for t, v in raw.items()})
    z_shrink = _zscore({t: v[1] for t, v in raw.items()})
    z_accrual = _zscore({t: v[2] for t, v in raw.items()})
    scored = [
        ScoredName(
            ticker=ticker,
            score=z_roic[ticker] + z_shrink[ticker] - z_accrual[ticker],
            inc_roic=value[0],
            share_shrink=value[1],
            accrual=value[2],
            net_debt_ebitda=value[3],
            sector=value[4],
        )
        for ticker, value in raw.items()
    ]
    return sorted(scored, key=lambda s: (-s.score, -s.inc_roic, s.ticker))


def select_targets(scored: Sequence[ScoredName], config: HelixConfig = HelixConfig()) -> List[str]:
    selected: List[str] = []
    sector_counts: Dict[str, int] = {}
    for name in scored:
        sector = name.sector or name.ticker
        if config.max_per_sector > 0 and sector_counts.get(sector, 0) >= config.max_per_sector:
            continue
        selected.append(name.ticker)
        sector_counts[sector] = sector_counts.get(sector, 0) + 1
        if len(selected) >= config.target_names:
            break
    return selected


def target_weights(targets: Sequence[str], config: HelixConfig = HelixConfig(), gross: float = 1.0) -> Dict[str, float]:
    if not targets:
        return {}
    invested = max(0.0, (1.0 - config.cash_buffer) * gross)
    weight = min(config.max_weight, invested / len(targets))
    if weight <= 0:
        return {}
    return {ticker: weight for ticker in targets}


class CrashController:
    def __init__(self, config: HelixConfig = HelixConfig()):
        self.config = config
        self.state = NORMAL
        self.high_water = 0.0
        self.trough = 0.0

    def multiplier(self) -> float:
        return {NORMAL: 1.0, HALF: 0.5, CASH: 0.0}[self.state]

    def update(self, equity: float) -> str:
        if equity <= 0:
            self.state = CASH
            self.trough = min(self.trough, equity) if self.trough else equity
            return self.state
        self.high_water = max(self.high_water, equity)
        drawdown = 1.0 - equity / self.high_water if self.high_water else 0.0
        if self.state == CASH:
            self.trough = min(self.trough, equity) if self.trough else equity
            if self.trough > 0 and equity / self.trough - 1.0 >= self.config.recovery:
                self.state = HALF
        elif drawdown >= self.config.dd_cash:
            self.state = CASH
            self.trough = equity
        elif self.state == HALF:
            if drawdown <= self.config.recovery:
                self.state = NORMAL
        elif drawdown >= self.config.dd_half:
            self.state = HALF
        return self.state


def is_rebalance_day(day: date, config: HelixConfig = HelixConfig()) -> bool:
    return day.month == config.rebalance_month


def trim_targets(
    positions: Mapping[str, float],
    closes: Mapping[str, float],
    equity: float,
    config: HelixConfig = HelixConfig(),
) -> Dict[str, float]:
    weights: Dict[str, float] = {}
    if equity <= 0:
        return weights
    for ticker, shares in positions.items():
        price = closes.get(ticker)
        if price is None or price <= 0:
            continue
        weight = shares * price / equity
        weights[ticker] = min(weight, config.max_weight) if weight > config.trim_trigger else weight
    return weights


def orders_to_targets(
    positions: Mapping[str, float],
    targets: Mapping[str, float],
    prices: Mapping[str, float],
    equity: float,
) -> List[Order]:
    actions: List[Order] = []
    tickers = sorted(set(positions) | set(targets))
    for ticker in tickers:
        current = positions.get(ticker, 0.0) * prices.get(ticker, 0.0) / equity if equity > 0 else 0.0
        target = targets.get(ticker, 0.0)
        if abs(target - current) <= 1e-9:
            continue
        action = "BUY" if target > current else "SELL"
        actions.append(Order(ticker=ticker, target_weight=target, action=action))
    return actions


def _trade_cost(notional: float, config: HelixConfig) -> float:
    bps = (config.cost_bps + config.overnight_extra_bps) * config.stress_cost_multiplier
    return abs(notional) * bps / 10_000.0


def run_backtest(
    prices: Mapping[str, Mapping[date, Tuple[float, float, float]]],
    panel: FundamentalPanel,
    config: HelixConfig = HelixConfig(),
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> Tuple[BacktestMetrics, List[Tuple[date, float]], List[Order]]:
    """prices[ticker][day] = (adjusted_open, adjusted_close, raw_close)."""
    days = sorted({day for series in prices.values() for day in series})
    if start is not None:
        days = [day for day in days if day >= start]
    if end is not None:
        days = [day for day in days if day <= end]
    if not days:
        raise ValueError("no price days in requested window")
    cash = 100_000.0
    positions: Dict[str, float] = {}
    pending: Dict[str, float] = {}
    controller = CrashController(config)
    curve: List[Tuple[date, float]] = []
    trades: List[Order] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    turnover = 0.0
    cost_pnl = 0.0
    last_targets: List[str] = []

    for day_index, day in enumerate(days):
        opens = {t: series[day][0] for t, series in prices.items() if day in series}
        closes = {t: series[day][1] for t, series in prices.items() if day in series}
        overnight = 0.0
        for ticker, shares in positions.items():
            series = prices.get(ticker, {})
            prev_day = days[day_index - 1] if day_index > 0 else day
            prev = series.get(prev_day, (opens.get(ticker, 0.0), opens.get(ticker, 0.0), 0.0))[1]
            current = opens.get(ticker, prev)
            overnight += shares * (current - prev)
        overnight_pnl += overnight

        equity_at_open = cash + sum(
            shares * opens.get(ticker, 0.0) for ticker, shares in positions.items()
        )
        if pending:
            target_map = pending
            for ticker in sorted(set(positions) | set(target_map)):
                target_weight = target_map.get(ticker, 0.0)
                price = opens.get(ticker)
                if price is None or price <= 0:
                    continue
                target_value = target_weight * equity_at_open
                current_value = positions.get(ticker, 0.0) * price
                difference = target_value - current_value
                if abs(difference) <= 1e-9:
                    continue
                cost = _trade_cost(difference, config)
                cash -= difference
                cash -= cost
                cost_pnl -= cost
                turnover += abs(difference)
                shares_delta = difference / price
                positions[ticker] = positions.get(ticker, 0.0) + shares_delta
                if abs(positions[ticker]) < 1e-9:
                    positions.pop(ticker, None)
                trades.append(
                    Order(
                        ticker=ticker,
                        target_weight=target_weight,
                        action="BUY" if difference > 0 else "SELL",
                    )
                )
            pending = {}
            equity_at_open = cash + sum(
                shares * opens.get(ticker, 0.0) for ticker, shares in positions.items()
            )

        intraday = 0.0
        for ticker, shares in positions.items():
            open_price = opens.get(ticker)
            close_price = closes.get(ticker)
            if open_price is None or close_price is None:
                continue
            intraday += shares * (close_price - open_price)
        intraday_pnl += intraday
        equity = cash + sum(
            shares * closes.get(ticker, 0.0) for ticker, shares in positions.items()
        )
        curve.append((day, equity))
        state_before = controller.state
        controller.update(equity)
        gross = controller.multiplier()

        rebalance = is_rebalance_day(day, config) and (
            day_index == 0 or days[day_index - 1].month != day.month
        )
        trim = (
            day.month in config.trim_months
            and day_index + 1 < len(days)
            and days[day_index - 1].month != day.month
            and controller.state == NORMAL
        )
        if rebalance:
            scored = score_universe(panel, day, config)
            targets = select_targets(scored, config)
            last_targets = targets
            pending = target_weights(targets, config, gross)
        elif trim:
            pending = trim_targets(positions, closes, equity, config)
        elif controller.state != state_before and day_index + 1 < len(days):
            pending = target_weights(last_targets[: config.target_names], config, gross)

    curve_values = [value for _, value in curve]
    start_day = curve[0][0]
    end_day = curve[-1][0]
    years = max((end_day - start_day).days / 365.25, 1 / 365.25)
    final = curve_values[-1]
    cagr = (final / 100_000.0) ** (1.0 / years) - 1.0
    peak = curve_values[0]
    max_dd = 0.0
    for value in curve_values:
        peak = max(peak, value)
        max_dd = min(max_dd, value / peak - 1.0)
    daily_returns = [
        curve_values[i] / curve_values[i - 1] - 1.0 for i in range(1, len(curve_values))
    ]
    worst_day = min(daily_returns) if daily_returns else 0.0
    monthly: Dict[Tuple[int, int], float] = {}
    for day, value in curve:
        monthly[(day.year, day.month)] = value
    month_returns = []
    ordered = sorted(monthly)
    for i in range(1, len(ordered)):
        month_returns.append(monthly[ordered[i]] / monthly[ordered[i - 1]] - 1.0)
    worst_month = min(month_returns) if month_returns else 0.0
    metrics = BacktestMetrics(
        cagr=cagr,
        max_drawdown=max_dd,
        worst_day=worst_day,
        worst_month=worst_month,
        overnight_pnl=overnight_pnl,
        intraday_pnl=intraday_pnl,
        turnover=turnover,
        stress_cost_pnl=cost_pnl,
        start=start_day,
        end=end_day,
    )
    return metrics, curve, trades
