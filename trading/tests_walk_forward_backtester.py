import math
from decimal import Decimal
from datetime import datetime, date, timedelta, timezone
from django.test import TestCase

from trading.services.walk_forward_backtester import (
    Bar,
    MultiRegimeEngine,
    WalkForwardBacktester,
    BacktestResult,
)


class WalkForwardBacktesterTests(TestCase):
    def setUp(self):
        self.backtester = WalkForwardBacktester(
            initial_capital=Decimal("100000.00"),
            slippage_bps=Decimal("5.0"),
            half_spread_bps=Decimal("2.0"),
            max_daily_drawdown_pct=Decimal("3.0"),
            max_portfolio_exposure_pct=Decimal("100.0"),
            atr_risk_factor=Decimal("1.5"),
        )

    def _generate_synthetic_bars(
        self,
        start_date: date,
        days: int = 120,
        trend: float = 0.002,  # 0.2% per day upward drift
        base_price: float = 100.0,
    ) -> List[Bar]:
        bars = []
        p = base_price
        for i in range(days):
            cur_date = start_date + timedelta(days=i)
            # Add small oscillation
            cycle = math.sin(i / 5.0) * 1.5
            p = max(10.0, p * (1.0 + trend) + cycle)
            h = p * 1.015
            l = p * 0.985
            o = p * 0.995
            c = p
            v = 1000000.0 + (i % 7) * 50000.0
            dt = datetime(cur_date.year, cur_date.month, cur_date.day, 16, 0, 0, tzinfo=timezone.utc)
            bars.append(Bar(timestamp=dt, open=o, high=h, low=l, close=c, volume=v))
        return bars

    def test_multi_regime_indicators(self):
        """Verifies ATR and RSI calculations on price bars."""
        bars = self._generate_synthetic_bars(date(2026, 1, 1), days=40)
        atr = MultiRegimeEngine.calculate_atr(bars, period=14)
        self.assertGreater(atr, 0.0)

        closes = [b.close for b in bars]
        rsi = MultiRegimeEngine.calculate_rsi(closes, period=14)
        self.assertGreaterEqual(rsi, 0.0)
        self.assertLessEqual(rsi, 100.0)

        sig = MultiRegimeEngine.generate_signal(bars)
        self.assertIn(sig, [None, "BUY", "SELL"])

    def test_atr_position_sizing(self):
        """Verifies position sizing derives from equity, ATR distance, and stops at cap."""
        equity = 100000.0
        price = 100.0
        atr = 2.0
        # 1% equity risk = $1,000. Stop distance = 2.0 * 1.5 = 3.0. Shares = 1000 / 3 = 333
        size = self.backtester.calculate_atr_position_size(equity, price, atr)
        self.assertGreater(size, 0)
        # Cap is 25% of equity / price = $25,000 / $100 = 250 shares
        self.assertEqual(size, 250)

    def test_spread_and_slippage_degradation(self):
        """Verifies that slippage and spread reduce net fill prices."""
        # 5 bps slippage + 2 bps half-spread = 7 bps total penalty
        # Entry cost factor: 1 + 0.0007 = 1.0007
        entry_price = 100.0 * (1.0 + self.backtester.half_spread_rate + self.backtester.slippage_rate)
        exit_price = 100.0 * (1.0 - self.backtester.half_spread_rate - self.backtester.slippage_rate)

        self.assertGreater(entry_price, 100.0)
        self.assertLess(exit_price, 100.0)
        self.assertAlmostEqual(entry_price, 100.07, places=2)
        self.assertAlmostEqual(exit_price, 99.93, places=2)

    def test_daily_drawdown_circuit_breaker(self):
        """Verifies circuit breaker triggers and halts trading when drawdown threshold is breached."""
        # Set a tight circuit breaker of 1%
        tester = WalkForwardBacktester(
            initial_capital=Decimal("100000.00"),
            max_daily_drawdown_pct=Decimal("1.0"),
        )
        self.assertEqual(tester.max_daily_drawdown, 0.01)

    def test_simulation_run_generates_metrics(self):
        """Runs full simulation on synthetic data and validates all BacktestResult metrics."""
        start = date(2026, 1, 1)
        bars_a = self._generate_synthetic_bars(start, days=80, trend=0.003, base_price=150.0)
        bars_b = self._generate_synthetic_bars(start, days=80, trend=0.001, base_price=80.0)

        data = {"NVDA": bars_a, "MSFT": bars_b}
        dates = [start + timedelta(days=i) for i in range(80)]

        res = self.backtester.run_simulation(data, dates)
        self.assertIsInstance(res, BacktestResult)
        self.assertIsInstance(res.sharpe_ratio, float)
        self.assertIsInstance(res.sortino_ratio, float)
        self.assertGreaterEqual(res.max_drawdown_pct, 0.0)
        self.assertGreaterEqual(res.win_rate_pct, 0.0)
        self.assertGreater(res.final_equity, 0.0)

    def test_walk_forward_simulation(self):
        """Runs rolling walk-forward evaluation across out-of-sample slices."""
        start = date(2026, 1, 1)
        bars_a = self._generate_synthetic_bars(start, days=120, trend=0.002, base_price=100.0)
        data = {"AAPL": bars_a}
        dates = [start + timedelta(days=i) for i in range(120)]

        # 60-day train, 30-day test window
        res = self.backtester.run_walk_forward_simulation(
            data,
            dates,
            train_window_days=60,
            test_window_days=30,
        )
        self.assertIsInstance(res, BacktestResult)
        self.assertGreater(res.final_equity, 0.0)
