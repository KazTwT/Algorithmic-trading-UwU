"""#202/#203: an OCO leg is CANCELLED only after the broker confirms."""

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.cancel_status import (
    get_cancel_status,
    reset_cancel_status,
)
from trading.services.order_router import get_order_router
from trading.services.watchdog import check_system_health


class _Broker:
    def __init__(self, cancel_result=True, cancel_error=None):
        self.cancel_result = cancel_result
        self.cancel_error = cancel_error
        self.cancelled = []
        self.status_at_cancel = []

    def update_trade_status(self, trade):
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
        local = Trade.objects.filter(external_order_id=order_id).first()
        if local is not None:
            self.status_at_cancel.append(local.status)
        if self.cancel_error is not None:
            raise self.cancel_error
        return self.cancel_result


class OcoCancelConfirmationTests(TestCase):
    def setUp(self):
        reset_cancel_status()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="OCO Cancel Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust"
        )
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

    def tearDown(self):
        reset_cancel_status()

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

    def _evaluate(self, broker, ticks=None):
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
            return router.evaluate_pending_orders(
                self.portfolio,
                ticks=ticks if ticks is not None else {"QQQ": Decimal("120.00")},
            )

    def _audit_events(self, event_type, trade_id):
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        if not path.exists():
            return []
        events = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if (
                record.get("event_type") == event_type
                and record.get("trade_id") == trade_id
            ):
                events.append(record)
        return events

    def test_sibling_is_not_cancelled_before_the_broker_confirms(self):
        broker = _Broker(cancel_result=False)

        filled = self._evaluate(broker)

        self.assertEqual([trade.pk for trade in filled], [self.take_profit.pk])
        self.take_profit.refresh_from_db()
        self.stop_loss.refresh_from_db()
        self.assertEqual(self.take_profit.status, "FILLED")
        # The broker did not confirm, so the opposite leg may still be live.
        self.assertEqual(self.stop_loss.status, "PENDING")
        self.assertIn(
            "awaiting broker cancellation confirmation",
            self.stop_loss.error_message,
        )
        self.assertEqual(broker.cancelled, ["alp-sl"])
        # The row was still open when the broker was asked: it is only flipped
        # to CANCELLED after a confirmed cancel.
        self.assertEqual(broker.status_at_cancel, ["PENDING"])
        self.assertTrue(
            self._audit_events("ORDER_CANCEL_UNCONFIRMED", self.stop_loss.pk)
        )

    def test_next_pass_cancels_the_leg_once_the_broker_confirms(self):
        broker = _Broker(cancel_result=False)
        self._evaluate(broker)
        self.stop_loss.refresh_from_db()
        self.assertEqual(self.stop_loss.status, "PENDING")

        broker.cancel_result = True
        self._evaluate(broker, ticks={})

        self.stop_loss.refresh_from_db()
        self.assertEqual(self.stop_loss.status, "CANCELLED")
        self.assertIn("OCO bracket completion", self.stop_loss.error_message)
        self.assertEqual(broker.cancelled, ["alp-sl", "alp-sl"])
        self.assertEqual(broker.status_at_cancel, ["PENDING", "PENDING"])
        self.assertEqual(get_cancel_status()["consecutive_unconfirmed"], 0)

    def test_broker_exception_keeps_the_leg_open_and_is_audited(self):
        broker = _Broker(cancel_error=RuntimeError("cancellation endpoint 503"))

        self._evaluate(broker)

        self.stop_loss.refresh_from_db()
        self.assertEqual(self.stop_loss.status, "PENDING")
        self.assertIn("awaiting broker cancellation confirmation", self.stop_loss.error_message)
        self.assertEqual(get_cancel_status()["consecutive_unconfirmed"], 1)
        self.assertTrue(
            self._audit_events("ORDER_CANCEL_UNCONFIRMED", self.stop_loss.pk)
        )

    def test_three_unconfirmed_cancels_degrade_health_and_a_confirm_resets_it(self):
        broker = _Broker(cancel_result=False)
        router = get_order_router(self.portfolio)
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()

        with (
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=broker,
            ),
        ):
            for _ in range(3):
                self.assertFalse(
                    router.cancel_order(self.stop_loss.pk, reason="retry")
                )

        status = get_cancel_status()
        self.assertEqual(status["consecutive_unconfirmed"], 3)
        self.assertFalse(status["healthy"])

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertEqual(
            health["order_cancels"]["consecutive_unconfirmed"], 3
        )
        self.assertFalse(health["order_cancels"]["healthy"])

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)

        broker.cancel_result = True
        with (
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=broker,
            ),
        ):
            self.assertTrue(
                router.cancel_order(self.stop_loss.pk, reason="operator retry")
            )

        self.assertEqual(get_cancel_status()["consecutive_unconfirmed"], 0)
        self.stop_loss.refresh_from_db()
        self.assertEqual(self.stop_loss.status, "CANCELLED")
