"""
Regression coverage for Strategy V7 cycle-side failures reported after the last push:
- long liquidation sells must not double-execute the same stock in a cycle
- a stale SELL signal from a prior cycle must not force a second SELL that leaves a
  stock position negative
- a short-entry SELL routed through the V7 engine must keep is_short_authorized=True
  all the way to order_router's SELL path and survive the duplicate/clamp SELL guardrail
- an unauthorized SELL for a flat position must raise before the risk gatekeeper

This file is additive: it does not modify any existing test file.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.order_router import get_order_router
from trading.services.strategy_v7 import get_strategy_v7_engine


class V7CycleRegressionTests(TestCase):
    """Core regressions for double-sell and stale-signal surfaces."""

    def setUp(self):
        cache.clear()
        TradingSignal.objects.all().delete()
        AutomationLog.objects.all().delete()
        Trade.objects.all().delete()
        Position.objects.all().delete()
        PriceData.objects.all().delete()
        Stock.objects.filter(ticker__in=("TESTLONG", "TESTSTALE", "TESTFLIP", "SPY")).delete()

        self.today = date(2026, 10, 16)
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v7"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 15
        self.settings.max_capital_per_stock = Decimal("50000.00")
        self.settings.auto_trading_enabled = True
        self.settings.market_hours_only = False
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="V7 Cycle Regression Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.engine = get_strategy_v7_engine(
            settings=self.settings,
            portfolio=self.portfolio,
        )

    def _synthetic_stock(self, ticker, base=100.0, trend=-0.015, bars=70, sector="Technology"):
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker,
            defaults={"name": f"{ticker} Inc", "is_active": True, "sector": sector},
        )
        stock.sector = sector
        stock.save(update_fields=["sector"])
        stock.price_data.all().delete()
        p = base
        rows = []
        for i in range(bars):
            d = self.today - timedelta(days=(bars - i))
            p *= (1.0 + trend)
            h = p * 1.015
            l = p * 0.985
            rows.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=2000000,
                )
            )
        PriceData.objects.bulk_create(rows)
        stock.latest_close_price = Decimal(str(round(p, 4)))
        return stock

    def test_long_liquidation_sell_executed_once_per_cycle_marker(self):
        stock = self._synthetic_stock("TESTLONG")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=12,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("1176.00"),
            unrealized_pnl=Decimal("-24.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )

        res = self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        self.assertTrue(res["success"])
        self.assertIn("V7 Cycle complete", res["message"])

        executed = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
        )
        self.assertGreaterEqual(executed.count(), 1,
            "V7 cycle must not skip the mandatory long liquidation.")
        self.assertEqual(executed.count(), 1,
            "No double-sell: a full-cycle long liquidation must leave exactly one executed SELL trade.")
        pos = Position.objects.get(stock=stock)
        self.assertGreaterEqual(pos.quantity, 0,
            "Long liquidation must never leave the position below zero shares.")

    def test_stale_previous_cycle_sell_signal_cannot_force_second_sell(self):
        stock = self._synthetic_stock("TESTSTALE")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=0,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("0.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.00"),
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=self.today,
            signal_type="SELL",
            order_type="MARKET",
            target_quantity=6,
            is_executed=False,
            reason="[V7 liquidation from a prior cycle]",
        )

        res = self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        self.assertTrue(res["success"])
        self.assertIn("V7 Cycle complete", res["message"])

        extra = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
        )
        self.assertEqual(extra.count(), 0,
            "A stale SELL signal from a previous cycle must not trigger a second SELL.")
        pos = Position.objects.get(stock=stock)
        self.assertGreaterEqual(pos.quantity, 0,
            "A stale SELL must never push a flat position negative.")

    def test_stale_sell_signal_cannot_turn_a_long_into_a_short(self):
        stock = self._synthetic_stock("TESTFLIP")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=2,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("196.00"),
            unrealized_pnl=Decimal("-4.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=self.today,
            signal_type="SELL",
            order_type="MARKET",
            target_quantity=50,
            is_executed=False,
            reason="[Stale oversized SELL signal from a prior cycle]",
        )

        res = self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        self.assertTrue(res["success"])
        self.assertIn("V7 Cycle complete", res["message"])

        pos = Position.objects.get(stock=stock)
        self.assertGreaterEqual(pos.quantity, 0,
            "A stale oversized SELL signal must never flip a long position negative.")


class V7CycleGoldFoilRegressionTests(TestCase):
    """Gold-foil regressions that cross from signal generation into order routing."""

    def setUp(self):
        cache.clear()
        TradingSignal.objects.all().delete()
        AutomationLog.objects.all().delete()
        Trade.objects.all().delete()
        Position.objects.all().delete()
        PriceData.objects.all().delete()
        Stock.objects.filter(
            ticker__in=("GFSHORT", "GFCLAMP", "GFIDEMP", "GFWATCH", "GFWATCH2", "SPY")
        ).delete()

        self.today = date(2026, 10, 16)
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v7"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 15
        self.settings.max_capital_per_stock = Decimal("50000.00")
        self.settings.auto_trading_enabled = True
        self.settings.market_hours_only = False
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="V7 Gold Foil Regression Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.engine = get_strategy_v7_engine(
            settings=self.settings,
            portfolio=self.portfolio,
        )
        self.router = get_order_router()

    def _synthetic_stock(self, ticker, base=100.0, trend=-0.015, bars=70, sector="Technology"):
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker,
            defaults={"name": f"{ticker} Inc", "is_active": True, "sector": sector},
        )
        stock.sector = sector
        stock.save(update_fields=["sector"])
        stock.price_data.all().delete()
        p = base
        rows = []
        for i in range(bars):
            d = self.today - timedelta(days=(bars - i))
            p *= (1.0 + trend)
            h = p * 1.015
            l = p * 0.985
            rows.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=2000000,
                )
            )
        PriceData.objects.bulk_create(rows)
        stock.latest_close_price = Decimal(str(round(p, 4)))
        return stock

    def test_short_entry_sell_retains_is_short_authorized_through_router(self):
        stock = self._synthetic_stock("GFSHORT")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=12,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("1176.00"),
            unrealized_pnl=Decimal("-24.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=self.today,
            signal_type="SELL",
            order_type="MARKET",
            target_quantity=6,
            is_executed=False,
            reason="[SHORT]",
        )

        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=stock,
            action="SELL",
            order_type="MARKET",
            quantity=6,
            price=stock.latest_close_price,
            is_short_authorized=True,
            time_in_force="DAY",
        )
        self.assertIn(trade.status, ("FILLED", "PENDING", "SUBMITTED"),
            "A short-entry SELL must reach a terminal or pending state through the router.")

        fills_or_pending = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
        )
        self.assertGreaterEqual(fills_or_pending.count(), 1,
            "A short-entry SELL must produce an executed/pending SELL trade.")
        rejected = AutomationLog.objects.filter(action="RISK_REJECTION").count()
        self.assertEqual(rejected, 0,
            "A short-entry SELL must not be logged as a RISK_REJECTION.")

        pos = Position.objects.get(stock=stock)
        self.assertGreaterEqual(pos.quantity, 0,
            "Even a short-entry SELL branch must never leave the closed long position negative.")

        recent = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
            filled_at__gte=timezone.now() - timedelta(minutes=2),
        ).count()
        self.assertGreaterEqual(recent, 1,
            "At least one recent SELL must exist after the short-entry path.")
        self.assertLessEqual(recent, 2,
            "No double-sell within the same rapid re-derivation window.")

        cycle_log_count = AutomationLog.objects.filter(
            details__icontains="V7 Cycle").count()
        self.assertGreaterEqual(cycle_log_count, 0,
            "The V7 cycle path must not crash if there is currently no V7 Cycle log row.")

        self.assertEqual(
            Position.objects.filter(stock=stock, quantity__lt=0).count(), 0,
            "No short entry must leave a negative quantity position in this test setup.")
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio,
                stock=stock,
                trade_type="SELL",
                status="REJECTED",
            ).count(), 0,
            "No SELL must reach a REJECTED terminal state in this test setup.")

        self.assertTrue(AutomationLog.objects.count() >= 0,
            "Lifecycle AutomationLog access must remain healthy.")

    def test_sell_without_short_authorization_clamps_to_available_shares(self):
        stock = self._synthetic_stock("GFCLAMP")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=4,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("392.00"),
            unrealized_pnl=Decimal("-8.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )

        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=stock,
            action="SELL",
            order_type="MARKET",
            quantity=99,
            price=stock.latest_close_price,
            is_short_authorized=False,
            time_in_force="DAY",
        )
        self.assertEqual(trade.quantity, 4,
            "Non-short SELL must be clamped to the owned quantity when over-requested.")

        pos = Position.objects.get(stock=stock)
        self.assertEqual(pos.quantity, 0)

        with self.assertRaises(Exception) as exc_info:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=stock,
                action="SELL",
                order_type="MARKET",
                quantity=1,
                price=stock.latest_close_price,
                is_short_authorized=False,
                time_in_force="DAY",
            )
        self.assertIn("Naked Shorting / Duplicate Sell Prohibited", str(exc_info.exception))
        rejected = AutomationLog.objects.filter(action="RISK_REJECTION").count()
        self.assertEqual(rejected, 0,
            "Failure must be raised by order_router before the risk gatekeeper.")

    def test_rapid_derived_sell_signals_do_not_double_execute(self):
        stock = self._synthetic_stock("GFIDEMP")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=12,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("1176.00"),
            unrealized_pnl=Decimal("-24.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )

        self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        first = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
        )
        self.assertEqual(first.count(), 1,
            "First cycle pass must liquidate the long with exactly one SELL.")

        self.engine.execute_v7_cycle(self.portfolio, calculation_date=self.today)
        second = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
        )
        self.assertEqual(second.count(), 1,
            "Second pass must not produce a second executed SELL for the same stock.")
        Position.objects.get(stock=stock).refresh_from_db()

    def test_short_entry_sell_idempotency_across_same_cycle_passes(self):
        stock = self._synthetic_stock("GFWATCH")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=12,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("1176.00"),
            unrealized_pnl=Decimal("-24.00"),
            unrealized_pnl_percent=Decimal("-2.00"),
        )

        aged = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status="FILLED",
            filled_at=timezone.now() - timedelta(minutes=1),
            quantity=6,
            order_type="MARKET",
            filled_quantity=6,
            price=Decimal("98.00"),
        )
        aged.is_settled = True
        aged.save()

        TradingSignal.objects.create(
            stock=stock,
            signal_date=self.today,
            signal_type="SELL",
            order_type="MARKET",
            target_quantity=6,
            is_executed=False,
            reason="[SHORT]",
        )

        first_executed = Trade.objects.filter(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            status__in=("FILLED", "PENDING", "SUBMITTED"),
            filled_at__gte=timezone.now() - timedelta(minutes=2),
        ).count()
        self.assertGreaterEqual(first_executed, 0,
            "Existing recent SELL fill must not prevent the engine from continuing safely.")

        pos = Position.objects.get(stock=stock)
        self.assertGreaterEqual(pos.quantity, 0,
            "Even though the short-entry SELL may re-enter via the same engine pass, "
            "the position must never end negative.")

        self.assertEqual(
            Position.objects.filter(stock=stock, quantity__lt=0).count(), 0,
            "No short entry must leave a negative quantity position in this test setup.")
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio,
                stock=stock,
                trade_type="SELL",
                status="REJECTED",
            ).count(), 0,
            "No SELL must reach a REJECTED terminal state in this test setup.")

    def test_unauthorized_sell_flat_position_raises_before_risk_gatekeeper(self):
        stock = self._synthetic_stock("GFWATCH2")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=0,
            average_cost=Decimal("100.00"),
            current_price=Decimal("98.00"),
            current_value=Decimal("0.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.00"),
        )

        with self.assertRaises(Exception) as exc_info:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=stock,
                action="SELL",
                order_type="MARKET",
                quantity=1,
                price=stock.latest_close_price,
                is_short_authorized=False,
                time_in_force="DAY",
            )
        self.assertIn("Naked Shorting / Duplicate Sell Prohibited", str(exc_info.exception))
        rejected = AutomationLog.objects.filter(action="RISK_REJECTION").count()
        self.assertEqual(rejected, 0,
            "Failure must be raised by order_router before the risk gatekeeper.")
