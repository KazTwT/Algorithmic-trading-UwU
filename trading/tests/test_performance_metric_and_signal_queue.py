"""Daily breaker baseline exists; portfolio lifecycle keeps the global queue."""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from portfolio.models import PerformanceMetric, Portfolio, Position
from trading.models import Stock, SystemSettings, TradingSignal
from trading.services.risk_manager import RiskGuardrailService


class DailyPerformanceMetricTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.circuit_breaker_drawdown_pct = Decimal("5.00")
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.save()

        self.today = timezone.now().date()
        self.yesterday = self.today - timedelta(days=1)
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
