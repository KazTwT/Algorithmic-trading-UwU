"""#195: read-only dashboard/signals/portfolio GETs must not write rows."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import (
    AutomationLog,
    MomentumScore,
    PriceData,
    Stock,
    SystemSettings,
    TradingSignal,
)
from trading.tests.support import AuthenticatedTestCase as TestCase


def _snapshot():
    return {
        "portfolios": list(Portfolio.objects.order_by("id").values()),
        "positions": list(Position.objects.order_by("id").values()),
        "trades": list(Trade.objects.order_by("id").values()),
        "stocks": list(Stock.objects.order_by("id").values()),
        "prices": list(PriceData.objects.order_by("id").values()),
        "signals": list(TradingSignal.objects.order_by("id").values()),
        "settings": list(SystemSettings.objects.order_by("id").values()),
        "momentum": list(MomentumScore.objects.order_by("id").values()),
        "logs": list(AutomationLog.objects.order_by("id").values()),
    }


class ReadOnlyGetContractTests(TestCase):
    def setUp(self):
        cache.clear()
        self.settings = SystemSettings.get_settings()
        self.settings.target_portfolio = None
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Read Only Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("9000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 11, 25),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=16 * 60,
        )
        TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=2,
            target_value=Decimal("0"),
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

    def test_every_read_only_get_is_write_free(self):
        routes = [
            reverse("trading:dashboard"),
            reverse("trading:dashboard_direct"),
            reverse("trading:portfolio_direct"),
            reverse("trading:home"),
            reverse("trading:dashboard_alt"),
            reverse("trading:portfolio_list"),
            reverse("trading:create_portfolio"),
            reverse("trading:portfolio_detail", args=[self.portfolio.id]),
            reverse("trading:trading_signals"),
            reverse("trading:momentum_scores"),
        ]

        for route in routes:
            with self.subTest(route=route):
                cache.clear()
                before = _snapshot()
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200, route)
                self.assertEqual(_snapshot(), before, route)

    def test_dashboard_and_portfolio_list_do_not_create_a_portfolio(self):
        Portfolio.objects.all().delete()

        for route in (
            reverse("trading:dashboard"),
            reverse("trading:portfolio_list"),
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Portfolio.objects.exists())
