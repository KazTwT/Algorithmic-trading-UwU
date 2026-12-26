"""Audit guards for the SystemSettings defaults (TASKS.md item 22).

The defaults are what a fresh install runs with, so the ones that gate money
must be safe and the ones that gate risk must be sized for the leveraged
books.  These tests pin the values the audit signed off on.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService


class SystemSettingsDefaultAuditTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()

    def test_money_switches_default_off(self):
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertFalse(self.settings.rapid_fire_enabled)
        self.assertFalse(self.settings.kill_switch_active)
        self.assertFalse(self.settings.circuit_breaker_triggered)
        self.assertFalse(self.settings.short_selling_enabled)
        self.assertFalse(self.settings.developer_mode)

    def test_execution_defaults_are_regular_session_only(self):
        # The 23/5 overnight policy was retired with V10.1; the regular-session
        # guard is the only execution window left.
        self.assertFalse(hasattr(self.settings, "overnight_execution_mode"))
        self.assertTrue(self.settings.market_hours_only)
        self.assertTrue(self.settings.auto_kill_switch_on_anomaly)

    def test_strategy_and_mode_are_valid_choices(self):
        strategies = [c[0] for c in SystemSettings.STRATEGY_CHOICES]
        modes = [c[0] for c in SystemSettings.EXECUTION_MODE_CHOICES]
        self.assertIn(self.settings.strategy, strategies)
        self.assertIn(self.settings.execution_mode, modes)

    def test_circuit_breaker_default_is_sized_for_the_leveraged_book(self):
        # V8 headline series: 2.05% daily vol, worst day -12.78%.  A 5% default
        # was a 2.4-sigma day (34 of 2260 sessions); 10% is 4.9-sigma (2 of 2260).
        self.assertEqual(self.settings.circuit_breaker_drawdown_pct, Decimal("10.00"))


class CircuitBreakerDefaultThresholdTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.circuit_breaker_triggered = False
        self.settings.circuit_breaker_triggered_at = None
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Breaker Default Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("8000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="CASY", name="Casey's General Stores")
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("2000.00"),
        )

    def _breaker(self, current_value):
        service = AutoTraderService(portfolio=self.portfolio)
        return service.check_circuit_breaker(
            calculation_date=date(2026, 12, 24),
            log_alert=False,
            positions=[self.position],
            current_value=Decimal(current_value),
        )

    def test_five_percent_day_does_not_trip_the_default_breaker(self):
        result = self._breaker("9500.00")
        self.assertFalse(result["triggered"])

    def test_ten_percent_day_trips_the_default_breaker(self):
        result = self._breaker("9000.00")
        self.assertTrue(result["triggered"])
