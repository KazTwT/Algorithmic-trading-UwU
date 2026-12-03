"""#165: polling an unchanged SnapTrade order must not duplicate audit rows."""

import json
import tempfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from portfolio.models import Portfolio, Trade, TradeFill
from trading.models import Stock
from trading.services.audit_logger import TradeAuditLogger
from trading.services.snaptrade_client import TradingExecutor


class SnapTradePollAuditDedupTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Poll Dedup",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="poll-user",
            snaptrade_account_id="poll-account",
            snaptrade_user_secret="poll-secret",
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        self.trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="ord-unchanged",
            is_settled=False,
        )
        self.executor = TradingExecutor.__new__(TradingExecutor)
        self.executor.snaptrade = SimpleNamespace(
            account_information=SimpleNamespace(
                get_user_account_order_detail_v2=lambda **kwargs: SimpleNamespace(
                    body={"status": "SUBMITTED", "filled_quantity": 0}
                )
            )
        )

    def _audit_rows_for_trade(self):
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        if not path.exists():
            return 0
        count = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("trade_id") == self.trade.id:
                count += 1
        return count

    def test_unchanged_poll_does_not_append_duplicate_audit_rows(self):
        before = self._audit_rows_for_trade()

        self.assertTrue(self.executor.update_trade_status(self.trade))
        after_first = self._audit_rows_for_trade()
        self.assertTrue(self.executor.update_trade_status(self.trade))
        after_second = self._audit_rows_for_trade()

        self.assertEqual(after_first, before)
        self.assertEqual(after_second, after_first)

    def test_filled_broker_poll_records_exactly_one_fill(self):
        self.executor.snaptrade.account_information.get_user_account_order_detail_v2 = (
            lambda **kwargs: SimpleNamespace(
                body={
                    "status": "FILLED",
                    "filled_quantity": 1,
                    "execution_price": 100.00,
                }
            )
        )

        with tempfile.TemporaryDirectory(prefix="snaptrade-fill-audit-") as tmp:
            audit = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            with (
                patch(
                    "trading.services.audit_logger.get_audit_logger",
                    return_value=audit,
                ),
                self.captureOnCommitCallbacks(execute=True),
            ):
                self.assertTrue(self.executor.update_trade_status(self.trade))
            replay = audit.replay_audit_trail()

        self.trade.refresh_from_db()
        self.assertEqual(self.trade.status, "FILLED")
        self.assertEqual(TradeFill.objects.filter(trade=self.trade).count(), 1)
        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(
            replay["portfolio_cash_deltas"][self.portfolio.id],
            "-100.00",
        )

        self.assertTrue(self.executor.update_trade_status(self.trade))
        self.assertEqual(TradeFill.objects.filter(trade=self.trade).count(), 1)
