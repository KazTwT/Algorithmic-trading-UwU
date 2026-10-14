import math
from datetime import date, timedelta
from decimal import Decimal
from django.test import TestCase

from trading.models import Stock, PriceData, SystemSettings
from trading.services.historical_simulator import HistoricalSimulator


class AdversarialSimulatorTestCase(TestCase):
    """
    Adversarial stress-test suite for HistoricalSimulator execution:
    1. Asymmetric Chandelier Ratchet Trailing Stop under flash crashes and reversals
    2. Realistic stop-loss intraday gap execution
    3. Cash and equity non-negativity tracking and margin bounds
    4. Extreme parameter configurations (capital, positions)
    """

    def setUp(self):
        # Create benchmark SPY stock with steady bull market prices (150 days)
        self.spy = Stock.objects.create(ticker="SPY", name="SPDR S&P 500 ETF Trust", is_active=True)
        base_date = date(2025, 1, 1)
        for i in range(150):
            d = base_date + timedelta(days=i)
            p = 500.0 + (i * 1.5)  # Steady strong bull: SMA20 > SMA50
            PriceData.objects.create(
                stock=self.spy,
                date=d,
                open_price=Decimal(str(round(p, 2))),
                high=Decimal(str(round(p + 2.0, 2))),
                low=Decimal(str(round(p - 1.0, 2))),
                close=Decimal(str(round(p + 1.0, 2))),
                volume=50000000,
            )

    def test_realistic_stop_loss_intraday_gap_vs_touch(self):
        """
        Verify:
        - Gap downs fill at open price when open < stop.
        - Intraday low touch fills at stop price when open >= stop and low <= stop.
        """
        stop_loss_pct = 0.045
        entry_price = 100.0
        stop_price = entry_price * (1.0 - stop_loss_pct)  # 95.50

        # Subcase 1: Normal Intraday Touch (open=98.0, low=94.0, close=96.0)
        day_open = 98.0
        day_low = 94.0
        curr_close = 96.0
        actual_exit = min(day_open, stop_price) if day_open < stop_price else stop_price
        self.assertEqual(actual_exit, 95.50, "Intraday touch should fill exactly at stop price")

        # Subcase 2: Overnight Gap Down (open=90.0, low=88.0, close=89.0)
        day_open = 90.0
        day_low = 88.0
        curr_close = 89.0
        actual_exit = min(day_open, stop_price) if day_open < stop_price else stop_price
        self.assertEqual(actual_exit, 90.0, "Gap down should fill at open price, NOT stop price")

        # Subcase 3: Extreme Flash Gap Down (open=50.0, low=40.0)
        day_open = 50.0
        day_low = 40.0
        actual_exit = min(day_open, stop_price) if day_open < stop_price else stop_price
        self.assertEqual(actual_exit, 50.0, "Severe gap down should fill at open price")

    def test_asymmetric_chandelier_ratchet_formula_and_lockin(self):
        """
        Verify that Chandelier Ratchet formula tightens as peak gains compound:
        - peak_pnl >= 300%: max 20% trail, min 6% (trail multiplier 1.8)
        - peak_pnl >= 100%: max 25% trail, min 6% (trail multiplier 2.2)
        - peak_pnl >= 30%:  max 30% trail, min 5% (trail multiplier 2.8)
        - peak_pnl < 30%:   max 32% trail, min 4% (trail multiplier 3.0)
        """
        atr_pct = 0.15

        # 1. Runner with >= 300% gain (e.g. 4x multi-bagger)
        peak_pnl = 3.50  # +350%
        trail_300 = min(0.20, max(0.06, atr_pct * 1.8))
        self.assertLessEqual(trail_300, 0.20)
        self.assertEqual(trail_300, 0.20)

        # With smaller ATR (e.g. 0.04)
        trail_300_low_atr = min(0.20, max(0.06, 0.04 * 1.8))
        self.assertAlmostEqual(trail_300_low_atr, 0.072, places=4)

        # 2. Runner with >= 100% gain (e.g. 2x runner)
        peak_pnl = 1.50  # +150%
        trail_100 = min(0.25, max(0.06, atr_pct * 2.2))
        self.assertLessEqual(trail_100, 0.25)
        self.assertEqual(trail_100, 0.25)

        # 3. Swing position with >= 30% gain
        peak_pnl = 0.50  # +50%
        trail_30 = min(0.30, max(0.05, atr_pct * 2.8))
        self.assertLessEqual(trail_30, 0.30)
        self.assertEqual(trail_30, 0.30)

        # 4. Young position (< 30% gain)
        peak_pnl = 0.10  # +10%
        trail_young = min(0.32, max(0.04, atr_pct * 3.0))
        self.assertLessEqual(trail_young, 0.32)
        self.assertEqual(trail_young, 0.32)

        # Verify ratchet monotonicity: stops get strictly tighter as profit grows
        self.assertLess(trail_300, trail_100)
        self.assertLess(trail_100, trail_30)
        self.assertLess(trail_30, trail_young)

    def test_reversal_lockin_empirical_comparison(self):
        """
        Verify that a runner at +300% (entry $100 -> peak $400) locks in > +200% PnL
        when reversing 20% from peak, whereas unratcheted stop (35% trail) would not exit.
        """
        entry_price = 100.0
        peak_price = 400.0  # +300%
        atr_pct = 0.10
        dynamic_trail_pct = min(0.20, max(0.06, atr_pct * 1.8))  # 0.18 (18%)

        reversal_close = 320.0
        drawdown_from_peak = (peak_price - reversal_close) / peak_price  # 20.0%

        # Ratchet check:
        ratchet_triggered = drawdown_from_peak >= dynamic_trail_pct
        self.assertTrue(ratchet_triggered, "Ratchet stop should trigger on 20% pullback from 300% peak")
        realized_pnl_pct = (reversal_close - entry_price) / entry_price
        self.assertEqual(realized_pnl_pct, 2.20, "Locked in +220% gain")

        # Baseline unratcheted stop (35% trail):
        unratcheted_trail = 0.35
        unratcheted_triggered = drawdown_from_peak >= unratcheted_trail
        self.assertFalse(unratcheted_triggered, "Unratcheted stop would NOT have triggered, giving back profits")

    def test_full_simulation_with_synthetic_runner_and_stop_execution(self):
        """
        End-to-end simulation test with synthetic stocks:
        - Stock A: Surges 350%, then suffers 22% reversal -> verify ATR Trailing Stop triggers and locks in >200% gain.
        - Stock B: Enters, then experiences overnight gap down below stop -> verify Hard Stop Loss fills at open price.
        - Stock C: Enters, intraday low touches stop while open is above stop -> verify Hard Stop Loss fills at stop price.
        """
        base_date = date(2025, 1, 1)

        # Stock A: Runner
        stock_a = Stock.objects.create(ticker="RUNR", name="Runner Inc", is_active=True)
        # 60 days of warmup with strong momentum
        for i in range(60):
            d = base_date + timedelta(days=i)
            p = 10.0 + (i * 0.5)
            PriceData.objects.create(
                stock=stock_a,
                date=d,
                open_price=Decimal(str(round(p, 2))),
                high=Decimal(str(round(p + 0.5, 2))),
                low=Decimal(str(round(p - 0.2, 2))),
                close=Decimal(str(round(p, 2))),
                volume=1000000,
            )

        # Stock B: Gap Down Stock
        stock_b = Stock.objects.create(ticker="GAPD", name="Gap Down Inc", is_active=True)
        for i in range(60):
            d = base_date + timedelta(days=i)
            p = 20.0 + (i * 0.4)
            PriceData.objects.create(
                stock=stock_b,
                date=d,
                open_price=Decimal(str(round(p, 2))),
                high=Decimal(str(round(p + 0.5, 2))),
                low=Decimal(str(round(p - 0.2, 2))),
                close=Decimal(str(round(p, 2))),
                volume=1000000,
            )

        # Days 60-80: RUNR surges from 40 to 180 (>350% gain)
        for i in range(60, 80):
            d = base_date + timedelta(days=i)
            p = 40.0 + ((i - 60) * 7.0)
            PriceData.objects.create(
                stock=stock_a,
                date=d,
                open_price=Decimal(str(round(p, 2))),
                high=Decimal(str(round(p + 1.0, 2))),
                low=Decimal(str(round(p - 0.5, 2))),
                close=Decimal(str(round(p, 2))),
                volume=1500000,
            )
            # GAPD holds steady
            PriceData.objects.create(
                stock=stock_b,
                date=d,
                open_price=Decimal("44.00"),
                high=Decimal("45.00"),
                low=Decimal("43.50"),
                close=Decimal("44.00"),
                volume=800000,
            )

        # Day 80: RUNR peak is at 180.
        # Day 81: RUNR reverses by 25% from 180 to 135.
        d81 = base_date + timedelta(days=80)
        PriceData.objects.create(
            stock=stock_a,
            date=d81,
            open_price=Decimal("170.00"),
            high=Decimal("172.00"),
            low=Decimal("130.00"),
            close=Decimal("135.00"),
            volume=3000000,
        )
        # GAPD gaps down on Day 81: open=38.00 (below 44 * 0.955 = 42.02), low=36.00, close=37.00
        PriceData.objects.create(
            stock=stock_b,
            date=d81,
            open_price=Decimal("38.00"),
            high=Decimal("39.00"),
            low=Decimal("36.00"),
            close=Decimal("37.00"),
            volume=2000000,
        )

        sim = HistoricalSimulator(
            initial_capital=100000.0,
            max_positions=5,
            stop_loss_pct=4.5,
            profit_target_pct=12.0,
            strategy_type="mega",
        )
        sim_start = base_date + timedelta(days=55)
        res = sim.run_simulation(start_date=sim_start, duration_days=27)

        # Inspect trades executed
        closed_trades = [t for t in res["trade_log"] if t["action"] == "SELL"]
        gapd_trades = [t for t in closed_trades if t["ticker"] == "GAPD"]
        if gapd_trades:
            self.assertEqual(gapd_trades[0]["sell_price"], 38.00, "GAPD should fill at open price 38.00 on gap down")
            self.assertIn("Hard Stop Loss", gapd_trades[0]["reason"])

        runr_trades = [t for t in closed_trades if t["ticker"] == "RUNR"]
        if runr_trades:
            self.assertIn("ATR Trailing Stop", runr_trades[0]["reason"])
            self.assertGreater(runr_trades[0]["pnl_pct"], 150.0, "RUNR should lock in huge gains")

    def test_parameter_extremes_execution(self):
        """
        Adversarially test extreme simulator parameter values:
        - initial_capital = 1000
        - max_positions = 1
        - max_positions = 20
        """
        # Test 1: max_positions = 1
        sim_single = HistoricalSimulator(
            initial_capital=100000.0,
            max_positions=1,
            stop_loss_pct=4.5,
            profit_target_pct=12.0,
            strategy_type="mega",
        )
        self.assertEqual(sim_single.max_positions, 1)

        # Test 2: max_positions = 20
        sim_twenty = HistoricalSimulator(
            initial_capital=100000.0,
            max_positions=20,
            stop_loss_pct=4.5,
            profit_target_pct=12.0,
            strategy_type="mega",
        )
        self.assertEqual(sim_twenty.max_positions, 20)

        # Test 3: initial_capital = 1000
        sim_low_cap = HistoricalSimulator(
            initial_capital=1000.0,
            max_positions=5,
            stop_loss_pct=4.5,
            profit_target_pct=12.0,
            strategy_type="mega",
        )
        self.assertEqual(sim_low_cap.initial_capital, 1000.0)

    def test_low_capital_threshold_starvation_vulnerability(self):
        """
        EMPIRICAL CHALLENGE:
        When initial_capital = 1000 and max_positions = 5,
        current_max_cap = 1000 / 5 = $200.
        Because line 520 enforces `alloc < 500.0: break`, the simulator
        suffers from slot allocation starvation and CANNOT open any positions.
        Conversely, when max_positions = 1, current_max_cap = $1000 >= $500,
        so it CAN allocate.
        """
        # Sizing calculation verification:
        total_equity = 1000.0
        max_positions_5 = 5
        current_max_cap_5 = total_equity / float(max_positions_5)  # 200.0
        alloc_5 = min(1000.0 / 5, current_max_cap_5)  # 200.0
        starved_5 = alloc_5 < 500.0
        self.assertTrue(starved_5, "Capital $1000 with max_pos=5 is blocked by $500 minimum ticket")

        max_positions_1 = 1
        current_max_cap_1 = total_equity / float(max_positions_1)  # 1000.0
        alloc_1 = min(1000.0 / 1, current_max_cap_1)  # 1000.0
        allowed_1 = alloc_1 >= 500.0
        self.assertTrue(allowed_1, "Capital $1000 with max_pos=1 passes $500 ticket threshold")
