"""Immediate fills must leave an ORDER_EXEC audit row.

``evaluate_pending_orders`` writes an ``ORDER_EXEC`` SUCCESS row for every
fill it confirms, but a fill that settles inside ``route_order`` (a
broker-confirmed market order or an immediate paper fill) wrote nothing, so
the activity log and the audit export missed every immediate fill.  The live
V8 book showed the gap: 15 FILLED trades since 2026-12-21 with no matching
``ORDER_EXEC`` SUCCESS row.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.order_router import get_order_router


class _FillAlpacaClient:
    """A broker that accepts immediately and fills on the status poll."""

    def __init__(self, fill_price):
        self.fill_price = fill_price
        self.orders = {}
        self.seq = 0

    def submit_order(self, **kwargs):
        self.seq += 1
        order_id = f"ord-{self.seq}"
        self.orders[order_id] = {
            "symbol": kwargs["symbol"],
            "qty": int(float(kwargs["qty"])),
        }
        return {
            "id": order_id,
            "status": "accepted",
            "filled_qty": "0",
            "filled_avg_price": None,
        }

    def get_order(self, order_id):
        rec = self.orders[order_id]
        return {
            "id": order_id,
            "status": "filled",
            "filled_qty": str(rec["qty"]),
            "filled_avg_price": str(self.fill_price),
        }


class _AcceptedAlpacaClient:
    """A broker that accepts the order and never reports a fill."""

    def submit_order(self, **kwargs):
        return {
            "id": "ord-accepted",
            "status": "accepted",
            "filled_qty": "0",
            "filled_avg_price": None,
        }

    def get_order(self, order_id):
        return {
            "id": order_id,
            "status": "accepted",
            "filled_qty": "0",
            "filled_avg_price": None,
        }


class _AuditBase(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Order Exec Audit Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )

    def _success_rows(self):
        return AutomationLog.objects.filter(action="ORDER_EXEC", status="SUCCESS")


class BrokerConfirmedFillAuditTests(_AuditBase):
    def _route(self, client, **kwargs):
        executor = AlpacaExecutionService(client=client)
        router = get_order_router(self.portfolio)
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
        ):
            return router.route_order(
                portfolio=self.portfolio, stock=self.stock, **kwargs
            )

    def test_broker_confirmed_fill_writes_order_exec_success_row(self):
        trade = self._route(
            _FillAlpacaClient(Decimal("100.25")),
            action="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
        )

        self.assertEqual(trade.status, "FILLED")
        rows = self._success_rows()
        self.assertEqual(rows.count(), 1)
        row = rows.get()
        self.assertIn("Filled MARKET BUY 5 shs AAPL @ $100.25", row.details)
        self.assertIn("Total Value: $501.25", row.details)
        self.assertEqual(row.trades_count, 1)
        self.assertEqual(row.total_value, Decimal("501.25"))

    def test_broker_order_still_working_writes_no_success_row(self):
        with patch("trading.services.order_router.time.sleep"):
            trade = self._route(
                _AcceptedAlpacaClient(),
                action="BUY",
                order_type="MARKET",
                quantity=5,
                price=Decimal("100.00"),
            )

        self.assertNotEqual(trade.status, "FILLED")
        self.assertEqual(self._success_rows().count(), 0)


class PaperMarketFillAuditTests(_AuditBase):
    def setUp(self):
        super().setUp()
        self.settings.execution_mode = "paper"
        self.settings.save()

    def test_paper_market_fill_writes_order_exec_success_row(self):
        router = get_order_router(self.portfolio)
        trade = router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
        )

        self.assertEqual(trade.status, "FILLED")
        rows = self._success_rows()
        self.assertEqual(rows.count(), 1)
        row = rows.get()
        self.assertIn("Filled MARKET BUY 5 shs AAPL @ $100.00", row.details)
        self.assertEqual(row.total_value, Decimal("500.00"))

    def test_paper_limit_order_does_not_log_until_it_fills(self):
        router = get_order_router(self.portfolio)
        trade = router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("90.00"),
            limit_price=Decimal("90.00"),
        )

        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(self._success_rows().count(), 0)

        router.evaluate_pending_orders(
            self.portfolio, ticks={"AAPL": Decimal("89.00")}
        )

        rows = self._success_rows()
        self.assertEqual(rows.count(), 1)
        self.assertIn("Filled LIMIT BUY 5 shs AAPL", rows.get().details)


class FillTagMappingTests(_AuditBase):
    def test_stop_fill_is_tagged_stop_loss(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="STOP",
            quantity=5,
            price=Decimal("95.00"),
            filled_price=Decimal("94.50"),
            filled_quantity=5,
            order_value=Decimal("472.50"),
            status="FILLED",
        )

        get_order_router(self.portfolio)._log_fill_executed(trade)

        row = AutomationLog.objects.filter(action="STOP_LOSS", status="SUCCESS").get()
        self.assertIn("Filled STOP SELL 5 shs AAPL @ $94.50", row.details)

    def test_limit_sell_fill_is_tagged_take_profit(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("110.00"),
            filled_price=Decimal("110.00"),
            filled_quantity=5,
            order_value=Decimal("550.00"),
            status="FILLED",
        )

        get_order_router(self.portfolio)._log_fill_executed(trade)

        row = AutomationLog.objects.filter(
            action="TAKE_PROFIT", status="SUCCESS"
        ).get()
        self.assertIn("Filled LIMIT SELL 5 shs AAPL @ $110.00", row.details)

    def test_unfilled_trade_writes_nothing(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
            status="PENDING",
        )

        get_order_router(self.portfolio)._log_fill_executed(trade)

        self.assertEqual(AutomationLog.objects.filter(action="ORDER_EXEC").count(), 0)

