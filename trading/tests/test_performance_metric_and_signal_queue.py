"""Daily breaker baseline exists; portfolio lifecycle keeps the global queue."""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from portfolio.models import PerformanceMetric, Portfolio, Position
from trading.models import Stock, SystemSettings, TradingSignal
from trading.services.market_calendar import previous_trading_session
from trading.services.risk_manager import RiskGuardrailService


class DailyPerformanceMetricTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.circuit_breaker_drawdown_pct = Decimal("5.00")
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.save()

        self.today = timezone.now().date()
        self.yesterday = previous_trading_session(self.today)
        self.portfolio = Portfolio.objects.create(
            name="Live Baseline Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("100000.00"),
            broker_total_equity=Decimal("100000.00"),
            snaptrade_account_id="live-account",
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=1,
            average_cost=Decimal("1000.00"),
            current_price=Decimal("1000.00"),
            current_value=Decimal("1000.00"),
        )

    def test_record_daily_upserts_one_row(self):
        metric = PerformanceMetric.record_daily(self.portfolio, self.yesterday)
        self.assertEqual(metric.total_value, Decimal("100000.00"))

        self.portfolio.broker_total_equity = Decimal("98000.00")
        self.portfolio.save(update_fields=["broker_total_equity"])
        updated = PerformanceMetric.record_daily(self.portfolio, self.yesterday)

        self.assertEqual(updated.pk, metric.pk)
        self.assertEqual(
            PerformanceMetric.objects.filter(
                portfolio=self.portfolio, date=self.yesterday
            ).count(),
            1,
        )
        self.assertEqual(updated.total_value, Decimal("98000.00"))

    def test_record_daily_refuses_a_non_trading_day(self):
        saturday = date(2026, 12, 5)
        self.assertFalse(
            PerformanceMetric.objects.filter(
                portfolio=self.portfolio, date=saturday
            ).exists()
        )

        self.assertIsNone(
            PerformanceMetric.record_daily(self.portfolio, saturday)
        )
        self.assertFalse(
            PerformanceMetric.objects.filter(
                portfolio=self.portfolio, date=saturday
            ).exists()
        )

    def test_written_baseline_makes_the_live_breaker_trip(self):
        PerformanceMetric.record_daily(self.portfolio, self.yesterday)
        self.portfolio.broker_total_equity = Decimal("90000.00")
        self.portfolio.save(update_fields=["broker_total_equity"])

        result = RiskGuardrailService.check_circuit_breaker(
            self.portfolio, calculation_date=self.today, log_alert=False
        )

        self.assertTrue(result["triggered"])
        self.assertEqual(result["baseline_value"], Decimal("100000.00"))


class PortfolioLifecycleSignalQueueTests(TestCase):
    def setUp(self):
        self.stock = Stock.objects.create(ticker="TQQQ", name="ProShares UltraPro QQQ")
        self.first = Portfolio.objects.create(
            name="First Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.second = Portfolio.objects.create(
            name="Second Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date(2026, 11, 30),
            signal_type="BUY",
            target_quantity=1,
        )

    def test_deactivating_one_portfolio_keeps_the_global_signal_queue(self):
        self.first.is_active = False
        self.first.save(update_fields=["is_active"])

        self.assertTrue(TradingSignal.objects.filter(pk=self.signal.pk).exists())

    def test_deleting_one_portfolio_keeps_the_global_signal_queue(self):
        self.first.delete()

        self.assertTrue(TradingSignal.objects.filter(pk=self.signal.pk).exists())


class EasternTradingDayMetricTests(TestCase):
    """#297: the cycle must key its trading day to ET, not UTC."""

    def setUp(self):
        from datetime import datetime, timezone as dt_timezone
        from unittest.mock import patch

        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.circuit_breaker_drawdown_pct = Decimal("5.00")
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="ET Trading Day",
            initial_cash=Decimal("120000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("120000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=1,
            average_cost=Decimal("1000.00"),
            current_price=Decimal("1000.00"),
            current_value=Decimal("1000.00"),
        )
        # Friday 2026-12-04 20:05 ET == Saturday 2026-12-05 01:05 UTC.
        self.friday_post_close = datetime(
            2026, 12, 5, 1, 5, tzinfo=dt_timezone.utc
        )
        self._patch = patch
        self._datetime = datetime
        self._dt_timezone = dt_timezone

    def _run_post_close_cycle(self):
        from trading.services.autotrader import AutoTraderService

        service = AutoTraderService(portfolio=self.portfolio)
        service.maintain_overnight_window = lambda: {"cancelled": 0}
        service.overnight_maintenance_due = lambda: False
        service.sync_and_evaluate_pending_orders = lambda: []
        service.check_emergency_kill_switch = lambda **kwargs: {
            "triggered": False,
            "reason": "",
        }
        not_ready = {
            "ready": False,
            "message": "test plan not ready",
            "regime": "RISK_OFF",
            "strategy": "v10",
        }
        with (
            self._patch(
                "trading.services.autotrader.timezone.now",
                return_value=self.friday_post_close,
            ),
            self._patch(
                "trading.services.engine_v10.V10Engine.plan",
                return_value=not_ready,
            ),
        ):
            return service.run_cycle(force=True)

    def test_post_close_cycle_does_not_create_a_saturday_metric(self):
        self._run_post_close_cycle()

        self.assertFalse(
            PerformanceMetric.objects.filter(
                portfolio=self.portfolio, date=date(2026, 12, 5)
            ).exists()
        )

    def test_post_close_cycle_does_not_overwrite_the_friday_close(self):
        PerformanceMetric.objects.create(
            portfolio=self.portfolio,
            date=date(2026, 12, 4),
            total_value=Decimal("120000.00"),
            cash_value=Decimal("0.00"),
            positions_value=Decimal("1000.00"),
        )
        self.portfolio.broker_total_equity = Decimal("105000.00")
        self.portfolio.save(update_fields=["broker_total_equity"])

        self._run_post_close_cycle()

        friday = PerformanceMetric.objects.get(
            portfolio=self.portfolio, date=date(2026, 12, 4)
        )
        self.assertEqual(friday.total_value, Decimal("120000.00"))
        result = RiskGuardrailService.check_circuit_breaker(
            self.portfolio,
            calculation_date=date(2026, 12, 7),
            log_alert=False,
        )
        self.assertEqual(result["baseline_value"], Decimal("120000.00"))
        self.assertTrue(result["triggered"])
