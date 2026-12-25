"""Tests for the live V10.1 dispatch host (the only strategy in the system)."""

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from portfolio.models import Portfolio, Position
from trading.models import PriceData, Stock, SystemSettings
from trading.services.engine_v10 import STRATEGY_KEY, V10Engine
from trading.services.strategy_v10 import CALM, RISK_OFF


def _weekdays(count, start=date(2023, 1, 2)):
    days, cursor = [], start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _series(days, base, drift, wobble=0.0015):
    """A trending series with a small alternating wobble so vol20 is non-zero."""
    prices = []
    for index in range(len(days)):
        price = base * ((1.0 + drift) ** index) * (1.0 + (wobble if index % 2 else -wobble))
        prices.append(price)
    return prices


class V10EngineTestCase(TestCase):
    def setUp(self):
        self.days = _weekdays(260)
        self.portfolio = Portfolio.objects.create(
            name="V10 Test",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )

    def write_ticker(self, ticker, prices):
        stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=round(price, 4),
                    high=round(price * 1.01, 4),
                    low=round(price * 0.99, 4),
                    close=round(price, 4),
                    adjusted_close=round(price, 4),
                    volume=1_000_000,
                )
                for day, price in zip(self.days, prices)
            ]
        )
        return stock

    def write_uptrend(self):
        self.write_ticker("QQQ", _series(self.days, 300.0, 0.0008))
        self.write_ticker("TQQQ", _series(self.days, 50.0, 0.0024))
        self.write_ticker("QLD", _series(self.days, 70.0, 0.0016))
        self.write_ticker("BIL", [100.0] * len(self.days))
        self.write_ticker("SPY", _series(self.days, 400.0, 0.0006))

    def engine(self):
        # The host acts on the last completed session in the fixture; the live
        # default (previous real NYSE session) is exercised separately.
        return V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.days[-1],
        )


