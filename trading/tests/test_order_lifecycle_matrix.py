"""#178: order-lifecycle matrix across TIFs and order types."""

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.market_calendar import get_eastern_tz_for_date
from trading.services.order_router import get_order_router


class OrderLifecycleMatrixTests(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.save(update_fields=["execution_mode"])
        self.portfolio = Portfolio.objects.create(
            name="Lifecycle Matrix",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ", latest_close_price=Decimal("100.00")
        )
        self.other = Stock.objects.create(
            ticker="BIL", name="SPDR T-Bill", latest_close_price=Decimal("100.00")
        )
        self.router = get_order_router(self.portfolio)

    def _hold(self, quantity=10):
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=quantity,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal(quantity) * Decimal("100.00"),
        )

    def test_market_order_fills_immediately(self):
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
        )

        self.assertEqual(trade.status, "FILLED")

    def test_limit_buy_fills_only_at_or_below_its_limit(self):
        order = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
        )

        self.assertEqual(
            self.router.evaluate_pending_orders(
                self.portfolio, {"QQQ": Decimal("101.00")}
            ),
            [],
        )
        filled = self.router.evaluate_pending_orders(
            self.portfolio, {"QQQ": Decimal("99.00")}
        )
        self.assertEqual([t.pk for t in filled], [order.pk])
        order.refresh_from_db()
        self.assertEqual(order.status, "FILLED")

    def test_stop_sell_triggers_below_its_stop(self):
        self._hold(5)
        order = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="SELL",
            order_type="STOP",
            quantity=5,
            price=Decimal("100.00"),
            stop_price=Decimal("90.00"),
        )

        self.assertEqual(
            self.router.evaluate_pending_orders(
                self.portfolio, {"QQQ": Decimal("95.00")}
            ),
            [],
        )
        filled = self.router.evaluate_pending_orders(
            self.portfolio, {"QQQ": Decimal("89.00")}
        )
        self.assertEqual([t.pk for t in filled], [order.pk])

    def test_gtc_limit_survives_past_its_session_while_day_expires(self):
        created = datetime(
            2026, 12, 1, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        gtc = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("50.00"),
            limit_price=Decimal("50.00"),
            time_in_force="GTC",
        )
        day = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.other,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("51.00"),
            limit_price=Decimal("51.00"),
            time_in_force="DAY",
        )
        from portfolio.models import Trade

        Trade.objects.filter(pk__in=[gtc.pk, day.pk]).update(created_at=created)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 2, 18, 0,
                tzinfo=get_eastern_tz_for_date(
                    date(2026, 12, 2)
                ),
            ),
        ):
            self.router.evaluate_pending_orders(
                self.portfolio, {"QQQ": Decimal("100.00")}
            )

        gtc.refresh_from_db()
        day.refresh_from_db()
        self.assertEqual(gtc.status, "PENDING")
        self.assertEqual(day.status, "CANCELLED")
