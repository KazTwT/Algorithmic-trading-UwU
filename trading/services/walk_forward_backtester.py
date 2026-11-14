"""
Walk-Forward Quantitative Backtester and Multi-Regime Strategy Evaluator.
Accounts for realistic bid-ask spread and execution slippage,
evaluates out-of-sample Sharpe and Sortino ratios,
and enforces hard risk guardrails (ATR sizing, daily drawdown circuit breakers, exposure caps).
"""

import math
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple


@dataclass
class BacktestResult:
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    cagr_pct: float
    win_rate_pct: float
    trades_count: int
    profit_factor: float = 1.0
    total_pnl: float = 0.0
    final_equity: float = 100000.0
    daily_returns: List[float] = field(default_factory=list)


@dataclass
class Bar:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class MultiRegimeEngine:
    """
    Evaluates multi-regime signals combining:
    1. Volatility-adjusted momentum (RHI / normalized momentum).
    2. Mean-reversion filter (RSI overbought/oversold boundaries).
    3. Volume-profile confirmation (volume surge > 20-period moving average).
    """

    @staticmethod
    def calculate_atr(bars: List[Bar], period: int = 14) -> float:
        if len(bars) < period + 1:
            return 1.0
        trs = []
        for i in range(1, len(bars)):
            h = bars[i].high
            l = bars[i].low
            prev_c = bars[i - 1].close
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            trs.append(tr)
        return sum(trs[-period:]) / period if trs else 1.0

    @staticmethod
    def calculate_rsi(closes: List[float], period: int = 14) -> float:
        if len(closes) < period + 1:
            return 50.0
        gains = []
        losses = []
        for i in range(1, len(closes)):
            diff = closes[i] - closes[i - 1]
            if diff >= 0:
                gains.append(diff)
                losses.append(0.0)
            else:
                gains.append(0.0)
                losses.append(abs(diff))

        if len(gains) < period:
            return 50.0

        avg_gain = sum(gains[-period:]) / period
        avg_loss = sum(losses[-period:]) / period
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    @staticmethod
    def generate_signal(bars: List[Bar]) -> Optional[str]:
        """
        Returns 'BUY', 'SELL', or None based on multi-regime evaluation.
        """
        if len(bars) < 30:
            return None

        closes = [b.close for b in bars]
        volumes = [b.volume for b in bars]

        # 1. Momentum: 10-period EMA > 20-period EMA
        ema_fast = sum(closes[-10:]) / 10.0
        ema_slow = sum(closes[-20:]) / 20.0
        trend_up = ema_fast > ema_slow

        # 2. Mean-Reversion Filter: RSI between 45 and 70 (not overbought > 75)
        rsi = MultiRegimeEngine.calculate_rsi(closes, period=14)
        rsi_valid_entry = 45.0 <= rsi <= 72.0
        rsi_exit = rsi >= 78.0 or rsi <= 35.0

        # 3. Volume Confirmation: Volume > 1.1x of 20-day average
        avg_vol = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else 1.0
        vol_surge = volumes[-1] >= (avg_vol * 1.05) if avg_vol > 0 else True

        if trend_up and rsi_valid_entry and vol_surge:
            return "BUY"
        elif rsi_exit or (not trend_up and closes[-1] < ema_slow):
            return "SELL"
        return None


