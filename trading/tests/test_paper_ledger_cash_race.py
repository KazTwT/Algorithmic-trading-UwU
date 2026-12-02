"""#179: a stale pre-lock cash read must not drive the paper ledger negative."""

import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.audit_logger import TradeAuditLogger


class PaperLedgerCashRaceTests(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.save(update_fields=["execution_mode"])
        self.portfolio = Portfolio.objects.create(
            name="Cash Race",
            initial_cash=Decimal("100.00"),
            current_cash=Decimal("100.00"),
            total_value=Decimal("100.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ", latest_close_price=Decimal("100.00")
        )
        # A caller that loaded the book before the first fill committed.
        self.stale = Portfolio.objects.get(pk=self.portfolio.pk)

    def test_stale_cash_cannot_create_a_negative_paper_ledger(self):
        Trade.record_filled_trade(
            portfolio=self.stale,
            stock=self.stock,
            trade_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
            enforce_cash=True,
        )

        with self.assertRaises(ValueError):
            Trade.record_filled_trade(
                portfolio=self.stale,
                stock=self.stock,
                trade_type="BUY",
                quantity=1,
                price=Decimal("100.00"),
                enforce_cash=True,
            )

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("0.00"))
        self.assertEqual(
            Position.objects.get(
                portfolio=self.portfolio, stock=self.stock
            ).quantity,
            1,
        )
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio, status="FILLED"
            ).count(),
            1,
        )

    def test_pending_buy_cannot_fill_without_settled_cash(self):
        """#255: triggering a resting BUY must use the same locked cash guard."""
        from trading.services.order_router import get_order_router

        pending = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
        )
        # Another fill drains the cash while the limit order is still resting.
        Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
            enforce_cash=True,
        )

        filled = get_order_router(self.portfolio).evaluate_pending_orders(
            self.portfolio, ticks={"QQQ": Decimal("99.00")}
        )

        self.assertEqual(filled, [])
        pending.refresh_from_db()
        self.assertNotEqual(pending.status, "FILLED")
        self.assertIn("Insufficient settled cash", pending.error_message)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("0.00"))
        self.assertEqual(
            Position.objects.get(
                portfolio=self.portfolio, stock=self.stock
            ).quantity,
            1,
        )
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio, status="FILLED"
            ).count(),
            1,
        )

    def test_rejected_pending_buy_leaves_no_phantom_order_filled_audit(self):
        """#276: a cash rejection must never audit an intermediate FILLED."""
        from trading.services.order_router import get_order_router

        pending = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
        )
        # Another fill drains the cash while the limit order is still resting.
        Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
            enforce_cash=True,
        )

        with tempfile.TemporaryDirectory(prefix="paper-reject-audit-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            with (
                patch(
                    "trading.services.audit_logger.get_audit_logger",
                    return_value=audit,
                ),
                self.captureOnCommitCallbacks(execute=True),
            ):
                filled = get_order_router(self.portfolio).evaluate_pending_orders(
                    self.portfolio, ticks={"QQQ": Decimal("99.00")}
                )
            replay = audit.replay_audit_trail()

        pending.refresh_from_db()
        self.assertEqual(filled, [])
        self.assertEqual(pending.status, "REJECTED")
        self.assertIn("Insufficient settled cash", pending.error_message)
        events = replay["trades"].get(pending.id, {}).get("events", [])
        self.assertIn("ORDER_REJECTED", events)
        self.assertNotIn("ORDER_FILLED", events)
        self.assertNotIn("FILL_EXECUTED", events)
