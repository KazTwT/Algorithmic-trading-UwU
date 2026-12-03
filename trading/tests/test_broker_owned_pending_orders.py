"""#224: the pending evaluator must not locally fill broker-owned orders."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import PriceData, Stock, SystemSettings
from trading.services.order_router import get_order_router


class BrokerOwnedPendingOrderTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Broker Ownership",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="owner-user",
            snaptrade_account_id="owner-account",
            snaptrade_user_secret="owner-secret",
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 12, 1),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )

    def _order(self, external_order_id):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            is_settled=False,
            external_order_id=external_order_id,
        )

    def test_broker_owned_order_is_not_filled_locally_in_paper_mode(self):
        trade = self._order("alp-owned-1")

        filled = get_order_router(self.portfolio).evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("100.00")}
        )

        self.assertEqual(filled, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertIn("Broker-owned order", trade.error_message)

    def test_internal_paper_order_still_fills(self):
        trade = self._order("ORD-internal-1")

        filled = get_order_router(self.portfolio).evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("100.00")}
        )

        self.assertEqual([t.pk for t in filled], [trade.pk])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")

    def test_broker_owned_order_is_not_filled_when_connection_is_lost(self):
        self.settings.execution_mode = "broker"
        self.settings.save()
        trade = self._order("alp-owned-2")

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=False,
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("100.00")}
            )

        self.assertEqual(filled, [])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "SUBMITTED")
        self.assertIn("Broker-owned order", trade.error_message)

    def test_broker_owned_order_is_reconciled_when_the_broker_is_connected(self):
        self.settings.execution_mode = "broker"
        self.settings.save()
        trade = self._order("alp-owned-3")

        class _Broker:
            def __init__(self):
                self.checks = []

            def update_trade_status(self, row):
                self.checks.append(row.pk)
                row.status = "FILLED"
                row.filled_quantity = row.quantity
                row.filled_price = Decimal("100.00")
                row.order_value = Decimal(row.quantity) * row.filled_price
                row.save(
                    update_fields=[
                        "status",
                        "filled_quantity",
                        "filled_price",
                        "order_value",
                    ]
                )
                return True

        broker = _Broker()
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
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("100.00")}
            )

        self.assertEqual([row.pk for row in filled], [trade.pk])
        self.assertEqual(broker.checks, [trade.pk])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")

    def test_broker_confirmed_buy_settles_despite_zero_local_cash(self):
        """#255: broker-owned fills must not be rejected on stale local cash."""
        self.settings.execution_mode = "broker"
        self.settings.save()
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            current_cash=Decimal("0.00")
        )
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            is_settled=False,
            external_order_id="alp-owned-buy-1",
        )

        class _Broker:
            def update_trade_status(self, row):
                row.status = "FILLED"
                row.filled_quantity = row.quantity
                row.filled_price = Decimal("100.00")
                row.order_value = Decimal(row.quantity) * row.filled_price
                row.save(
                    update_fields=[
                        "status",
                        "filled_quantity",
                        "filled_price",
                        "order_value",
                    ]
                )
                return True

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=_Broker(),
            ),
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("100.00")}
            )

        self.assertEqual([row.pk for row in filled], [trade.pk])
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, 11)