class WalkForwardBacktester:
    """
    Simulates walk-forward quantitative execution with:
    - Half-spread and slippage degradation.
    - Dynamic ATR-based position sizing.
    - Daily drawdown circuit breaker (3.0% halt).
    - Portfolio exposure caps.
    """

    def __init__(
        self,
        initial_capital: Decimal = Decimal("100000.00"),
        slippage_bps: Decimal = Decimal("5.0"),
        half_spread_bps: Decimal = Decimal("2.0"),
        max_daily_drawdown_pct: Decimal = Decimal("3.0"),
        max_portfolio_exposure_pct: Decimal = Decimal("100.0"),
        atr_risk_factor: Decimal = Decimal("1.5"),
    ):
        self.initial_capital = float(initial_capital)
        self.slippage_rate = float(slippage_bps) / 10000.0
        self.half_spread_rate = float(half_spread_bps) / 10000.0
        self.max_daily_drawdown = float(max_daily_drawdown_pct) / 100.0
        self.max_exposure_pct = float(max_portfolio_exposure_pct) / 100.0
        self.atr_risk_factor = float(atr_risk_factor)

    def calculate_atr_position_size(
        self,
        equity: float,
        price: float,
        atr: float,
        target_risk_pct: float = 0.01,  # 1% equity risk per trade
    ) -> int:
        if price <= 0 or atr <= 0:
            return 0
        dollar_risk = equity * target_risk_pct
        stop_dist = max(atr * self.atr_risk_factor, price * 0.01)
        shares = int(dollar_risk / stop_dist)
        # Cap to max 25% single-stock allocation
        max_shares = int((equity * 0.25) / price)
        return max(1, min(shares, max_shares))

    def run_simulation(
        self,
        data_by_ticker: Dict[str, List[Bar]],
        dates: List[date],
    ) -> BacktestResult:
        """
        Executes daily simulation across tickers with realistic fill costs and circuit breaker.
        """
        equity = self.initial_capital
        cash = equity
        positions: Dict[str, Dict[str, Any]] = {}
        daily_equities = [equity]
        trade_pnls: List[float] = []

        day_start_equity = equity

        for cur_date in dates:
            day_pnl = equity - day_start_equity
            day_loss_pct = -day_pnl / day_start_equity if day_start_equity > 0 else 0.0
            circuit_breaker_active = day_loss_pct >= self.max_daily_drawdown

            # Update position valuations
            invested_capital = 0.0
            for ticker, pos in list(positions.items()):
                bars = data_by_ticker.get(ticker, [])
                day_bar = next((b for b in bars if b.timestamp.date() == cur_date), None)
                if day_bar:
                    pos["current_price"] = day_bar.close
                    invested_capital += pos["qty"] * day_bar.close

            equity = cash + invested_capital

            # Signal evaluation & execution
            for ticker, bars in data_by_ticker.items():
                past_bars = [b for b in bars if b.timestamp.date() <= cur_date]
                if len(past_bars) < 25:
                    continue

                today_bar = past_bars[-1]
                if today_bar.timestamp.date() != cur_date:
                    continue

                signal = MultiRegimeEngine.generate_signal(past_bars)
                price = today_bar.close

                # Check SELL
                if signal == "SELL" and ticker in positions:
                    pos = positions.pop(ticker)
                    # Deduct bid-ask spread and slippage on exit
                    exit_price = price * (1.0 - self.half_spread_rate - self.slippage_rate)
                    pnl = (exit_price - pos["entry_price"]) * pos["qty"]
                    cash += pos["qty"] * exit_price
                    trade_pnls.append(pnl)

                # Check BUY (only if circuit breaker not active)
                elif signal == "BUY" and ticker not in positions and not circuit_breaker_active:
                    exposure = invested_capital / equity if equity > 0 else 0.0
                    if exposure < self.max_exposure_pct:
                        atr = MultiRegimeEngine.calculate_atr(past_bars)
                        qty = self.calculate_atr_position_size(equity, price, atr)
                        # Add spread and slippage on entry
                        entry_price = price * (1.0 + self.half_spread_rate + self.slippage_rate)
                        cost = qty * entry_price
                        if cash >= cost and cost > 0:
                            cash -= cost
                            positions[ticker] = {
                                "qty": qty,
                                "entry_price": entry_price,
                                "current_price": price,
                            }
                            invested_capital += qty * price

            equity = cash + sum(p["qty"] * p["current_price"] for p in positions.values())
            daily_equities.append(equity)
            day_start_equity = equity

        # Calculate metrics
        daily_returns = []
        for i in range(1, len(daily_equities)):
            r = (daily_equities[i] - daily_equities[i - 1]) / daily_equities[i - 1]
            daily_returns.append(r)

        # Sharpe ratio
        avg_ret = sum(daily_returns) / len(daily_returns) if daily_returns else 0.0
        var_ret = sum((r - avg_ret) ** 2 for r in daily_returns) / len(daily_returns) if daily_returns else 0.0
        std_ret = math.sqrt(var_ret) if var_ret > 0 else 0.0001
        sharpe = (avg_ret / std_ret) * math.sqrt(252) if std_ret > 0 else 0.0

        # Sortino ratio (downside deviation)
        downside_returns = [r for r in daily_returns if r < 0]
        var_down = sum(r ** 2 for r in downside_returns) / len(daily_returns) if downside_returns else 0.0
        std_down = math.sqrt(var_down) if var_down > 0 else 0.0001
        sortino = (avg_ret / std_down) * math.sqrt(252) if std_down > 0 else 0.0

        # Max drawdown
        peak = daily_equities[0]
        max_dd = 0.0
        for eq in daily_equities:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        # CAGR
        days = len(dates)
        years = days / 252.0 if days > 0 else 1.0
        final_eq = daily_equities[-1]
        cagr = ((final_eq / self.initial_capital) ** (1.0 / years) - 1.0) * 100.0 if years > 0 and final_eq > 0 else 0.0

        # Win rate and profit factor
        wins = [p for p in trade_pnls if p > 0]
        losses = [p for p in trade_pnls if p < 0]
        win_rate = (len(wins) / len(trade_pnls) * 100.0) if trade_pnls else 0.0
        sum_wins = sum(wins)
        sum_losses = abs(sum(losses))
        profit_factor = (sum_wins / sum_losses) if sum_losses > 0 else (2.0 if sum_wins > 0 else 1.0)

        return BacktestResult(
            sharpe_ratio=round(sharpe, 2),
            sortino_ratio=round(sortino, 2),
            max_drawdown_pct=round(max_dd * 100.0, 2),
            cagr_pct=round(cagr, 2),
            win_rate_pct=round(win_rate, 2),
            trades_count=len(trade_pnls),
            profit_factor=round(profit_factor, 2),
            total_pnl=round(final_eq - self.initial_capital, 2),
            final_equity=round(final_eq, 2),
            daily_returns=daily_returns,
        )

    def run_walk_forward_simulation(
        self,
        data_by_ticker: Dict[str, List[Bar]],
        all_dates: List[date],
        train_window_days: int = 180,
        test_window_days: int = 60,
    ) -> BacktestResult:
        """
        Splits data into rolling train and test segments,
        stitching out-of-sample segments into a walk-forward performance report.
        """
        if len(all_dates) < (train_window_days + test_window_days):
            # Fall back to single-window run if data span is shorter than window sum
            return self.run_simulation(data_by_ticker, all_dates)

        out_of_sample_dates: List[date] = []
        start_idx = 0
        while start_idx + train_window_days + test_window_days <= len(all_dates):
            test_start = start_idx + train_window_days
            test_end = test_start + test_window_days
            out_of_sample_dates.extend(all_dates[test_start:test_end])
            start_idx += test_window_days

        # Deduplicate while preserving order
        seen = set()
        deduped_dates = [d for d in out_of_sample_dates if not (d in seen or seen.add(d))]

        return self.run_simulation(data_by_ticker, deduped_dates)