class V10EnginePlanTests(V10EngineTestCase):
    def test_missing_midwindow_session_is_not_ready(self):
        """#63: a gap inside SMA200/vol20 must block the leverage plan."""
        from trading.services.market_calendar import is_trading_day

        self.write_uptrend()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = max(d for d in self.days[:-1] if is_trading_day(d))
        PriceData.objects.filter(stock=qqq, date=victim).delete()

        plan = self.engine().plan()

        self.assertFalse(plan["ready"])
        self.assertIn("missing trading session", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_zero_close_in_the_indicator_window_blocks_plan(self):
        self.write_uptrend()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = self.days[-3]
        PriceData.objects.filter(stock=qqq, date=victim).update(
            close=Decimal("0")
        )

        plan = self.engine().plan()

        self.assertFalse(plan["ready"])
        self.assertIn("unusable", plan["message"])

        PriceData.objects.filter(stock=qqq, date=victim).update(
            close=Decimal("300.00")
        )
        repaired = self.engine().plan()
        self.assertTrue(repaired["ready"], repaired["message"])

    def test_gap_outside_vol20_but_inside_confirmation_window_blocks_plan(self):
        """#63: a gap beyond the 20-day vol window still corrupts the ladder."""
        from trading.services.market_calendar import is_trading_day

        self.write_uptrend()
        qqq = Stock.objects.get(ticker="QQQ")
        last = self.days[-1]
        victim = None
        for day in reversed(self.days[:-1]):
            age = (last - day).days
            if 30 <= age <= 60 and is_trading_day(day):
                victim = day
                break
        self.assertIsNotNone(victim)
        PriceData.objects.filter(stock=qqq, date=victim).delete()

        plan = self.engine().plan()

        self.assertFalse(plan["ready"])
        self.assertIn("missing trading session", plan["message"])

    def test_ancient_raw_only_row_does_not_block_the_plan(self):
        """#57: only rows inside the indicator window gate the plan."""
        self.write_uptrend()
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=self.days[0] - timedelta(days=600),
            open_price=Decimal("100.0000"),
            high=Decimal("101.0000"),
            low=Decimal("99.0000"),
            close=Decimal("100.0000"),
            adjusted_close=None,
            volume=1000,
        )

        plan = self.engine().plan()

        self.assertTrue(plan["ready"], plan["message"])

    def test_calm_uptrend_targets_the_three_x_fund(self):
        self.write_uptrend()
        plan = self.engine().plan()
        self.assertTrue(plan["ready"])
        self.assertEqual(plan["strategy"], STRATEGY_KEY)
        self.assertEqual(plan["regime"], CALM)
        self.assertEqual(plan["holdings"], "TQQQ 100%")
        self.assertEqual(plan["targets"][0]["ticker"], "TQQQ")
        self.assertGreater(plan["targets"][0]["quantity"], 0)
        self.assertEqual(
            [stock.ticker for stock in plan["allocations"]], ["TQQQ"]
        )

    def test_regime_inputs_are_exposed_in_the_plan(self):
        self.write_uptrend()
        plan = self.engine().plan()

        self.assertTrue(plan["ready"])
        self.assertGreater(plan["qqq_sma50"], 0)
        self.assertGreater(plan["qqq_sma200"], 0)
        self.assertEqual(plan["ladder"], 0)
        self.assertEqual(plan["ladder_name"], CALM)
        self.assertAlmostEqual(plan["reentry_buffer_pct"], 1.25, places=2)
        self.assertTrue(plan["dual_sma_enabled"])
        self.assertTrue(plan["fast_above_slow"])
        self.assertIsNotNone(plan["distance_to_sma200_pct"])

    def test_decision_replay_is_cached_by_data_fingerprint(self):
        from unittest.mock import patch

        from django.core.cache import cache

        self.write_uptrend()
        cache.clear()
        engine = self.engine()

        with patch.object(
            engine, "load_bars", wraps=engine.load_bars
        ) as load_bars:
            first, first_error = engine.decision()
            second, second_error = engine.decision()

        self.assertEqual(first_error, "")
        self.assertEqual(second_error, "")
        self.assertEqual(first.regime, second.regime)
        self.assertEqual(load_bars.call_count, 1)

    def test_sizing_never_commits_more_than_equity(self):
        self.write_uptrend()
        plan = self.engine().plan()
        committed = sum(
            Decimal(entry["quantity"]) * Decimal(str(entry["price"]))
            for entry in plan["targets"]
        )
        self.assertLessEqual(committed, plan["equity"])
        self.assertAlmostEqual(float(committed / plan["equity"]), 1.0, places=2)

    def test_state_machine_is_replayed_not_persisted(self):
        self.write_uptrend()
        engine = V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.days[-1],
        )
        first = engine.plan()
        second = V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.days[-1],
        ).plan()
        self.assertEqual(
            [(t["ticker"], t["quantity"]) for t in first["targets"]],
            [(t["ticker"], t["quantity"]) for t in second["targets"]],
        )
        self.assertEqual(first["regime"], second["regime"])

    def test_missing_price_history_is_reported_not_traded(self):
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("QQQ", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_warmup_history_refuses_to_trade(self):
        # 60 sessions cannot produce a 200-day SMA. The strategy's own default
        # is cash, but the host must not execute that as "liquidate": an
        # unevaluable session is a no-op, not a sell signal.
        short_days = self.days[:60]
        self.days = short_days
        self.write_ticker("QQQ", _series(short_days, 300.0, 0.0008))
        self.write_ticker("BIL", [100.0] * len(short_days))
        held = self.write_ticker("AAPL", [180.0] * len(short_days))
        Position.objects.create(
            portfolio=self.portfolio,
            stock=held,
            quantity=10,
            average_cost=Decimal("180.00"),
            current_price=Decimal("180.00"),
            current_value=Decimal("1800.00"),
        )
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("not enough QQQ history", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_missing_target_price_refuses_to_rebalance(self):
        # QQQ decides fine, but there is no BIL quote to buy in risk-off: a
        # half-executed rotation is worse than none.
        self.write_ticker("QQQ", _series(self.days, 300.0, 0.0008))
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("no usable price", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_risk_off_holds_cash_and_sells_a_stale_holding(self):
        rising = self.days[:210]
        falling = self.days[210:]
        prices = _series(rising, 300.0, 0.0012) + [
            _series(rising, 300.0, 0.0012)[-1] * (0.985 ** (index + 1))
            for index in range(len(falling))
        ]
        self.write_ticker("QQQ", prices)
        self.write_ticker("TQQQ", [price * 0.3 for price in prices])
        self.write_ticker("QLD", [price * 0.55 for price in prices])
        self.write_ticker("BIL", [100.0] * len(self.days))
        stale = self.write_ticker("AAPL", [180.0] * len(self.days))
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stale,
            quantity=10,
            average_cost=Decimal("180.00"),
            current_price=Decimal("180.00"),
            current_value=Decimal("1800.00"),
        )

        plan = self.engine().plan()
        self.assertEqual(plan["regime"], RISK_OFF)
        self.assertEqual(plan["holdings"], "BIL 100%")
        allocation = {stock.ticker: quantity for stock, quantity in plan["allocations"].items()}
        self.assertGreater(allocation["BIL"], 0)
        self.assertEqual(allocation["AAPL"], 0)

    def test_unaffordable_target_refuses_instead_of_liquidating(self):
        # Equity below one share of the target must be a no-op, not a sell of
        # the existing book. Before the fix the engine emitted AAPL -> 0.
        self.portfolio.current_cash = Decimal("0.00")
        self.portfolio.total_value = Decimal("100.00")
        self.portfolio.save()
        held = self.write_ticker("AAPL", [10.0] * len(self.days))
        Position.objects.create(
            portfolio=self.portfolio,
            stock=held,
            quantity=10,
            average_cost=Decimal("10.00"),
            current_price=Decimal("10.00"),
            current_value=Decimal("100.00"),
        )
        self.write_ticker("QQQ", _series(self.days, 300.0, 0.0008))
        self.write_ticker("TQQQ", _series(self.days, 5000.0, 0.0001))
        self.write_ticker("BIL", [100.0] * len(self.days))

        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("cannot afford one share", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_universe_is_created_for_the_etf_basket(self):
        engine = self.engine()
        stocks = engine.ensure_universe()
        self.assertEqual(
            sorted(stocks), ["BIL", "QLD", "QQQ", "SPY", "TQQQ"]
        )
        self.assertTrue(Stock.objects.filter(ticker="TQQQ", sector="ETF").exists())


class V8SoleStrategySettingsTests(TestCase):
    def test_v8_is_the_only_choice(self):
        # V10.1 was retired on 2026-12-25: V8 is the only selectable engine.
        choices = [key for key, _ in SystemSettings.STRATEGY_CHOICES]
        self.assertEqual(choices, ["v8"])
        self.assertEqual(SystemSettings._meta.get_field("strategy").default, "v8")

    def test_legacy_strategy_value_is_coerced_on_save(self):
        # A row still holding a removed choice must never be persisted as one.
        settings = SystemSettings(strategy="v7")
        settings.save()
        settings.refresh_from_db()
        self.assertEqual(settings.strategy, "v8")

    def test_retired_v10_value_is_coerced_on_save(self):
        settings = SystemSettings(strategy="v10")
        settings.save()
        settings.refresh_from_db()
        self.assertEqual(settings.strategy, "v8")


class V10EngineDataIntegrityTests(V10EngineTestCase):
    """The live table's raw OHLC + adjusted close must become one adjusted series."""

    def test_load_bars_puts_the_whole_bar_on_the_adjusted_scale(self):
        stock, _ = Stock.objects.get_or_create(
            ticker="QQQ", defaults={"name": "QQQ"}
        )
        PriceData.objects.create(
            stock=stock,
            date=date(2024, 1, 2),
            open_price=Decimal("100"),
            high=Decimal("102"),
            low=Decimal("98"),
            close=Decimal("100"),
            adjusted_close=Decimal("50"),
            volume=1000,
        )
        bar = V10Engine().load_bars()["QQQ"][0]
        # A 2:1 split (or any adjustment) must move open/high/low with the
        # close; otherwise the simulator marks equity at a raw open and an
        # adjusted close and jumps by the split factor on the split date.
        self.assertAlmostEqual(bar.open, 50.0)
        self.assertAlmostEqual(bar.high, 51.0)
        self.assertAlmostEqual(bar.low, 49.0)
        self.assertAlmostEqual(bar.close, 50.0)
        self.assertEqual(bar.volume, 2000)
        # Sizing is the opposite view: a share trades at the raw close.
        self.assertEqual(
            V10Engine().sizing_prices()["QQQ"], Decimal("100")
        )

    def test_latest_quotes_reads_only_a_bounded_tail_per_ticker(self):
        self.write_uptrend()

        with CaptureQueriesContext(connection) as captured:
            quotes = self.engine().latest_quotes()

        price_queries = [
            query["sql"]
            for query in captured.captured_queries
            if "trading_pricedata" in query["sql"].lower()
        ]
        self.assertTrue(price_queries)
        for sql in price_queries:
            self.assertIn("LIMIT 10", sql.upper())
        self.assertIn("QQQ", quotes)

    def test_missing_last_session_is_reported_as_not_ready(self):
        # The synthetic book ends on Friday.  If Friday's QQQ bar never arrived
        # the replay ends on Thursday; trading Thursday's decision on Monday
        # would silently skip a whole session, so the host must refuse.
        self.write_uptrend()
        PriceData.objects.filter(
            stock__ticker="QQQ", date=self.days[-1]
        ).delete()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertFalse(plan["data_ready"])
        self.assertTrue(plan["decision_ready"])
        self.assertIn("stale data", plan["message"])
        self.assertEqual(plan["expected_session"], self.days[-1].isoformat())
        self.assertEqual(plan["allocations"], {})

    def test_partial_same_day_bar_is_ignored_not_traded(self):
        # A data feed can write today's partial bar before the close.  It must
        # not enter the decision (or block the completed session's decision):
        # the strategy acts on the last finished close only.
        self.write_uptrend()
        extra = self.days[-1] + timedelta(days=1)
        while extra.weekday() >= 5:
            extra += timedelta(days=1)
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=extra,
            open_price=Decimal("999"),
            high=Decimal("999"),
            low=Decimal("999"),
            close=Decimal("999"),
            volume=1000,
        )
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["as_of"], self.days[-1])
        self.assertTrue(plan["targets"])
        self.assertTrue(all(target["price"] < 900 for target in plan["targets"]))

    def test_live_default_expects_the_previous_nyse_session(self):
        from trading.services.market_calendar import (
            expected_decision_session,
            previous_trading_session,
        )
        from django.utils import timezone as dj_timezone

        # 2026-11-30 is a Monday; the completed close is Friday 2026-11-27.
        self.assertEqual(
            previous_trading_session(date(2026, 11, 30)), date(2026, 11, 27)
        )
        # A weekend/holiday still resolves to the prior trading day.
        self.assertEqual(
            previous_trading_session(date(2026, 11, 28)), date(2026, 11, 27)
        )
        # A holiday Monday resolves to the prior Friday, not the holiday.
        self.assertEqual(
            previous_trading_session(date(2026, 9, 7)), date(2026, 9, 4)
        )
        engine = V10Engine(portfolio=self.portfolio, settings=SystemSettings())
        self.assertEqual(
            engine.decision_date,
            None,
        )
        self.assertIsInstance(expected_decision_session(), date)

    def test_stale_target_price_refuses_to_rebalance(self):
        self.write_uptrend()
        # TQQQ's newest bar is one session behind the QQQ decision.
        PriceData.objects.filter(
            stock__ticker="TQQQ", date=self.days[-1]
        ).delete()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("stale price for target TQQQ", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_a_stray_bar_in_another_fund_does_not_block_the_cycle(self):
        self.write_uptrend()
        extra = self.days[-1] + timedelta(days=1)
        while extra.weekday() >= 5:
            extra += timedelta(days=1)
        bil = Stock.objects.get(ticker="BIL")
        PriceData.objects.create(
            stock=bil,
            date=extra,
            open_price=Decimal("100"),
            high=Decimal("100"),
            low=Decimal("100"),
            close=Decimal("100"),
            volume=1000,
        )
        plan = self.engine().plan()
        # QQQ did not trade that date, so it is not a V10 session and the
        # replay must not end on it (which used to mark the frame not-ready and
        # skip the cycle for a day the market never offered).
        self.assertTrue(plan["ready"])
        self.assertEqual(plan["as_of"], self.days[-1])

    def test_partial_engine_config_merges_over_defaults(self):
        engine = V10Engine(config={"reentry_buffer": 0.02})
        self.assertEqual(engine.config["reentry_buffer"], 0.02)
        self.assertEqual(engine.config["vol_calm"], 0.20)
        self.assertEqual(engine.config["cash_asset"], "BIL")
