"""Alpaca-direct fills must reach the local ledger before the next leg.

Regression coverage for the V10.1 rotation bug where the sell leg was accepted
by Alpaca but never settled locally, so the buy leg was refused with
``INSUFFICIENT_CASH`` and the portfolio was left sitting in cash.
"""

import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade, TradeFill
from trading.models import PriceData, Stock, SystemSettings
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.audit_logger import TradeAuditLogger, log_fill_event
from trading.services.order_router import get_order_router


class _FillAlpacaClient:
    """A broker that accepts immediately and fills on the status poll."""

    def __init__(self, fill_prices):
        self.fill_prices = fill_prices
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
        price = self.fill_prices[rec["symbol"]]
        return {
            "id": order_id,
            "status": "filled",
            "filled_qty": str(rec["qty"]),
            "filled_avg_price": str(price),
        }


class AlpacaFillSettlementTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Alpaca Fill Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1910.00"),
            is_active=True,
        )
        self.bil = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.50"),
            is_active=True,
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            quantity=10,
            average_cost=Decimal("90.00"),
            current_price=Decimal("91.00"),
            current_value=Decimal("910.00"),
        )

    def test_update_trade_status_applies_a_fill_to_cash_and_positions(self):
        client = _FillAlpacaClient({"BIL": Decimal("91.50")})
        client.orders["ord-1"] = {"symbol": "BIL", "qty": 10}
        service = AlpacaExecutionService(client=client)
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="SELL",
            order_type="MARKET",
            quantity=10,
            price=Decimal("91.00"),
            status="SUBMITTED",
            external_order_id="ord-1",
        )

        with tempfile.TemporaryDirectory(prefix="alpaca-fill-audit-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            with (
                patch(
                    "trading.services.audit_logger.get_audit_logger",
                    return_value=audit,
                ),
                self.captureOnCommitCallbacks(execute=True),
            ):
                self.assertTrue(service.update_trade_status(trade))
            replay = audit.replay_audit_trail()

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertTrue(trade.is_settled)
        self.assertEqual(trade.filled_price, Decimal("91.50"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("1915.00"))
        self.position.refresh_from_db()
        self.assertEqual(self.position.quantity, 0)

        fills = TradeFill.objects.filter(trade=trade)
        self.assertEqual(fills.count(), 1)
        fill = fills.get()
        self.assertEqual(fill.fill_quantity, Decimal("10.000000"))
        self.assertEqual(fill.fill_price, Decimal("91.5000"))

        self.assertIn(
            "FILL_EXECUTED", replay["trades"][trade.id]["events"]
        )
        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(
            replay["portfolio_cash_deltas"][self.portfolio.id],
            "915.00000",
        )

        # A repeated status poll must not append a second broker fill.
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(service.update_trade_status(trade))
        self.assertEqual(TradeFill.objects.filter(trade=trade).count(), 1)


class AuditReplayFillDedupTests(TestCase):
    """#265: replay must count one fill per broker fill, never twice.

    A lifecycle save emits ``ORDER_FILLED`` and the matching ``TradeFill``
    emits ``FILL_EXECUTED``.  Counting both double-books the trade and applies
    its cash delta twice.  These tests pin the exact reviewer reproduction.
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Replay Dedup Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.50"),
            is_active=True,
        )

    def _buy_trade(self):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("91.50"),
            status="SUBMITTED",
        )

    def test_order_filled_plus_granular_fill_replays_exactly_once(self):
        trade = self._buy_trade()

        with tempfile.TemporaryDirectory(prefix="replay-dedup-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            with (
                patch(
                    "trading.services.audit_logger.get_audit_logger",
                    return_value=audit,
                ),
                self.captureOnCommitCallbacks(execute=True),
            ):
                # The lifecycle transition emits ORDER_FILLED ...
                trade.status = "FILLED"
                trade.filled_quantity = Decimal("10")
                trade.filled_price = Decimal("91.50")
                trade.filled_at = timezone.now()
                trade.save(
                    update_fields=[
                        "status",
                        "filled_quantity",
                        "filled_price",
                        "filled_at",
                    ]
                )
                # ... and the granular row emits FILL_EXECUTED.
                fill = trade.ensure_fill_record()
            replay = audit.replay_audit_trail()

        self.assertIsNotNone(fill)
        events = replay["trades"][trade.id]["events"]
        self.assertIn("ORDER_FILLED", events)
        self.assertIn("FILL_EXECUTED", events)
        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(
            Decimal(replay["portfolio_cash_deltas"][self.portfolio.id]),
            Decimal("-915.00"),
        )

    def test_same_trade_fill_logged_twice_replays_once(self):
        trade = self._buy_trade()
        trade.status = "FILLED"
        trade.filled_quantity = Decimal("10")
        trade.filled_price = Decimal("91.50")
        trade.filled_at = timezone.now()
        trade.save(
            update_fields=[
                "status",
                "filled_quantity",
                "filled_price",
                "filled_at",
            ]
        )
        fill = trade.ensure_fill_record()

        with tempfile.TemporaryDirectory(prefix="replay-duplicate-fill-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            with (
                patch(
                    "trading.services.audit_logger.get_audit_logger",
                    return_value=audit,
                ),
                self.captureOnCommitCallbacks(execute=True),
            ):
                log_fill_event(fill)
                log_fill_event(fill)
            replay = audit.replay_audit_trail()

        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(
            Decimal(replay["portfolio_cash_deltas"][self.portfolio.id]),
            Decimal("-915.00"),
        )

    def test_legacy_order_filled_without_granular_row_still_replays_once(self):
        trade = self._buy_trade()
        trade.filled_quantity = Decimal("10")
        trade.filled_price = Decimal("91.50")
        trade.status = "FILLED"

        with tempfile.TemporaryDirectory(prefix="replay-legacy-fill-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            audit.log_event("ORDER_FILLED", trade=trade)
            replay = audit.replay_audit_trail()

        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(
            Decimal(replay["portfolio_cash_deltas"][self.portfolio.id]),
            Decimal("-915.00"),
        )


class BrokerRotationSequencingTests(TestCase):
    """The full sell-then-buy rotation must not abort on unconfirmed cash."""

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Rotation Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.qqq = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )
        self.bil = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.50"),
            is_active=True,
        )
        # ``latest_close_price`` is a PriceData-backed property, so persist the
        # quotes: rebalance reloads Stock rows through the position relation.
        for stock, close in ((self.qqq, "100.00"), (self.bil, "91.50")):
            PriceData.objects.create(
                stock=stock,
                date=date.today(),
                open_price=Decimal(close),
                high=Decimal(close),
                low=Decimal(close),
                close=Decimal(close),
                volume=1000,
            )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            quantity=100,
            average_cost=Decimal("90.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )

    def test_sell_settlement_funds_the_buy_leg(self):
        client = _FillAlpacaClient({"QQQ": Decimal("100.00"), "BIL": Decimal("91.50")})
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
            result = router.rebalance(
                {self.qqq: 0, self.bil: 109},
                portfolio=self.portfolio,
                strategy_context="v10",
            )

        self.assertEqual(len(result["sells"]), 1, result)
        self.assertEqual(len(result["buys"]), 1, result)
        self.assertEqual(result["sells"][0].status, "FILLED")
        self.assertEqual(result["buys"][0].status, "FILLED")

        self.portfolio.refresh_from_db()
        self.assertEqual(Position.objects.get(portfolio=self.portfolio, stock=self.qqq).quantity, 0)
        self.assertEqual(Position.objects.get(portfolio=self.portfolio, stock=self.bil).quantity, 109)
        self.assertEqual(self.portfolio.current_cash, Decimal("26.50"))


class AlpacaTerminalPartialFillTests(TestCase):
    """#289: a cancelled order must keep its executed slice."""

    class _CanceledPartialClient:
        def __init__(self):
            self.calls = 0

        def get_order(self, order_id):
            self.calls += 1
            return {
                "id": order_id,
                "status": "canceled",
                "filled_qty": "4",
                "filled_avg_price": "100.00",
            }

        def cancel_order(self, order_id):
            return True

    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.strategy = "v10"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Terminal Partial Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust", is_active=True
        )

    def _trade(self):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            status="SUBMITTED",
            external_order_id="alp-cancel-partial",
            is_settled=False,
        )

    class _ExpiredPartialClient:
        def get_order(self, order_id):
            return {
                "id": order_id,
                "status": "expired",
                "filled_qty": "4",
                "filled_avg_price": None,
            }

        def cancel_order(self, order_id):
            return False

    def test_expired_order_keeps_partial_fill_without_a_quoted_average(self):
        trade = self._trade()
        service = AlpacaExecutionService(client=self._ExpiredPartialClient())

        self.assertTrue(service.update_trade_status(trade))

        trade.refresh_from_db()
        self.assertEqual(trade.status, "EXPIRED")
        self.assertEqual(trade.filled_quantity, Decimal("4.000000"))
        # A missing terminal fill price falls back to the order's own price,
        # never to zero (which would erase the executed slice's value).
        self.assertEqual(trade.filled_price, Decimal("110.0000"))
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("560.00"))

    def test_cancelled_order_keeps_partial_fill_and_settles_once(self):
        from trading.services.autotrader import AutoTraderService

        trade = self._trade()
        client = self._CanceledPartialClient()
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = AlpacaExecutionService(client=client)

        service._sync_pending_trades_locked()

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertEqual(trade.filled_quantity, Decimal("4.000000"))
        self.assertEqual(trade.filled_price, Decimal("100.0000"))
        self.assertTrue(trade.is_settled)
        position = Position.objects.get(
            portfolio=self.portfolio, stock=self.stock
        )
        self.assertEqual(position.quantity, 4)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("600.00"))

        # A repeated status poll / sync must not apply the slice twice.
        AlpacaExecutionService(client=client).update_trade_status(trade)
        service._sync_pending_trades_locked()
        trade.refresh_from_db()
        position.refresh_from_db()
        self.portfolio.refresh_from_db()
        self.assertEqual(trade.filled_quantity, Decimal("4.000000"))
        self.assertEqual(position.quantity, 4)
        self.assertEqual(self.portfolio.current_cash, Decimal("600.00"))
