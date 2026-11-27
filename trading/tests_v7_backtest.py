"""Deterministic historical backtest test for Strategy V7.

Builds a small, controlled price history (SPY plus three trending leaders) and
runs the shipped HistoricalSimulator end to end. This guards the mechanics the
profitability benchmark relies on: regime detection, candidate filtering,
entries, exits and per-window analytics.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import PriceData, Stock
from trading.services.historical_simulator import HistoricalSimulator


def _seed_series(stock, start, days, daily_growth, volume=2_000_000, noise=0.0):
    import math

    rows = []
    price = 100.0
    for i in range(days):
        # Deterministic oscillation keeps volatility realistic so the
        # overextension filter does not reject a frictionless straight line,
        # while the positive drift keeps Mansfield RS slope-positive.
        daily = daily_growth + (noise * math.sin(i * 1.3) if noise else 0.0)
        price *= (1.0 + daily)
        d = start + timedelta(days=i)
        rows.append(
            PriceData(
                stock=stock,
                date=d,
                open_price=Decimal(str(round(price * 0.998, 4))),
                high=Decimal(str(round(price * 1.006, 4))),
                low=Decimal(str(round(price * 0.994, 4))),
                close=Decimal(str(round(price, 4))),
                volume=volume,
            )
        )
    PriceData.objects.bulk_create(rows, batch_size=500)
    return rows


class V7HistoricalBacktestTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.start = date(2026, 1, 1)
        self.days = 230

        spy = Stock.objects.create(ticker="SPY", name="SPDR S&P 500", is_active=True)
        _seed_series(spy, self.start, self.days, 0.0005)

        # Three leaders that outpace SPY, each with a different slope.
        for idx, growth in enumerate((0.0025, 0.002, 0.0015)):
            stock = Stock.objects.create(
                ticker=f"LEAD{idx}",
                name=f"Leader {idx}",
                sector="Information Technology",
                is_active=True,
            )
            _seed_series(stock, self.start, self.days, growth, volume=5_000_000, noise=0.008)

        self.portfolio = Portfolio.objects.create(
            name="Backtest Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_v7_simulator_profits_on_a_controlled_uptrend(self):
        sim = HistoricalSimulator(
            initial_capital=100000.0,
            max_capital_per_stock=30000.0,
            stop_loss_pct=5.0,
            profit_target_pct=12.0,
            trailing_stop_pct=3.5,
            max_positions=20,
            strategy_type="v7",
        )
        start = self.start + timedelta(days=165)
        result = sim.run_simulation(start, duration_days=60, rebalance_interval_days=5)

        # Shape of the shipped analytics payload.
        for key in (
            "total_return_pct",
            "benchmark_return_pct",
            "alpha_pct",
            "win_rate_pct",
            "profit_factor",
            "max_drawdown_pct",
            "sharpe_ratio",
            "equity_curve",
            "trade_log",
        ):
            self.assertIn(key, result)

        self.assertEqual(len(result["equity_curve"]), 60)
        self.assertGreater(
            max(e["long_positions"] for e in result["equity_curve"]),
            0,
            "simulator never entered a position",
        )
        # A steady, liquid uptrend must mark the book up above the start.
        self.assertGreater(result["final_equity"], 100000.0)
        self.assertGreater(result["total_return_pct"], 0.0)

    def test_seeded_uptrend_is_a_valid_v7_candidate(self):
        """The controlled leaders must clear the entry gates the sim uses."""
        from trading.services.strategy_v7 import calculate_mansfield_rs, detect_ttm_squeeze

        stock = Stock.objects.get(ticker="LEAD0")
        bars = list(stock.price_data.order_by("date").values_list("close", "high", "low", "volume"))
        closes = [float(b[0]) for b in bars]
        highs = [float(b[1]) for b in bars]
        lows = [float(b[2]) for b in bars]
        volumes = [float(b[3]) for b in bars]

        spy_closes = [
            float(c) for c in Stock.objects.get(ticker="SPY").price_data.order_by("date").values_list("close", flat=True)
        ]
        mrs = calculate_mansfield_rs(closes, spy_closes)
        self.assertTrue(mrs.get("is_positive_mrs"))
        squeeze = detect_ttm_squeeze(highs, lows, closes, volumes)
        self.assertIn("cmf_20", squeeze)
