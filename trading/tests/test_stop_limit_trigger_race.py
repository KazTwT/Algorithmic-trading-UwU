"""#53: a STOP_LIMIT trigger must not resurrect a concurrently cancelled order."""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.db_concurrency import atomic_transaction as real_atomic
from trading.services.order_router import get_order_router


class StopLimitTriggerRaceTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Stop Limit Race",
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
            quantity=5,
            average_cost=Decimal("100.00"),
            current_price=Decimal("94.00"),
            current_value=Decimal("470.00"),
        )
        self.trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="STOP_LIMIT",
            quantity=5,
            price=Decimal("96.00"),
            stop_price=Decimal("95.00"),
            limit_price=Decimal("96.00"),
            status="PENDING",
            is_settled=False,
            time_in_force="GTC",
        )

    def test_concurrent_cancel_is_not_overwritten_by_the_trigger(self):
        def cancel_before_write():
            # Simulate a cancel that committed after the evaluator's freshness
            # read but before its trigger write.
            Trade.objects.filter(pk=self.trade.pk).update(status="CANCELLED")
            return real_atomic()

        router = get_order_router(self.portfolio)
        with patch(
            "trading.services.db_concurrency.atomic_transaction",
            side_effect=cancel_before_write,
        ):
            filled = router.evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("94.00")}
            )

        self.assertEqual(filled, [])
        self.trade.refresh_from_db()
        self.assertEqual(self.trade.status, "CANCELLED")
        self.assertFalse(self.trade.is_settled)
        # The cancelled order was not triggered, so no shares moved.
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, 5)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"))

    def test_already_cancelled_order_is_never_triggered(self):
        Trade.objects.filter(pk=self.trade.pk).update(status="CANCELLED")

        router = get_order_router(self.portfolio)
        filled = router.evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("94.00")}
        )

        self.assertEqual(filled, [])
        self.trade.refresh_from_db()
        self.assertEqual(self.trade.status, "CANCELLED")
        self.assertEqual(
            Position.objects.get(
                portfolio=self.portfolio, stock=self.stock
            ).quantity,
            5,
        )

    def test_trigger_still_marks_an_open_order(self):
        router = get_order_router(self.portfolio)
        router.evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("94.00")}
        )

        self.trade.refresh_from_db()
        self.assertEqual(self.trade.status, "TRIGGERED")
        self.assertEqual(
            Position.objects.get(
                portfolio=self.portfolio, stock=self.stock
            ).quantity,
            5,
        )
