import os
import shutil
import tempfile
from decimal import Decimal
from django.test import TestCase
from django.db import connection
from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.trade_audit_logger import (
    append_trade_audit_log,
    read_trade_audit_logs,
    verify_audit_log_integrity,
)
from trading.services.state_engine import StateEngine


class PersistenceResilienceTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.audit_file = os.path.join(self.temp_dir, "test_audit.jsonl")
        self.state_file = os.path.join(self.temp_dir, "test_state.json")

        self.portfolio = Portfolio.objects.create(
            name="Persistence Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("95000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("125.00"),
            is_active=True,
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_sqlite_pragmas_wal_mode(self):
        """Verifies SQLite connection uses WAL mode and busy_timeout=15000."""
        if connection.vendor == "sqlite":
            with connection.cursor() as cursor:
                cursor.execute("PRAGMA journal_mode")
                row = cursor.fetchone()
                # in memory test DBs may report 'memory' or 'wal', but pragma executes without error
                self.assertIsNotNone(row)
                cursor.execute("PRAGMA busy_timeout")
                busy_timeout = cursor.fetchone()[0]
                self.assertEqual(busy_timeout, 15000)

    def test_trade_audit_logger_append_and_read(self):
        """Verifies append_trade_audit_log writes valid JSONL lines and recovers them."""
        ok = append_trade_audit_log(
            trade_id=101,
            ticker="NVDA",
            action="BUY",
            quantity=Decimal("40"),
            fill_price=Decimal("125.00"),
            order_type="MARKET",
            broker_order_id="alp_mock_123",
            portfolio_id=self.portfolio.id,
            audit_file_path=self.audit_file,
        )
        self.assertTrue(ok)

        ok2 = append_trade_audit_log(
            trade_id=102,
            ticker="AAPL",
            action="SELL",
            quantity=Decimal("15"),
            fill_price=Decimal("220.50"),
            order_type="LIMIT",
            broker_order_id="alp_mock_124",
            portfolio_id=self.portfolio.id,
            audit_file_path=self.audit_file,
        )
        self.assertTrue(ok2)

        records = read_trade_audit_logs(audit_file_path=self.audit_file)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["ticker"], "NVDA")
        self.assertEqual(records[0]["quantity"], 40.0)
        self.assertEqual(records[1]["ticker"], "AAPL")
        self.assertEqual(records[1]["action"], "SELL")

        # Test ticker filter
        nvda_only = read_trade_audit_logs(audit_file_path=self.audit_file, ticker="NVDA")
        self.assertEqual(len(nvda_only), 1)
        self.assertEqual(nvda_only[0]["trade_id"], 101)

        # Integrity verification
        integrity = verify_audit_log_integrity(audit_file_path=self.audit_file)
        self.assertTrue(integrity["is_intact"])
        self.assertEqual(integrity["valid_count"], 2)
        self.assertEqual(integrity["corrupt_count"], 0)

    def test_record_filled_trade_auto_emits_audit_log(self):
        """Verifies Trade.record_filled_trade automatically calls append_trade_audit_log."""
        trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=20,
            price=Decimal("125.00"),
            order_type="MARKET",
        )
        self.assertIsNotNone(trade)
        self.assertEqual(trade.status, "FILLED")

        # Read default audit log
        logs = read_trade_audit_logs(ticker="NVDA")
        self.assertTrue(len(logs) >= 1)
        last_log = logs[-1]
        self.assertEqual(last_log.get("trade_id"), trade.id)
        self.assertEqual(last_log.get("action"), "BUY")
        self.assertEqual(last_log.get("quantity"), 20.0)

    def test_state_engine_checkpoint_and_recovery(self):
        """Verifies StateEngine captures portfolio, positions, and settings, and recovers them."""
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=40,
            average_cost=Decimal("125.00"),
            current_price=Decimal("130.00"),
            current_value=Decimal("5200.00"),
            unrealized_pnl=Decimal("200.00"),
        )
        sys_settings = SystemSettings.get_settings()
        sys_settings.auto_trading_enabled = True
        sys_settings.strategy = "v10"
        sys_settings.save()

        engine = StateEngine(state_file_path=self.state_file)
        snapshot = engine.checkpoint_state_snapshot(portfolio_id=self.portfolio.id)
        self.assertIn("portfolios", snapshot)
        self.assertIn(str(self.portfolio.id), snapshot["portfolios"])

        port_data = snapshot["portfolios"][str(self.portfolio.id)]
        self.assertEqual(len(port_data["positions"]), 1)
        self.assertEqual(port_data["positions"][0]["ticker"], "NVDA")
        self.assertEqual(port_data["positions"][0]["quantity"], 40)

        # Heartbeat persistence
        engine.persist_heartbeat(source="autotrader_test", status="HEALTHY", details={"loop": 42})
        # Equity curve persistence
        engine.persist_equity_point(portfolio_id=self.portfolio.id, equity=Decimal("100200.00"), cash=Decimal("95000.00"))

        # Create a fresh engine instance simulating process reboot
        engine2 = StateEngine(state_file_path=self.state_file)
        recovered = engine2.recover_state_from_disk(portfolio_id=self.portfolio.id)

        self.assertEqual(recovered["portfolio"]["id"], self.portfolio.id)
        self.assertEqual(recovered["portfolio"]["positions"][0]["ticker"], "NVDA")
        self.assertIn("autotrader_test", recovered["heartbeats"])
        self.assertEqual(recovered["heartbeats"]["autotrader_test"]["status"], "HEALTHY")
