"""#234: explicit 23/5 DAY limit orders must not hit the thin-session DAY ban."""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services.order_router import get_order_router


class OvernightDayTifRouterTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Overnight DAY TIF",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="tif-user",
            snaptrade_account_id="tif-account",
            snaptrade_user_secret="tif-secret",
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        self.stock.latest_close_price = Decimal("100.00")

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_explicit_overnight_day_limit_reaches_the_broker(self):
        self_portfolio = self.portfolio
        self_stock = self.stock

        class _Executor:
            supports_extended_hours = True
            def __init__(self):
                self.calls = []

            def place_advanced_order(self, **kwargs):
                self.calls.append(kwargs)
                from portfolio.models import Trade

                return Trade.objects.create(
                    portfolio=self_portfolio,
                    stock=self_stock,
                    trade_type=kwargs["action"],
                    order_type=kwargs["order_type"],
                    quantity=kwargs["quantity"],
                    price=kwargs["price"],
                    limit_price=kwargs.get("limit_price"),
                    status="SUBMITTED",
                    external_order_id="night-day-1",
                    is_overnight=True,
                    is_settled=False,
                )

        executor = _Executor()
        with (
            patch(
                "trading.services.market_calendar.is_market_open",
                return_value=False,
            ),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
        ):
            trade = get_order_router(self.portfolio).route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=1,
                price=Decimal("100.00"),
                limit_price=Decimal("100.00"),
                time_in_force="DAY",
                extended_hours=True,
            )

        self.assertEqual(trade.external_order_id, "night-day-1")
        self.assertEqual(executor.calls[0]["time_in_force"], "DAY")
        self.assertTrue(executor.calls[0]["extended_hours"])
