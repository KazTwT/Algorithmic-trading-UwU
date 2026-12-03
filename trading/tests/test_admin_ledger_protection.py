"""#159: the Django admin must not hard-delete the ledger or V10 history."""

from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from portfolio.models import PerformanceMetric, Portfolio, Position, Trade
from trading.models import PriceData, Stock


class AdminLedgerProtectionTests(TestCase):
    def setUp(self):
        self.superuser = get_user_model().objects.create_superuser(
            username="admin-root",
            email="root@example.com",
            password="root-password",
        )
        self.client.force_login(self.superuser)
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        self.portfolio = Portfolio.objects.create(
            name="Admin Protection",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.price = PriceData.objects.create(
            stock=self.stock,
            date="2026-11-25",
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=1,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("100.00"),
        )
        self.trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="FILLED",
        )
        self.metric = PerformanceMetric.objects.create(
            portfolio=self.portfolio,
            date="2026-11-25",
            total_value=Decimal("1000.00"),
            cash_value=Decimal("1000.00"),
            positions_value=Decimal("0.00"),
            daily_return=Decimal("0.00"),
            cumulative_return=Decimal("0.00"),
        )

    def test_delete_views_are_forbidden_for_superusers(self):
        cases = (
            ("admin:trading_stock_delete", self.stock.pk),
            ("admin:trading_pricedata_delete", self.price.pk),
            ("admin:portfolio_portfolio_delete", self.portfolio.pk),
            ("admin:portfolio_position_delete", self.position.pk),
            ("admin:portfolio_trade_delete", self.trade.pk),
            ("admin:portfolio_performancemetric_delete", self.metric.pk),
        )

        for url_name, pk in cases:
            with self.subTest(url=url_name):
                response = self.client.get(reverse(url_name, args=[pk]))
                self.assertEqual(response.status_code, 403)

        self.assertTrue(Stock.objects.filter(pk=self.stock.pk).exists())
        self.assertTrue(PriceData.objects.filter(pk=self.price.pk).exists())
        self.assertTrue(Portfolio.objects.filter(pk=self.portfolio.pk).exists())
        self.assertTrue(Position.objects.filter(pk=self.position.pk).exists())
        self.assertTrue(Trade.objects.filter(pk=self.trade.pk).exists())
        self.assertTrue(
            PerformanceMetric.objects.filter(pk=self.metric.pk).exists()
        )

    def test_registered_admins_deny_delete_and_bulk_action(self):
        for model in (Stock, PriceData, Portfolio, Position, Trade, PerformanceMetric):
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]
                self.assertFalse(model_admin.has_delete_permission(None))
