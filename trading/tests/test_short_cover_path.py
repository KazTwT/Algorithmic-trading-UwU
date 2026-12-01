"""#13: short covers must route a real quantity/price through the order router."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings, TradingSignal
from trading.services.autotrader import AutoTraderService


class ShortCoverPathTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Short Cover Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("88.00"),
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=-5,
            average_cost=Decimal("90.00"),
            current_price=Decimal("90.00"),
            current_value=Decimal("-450.00"),
        )
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date="2026-11-30",
            signal_type="BUY",
            target_quantity=None,
            reason="[SHORT] cover legacy short",
        )

    def test_cover_uses_position_price_and_integer_quantity(self):
        service = AutoTraderService(portfolio=self.portfolio)
        trade = MagicMock()
        trade.status = "SUBMITTED"
        service.order_router = MagicMock()
        service.order_router.route_order.return_value = trade

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=False,
        ):
            result = service._execute_sell(self.signal, self.position)

        self.assertIs(result, trade)
        kwargs = service.order_router.route_order.call_args.kwargs
        self.assertEqual(kwargs["action"], "BUY")
        self.assertEqual(kwargs["quantity"], 5)  # whole-share cover
        self.assertEqual(kwargs["price"], Decimal("90.00"))
        self.assertTrue(kwargs["is_short_cover"])
        # The old bug passed a tuple and invented a $100 cover price.
        self.assertNotEqual(kwargs["price"], Decimal("100.00"))
        # Decimal(5) and int(5) compare equal; the position schema now allows
        # fractional units, so the exact numeric value matters, not the type.

    def test_cover_falls_back_to_last_close_never_a_fabricated_price(self):
        self.position.current_price = None
        self.position.save(update_fields=["current_price"])
        service = AutoTraderService(portfolio=self.portfolio)
        service.order_router = MagicMock()
        service.order_router.route_order.return_value = MagicMock(status="SUBMITTED")

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=False,
        ):
            service._execute_sell(self.signal, self.position)

        kwargs = service.order_router.route_order.call_args.kwargs
        self.assertEqual(kwargs["price"], Decimal("88.00"))
