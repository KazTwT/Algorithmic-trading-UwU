"""OCO sibling cancellation must use the Alpaca-direct executor."""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.order_router import get_order_router


class _AlpacaBroker:
    def __init__(self):
        self.status_checks = []
        self.cancelled = []

    def update_trade_status(self, trade):
        self.status_checks.append(trade.pk)
        trade.status = "FILLED"
        trade.filled_quantity = trade.quantity
        trade.filled_price = Decimal("120.0000")
        trade.order_value = Decimal(str(trade.quantity)) * trade.filled_price
        trade.save(
            update_fields=[
                "status",
                "filled_quantity",
                "filled_price",
                "order_value",
            ]
        )
        return True

    def cancel_order(self, order_id, portfolio=None):
        self.cancelled.append(order_id)
        return True


class AlpacaOcoSiblingCancellationTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Alpaca OCO Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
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
        self.parent = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("100.00"),
            status="FILLED",
            filled_quantity=10,
            filled_price=Decimal("100.00"),
            is_settled=True,
        )
        self.take_profit = self._child(
            order_type="LIMIT",
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            external_order_id="alp-tp",
        )
        self.stop_loss = self._child(
            order_type="STOP",
            price=Decimal("90.00"),
            stop_price=Decimal("90.00"),
            external_order_id="alp-sl",
        )
        self.internal_sibling = self._child(
            order_type="STOP",
            price=Decimal("80.00"),
            stop_price=Decimal("80.00"),
            external_order_id="ORD-INTERNAL-SL",
        )

    def _child(self, *, order_type, price, external_order_id, limit_price=None, stop_price=None):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type=order_type,
            quantity=10,
            price=price,
            limit_price=limit_price,
            stop_price=stop_price,
            status="PENDING",
            is_settled=False,
            parent_trade=self.parent,
            external_order_id=external_order_id,
        )

    def test_alpaca_direct_sibling_is_cancelled_at_alpaca(self):
        broker = _AlpacaBroker()
        router = get_order_router(self.portfolio)

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=broker,
            ),
        ):
            filled = router.evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("120.00")}
            )

        self.assertEqual([trade.pk for trade in filled], [self.take_profit.pk])
        # The selected Alpaca backend cancels the real Alpaca sibling; the
        # internal ORD- book id is never sent to a broker.
        self.assertEqual(broker.cancelled, ["alp-sl"])
        self.take_profit.refresh_from_db()
        self.stop_loss.refresh_from_db()
        self.internal_sibling.refresh_from_db()
        self.assertEqual(self.take_profit.status, "FILLED")
        self.assertEqual(self.stop_loss.status, "CANCELLED")
        self.assertEqual(self.internal_sibling.status, "CANCELLED")
