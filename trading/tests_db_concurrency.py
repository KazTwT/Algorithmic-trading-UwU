import concurrent.futures
from decimal import Decimal
from unittest.mock import MagicMock, patch
from django.test import TransactionTestCase
from django.utils import timezone
from django.db import connection, connections

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.db_concurrency import (
    apply_sqlite_wal_pragmas,
    atomic_transaction,
    retry_on_db_lock,
)
from trading.services.snaptrade_client import TradingExecutor


class DatabaseConcurrencyTestCase(TransactionTestCase):
    """
    Test suite for Database & Ledger Concurrency, WAL Pragmas,
    Transaction Atomicity, and Broker Reconciliation.
    Uses TransactionTestCase to allow real transaction commits and multi-threaded testing.
    """

    def setUp(self):
        # Configure settings
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.short_selling_enabled = False
        self.settings.save()

        # Create active test portfolio
        self.portfolio = Portfolio.objects.create(
            name=f"Concurrency_Test_Port_{timezone.now().timestamp()}",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            snaptrade_user_id="test_user_id",
            snaptrade_account_id="test_account_id",
            snaptrade_user_secret="test_user_secret",
            is_active=True,
        )

        # Create test stocks
        self.stock_aapl = Stock.objects.create(ticker="AAPL_TEST", name="Apple Test Inc.")
        self.stock_msft = Stock.objects.create(ticker="MSFT_TEST", name="Microsoft Test Inc.")
        self.stock_nvda = Stock.objects.create(ticker="NVDA_TEST", name="Nvidia Test Inc.")

    def tearDown(self):
        try:
            self.portfolio.delete()
        except Exception:
            pass
        Stock.objects.filter(ticker__in=["AAPL_TEST", "MSFT_TEST", "NVDA_TEST"]).delete()
        connections.close_all()

    def test_sqlite_wal_mode_pragmas(self):
        """Verify that SQLite connection applies WAL mode, synchronous=NORMAL, and busy_timeout=15000."""
        apply_sqlite_wal_pragmas(connection)
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode;")
            journal_mode = cursor.fetchone()[0].lower()
            # On file-backed SQLite, journal_mode is 'wal'; in-memory test DB may report 'memory'
            self.assertIn(journal_mode, ["wal", "memory"])

            cursor.execute("PRAGMA synchronous;")
            synchronous = cursor.fetchone()[0]
            # synchronous=NORMAL is 1
            self.assertEqual(synchronous, 1)

            cursor.execute("PRAGMA busy_timeout;")
            busy_timeout = cursor.fetchone()[0]
            # Must be at least 15000 ms
            self.assertGreaterEqual(busy_timeout, 15000)

    def test_apply_sqlite_wal_pragmas_on_raw_sqlite_connection(self):
        """Verify that apply_sqlite_wal_pragmas works cleanly on a raw sqlite3.Connection."""
        import sqlite3
        raw_conn = sqlite3.connect(":memory:")
        try:
            apply_sqlite_wal_pragmas(raw_conn)
            cur = raw_conn.cursor()
            cur.execute("PRAGMA synchronous;")
            self.assertEqual(cur.fetchone()[0], 1)
            cur.execute("PRAGMA busy_timeout;")
            self.assertGreaterEqual(cur.fetchone()[0], 15000)
            cur.close()
        finally:
            raw_conn.close()

    def test_execute_atomic_with_retry_recovers_from_transient_lock(self):
        """Verify execute_atomic_with_retry succeeds after simulated transient lock exceptions."""
        from trading.services.db_concurrency import execute_atomic_with_retry
        from django.db.utils import OperationalError as DjangoOperationalError

        attempts = {"count": 0}

        def flaky_operation():
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise DjangoOperationalError("database is locked")
            return "SUCCESS"

        result = execute_atomic_with_retry(
            flaky_operation,
            max_retries=5,
            initial_delay=0.01,
            backoff_factor=1.5,
        )
        self.assertEqual(result, "SUCCESS")
        self.assertEqual(attempts["count"], 3)

    def test_atomic_trade_recording_buy_and_sell(self):
        """Verify that Trade.record_filled_trade updates position and cash atomically."""
        # 1. Execute BUY of 10 shares @ $150 ($1,500 total)
        buy_trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
        )
        self.assertEqual(buy_trade.status, "FILLED")
        self.assertEqual(buy_trade.filled_quantity, 10)

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("98500.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("100000.00"))

        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_aapl)
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.average_cost, Decimal("150.00"))
        self.assertEqual(pos.current_value, Decimal("1500.00"))

        # 2. Execute SELL of 5 shares @ $160 ($800 proceeds)
        sell_trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            trade_type="SELL",
            quantity=5,
            price=Decimal("160.00"),
        )
        self.assertEqual(sell_trade.status, "FILLED")

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("99300.00"))
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 5)
        self.assertEqual(pos.average_cost, Decimal("150.00"))
        self.assertEqual(pos.current_value, Decimal("800.00"))

    def test_unauthorized_sell_rejected_without_cash_crediting(self):
        """Verify that attempting to sell shares not owned is rejected and does not mutate cash."""
        initial_cash = self.portfolio.current_cash

        # Attempt to sell 10 shares of MSFT when 0 are held
        sell_trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_msft,
            trade_type="SELL",
            quantity=10,
            price=Decimal("400.00"),
        )

        self.assertEqual(sell_trade.status, "REJECTED")
        self.assertIn("Unauthorized short sell blocked", sell_trade.error_message)

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, initial_cash)

        # Ensure no ghost position was created
        pos = Position.objects.filter(portfolio=self.portfolio, stock=self.stock_msft).first()
        self.assertTrue(pos is None or pos.quantity == 0)

    def test_transaction_atomicity_on_failure_rollback(self):
        """Verify that a failure during ledger modification cleanly rolls back all changes."""
        initial_cash = self.portfolio.current_cash

        try:
            with atomic_transaction():
                trade = Trade.objects.create(
                    portfolio=self.portfolio,
                    stock=self.stock_nvda,
                    trade_type="BUY",
                    quantity=10,
                    price=Decimal("120.00"),
                    status="FILLED",
                )
                trade.update_position()
                # Simulate mid-transaction unexpected failure
                raise RuntimeError("Simulated transient pipeline failure")
        except RuntimeError:
            pass

        self.portfolio.refresh_from_db()
        # Verify cash was NOT deducted
        self.assertEqual(self.portfolio.current_cash, initial_cash)
        # Verify Trade record was rolled back
        self.assertFalse(Trade.objects.filter(stock=self.stock_nvda).exists())
        # Verify Position was not persisted
        pos = Position.objects.filter(portfolio=self.portfolio, stock=self.stock_nvda).first()
        self.assertTrue(pos is None or pos.quantity == 0)

    def test_concurrent_rapid_order_insertions_no_lock_timeout(self):
        """
        Spawns multiple concurrent worker threads executing rapid orders simultaneously.
        Verifies that atomic transactions with retry succeed without 'database is locked'.
        """
        def buy_worker(thread_idx):
            connections.close_all()
            try:
                for i in range(3):
                    Trade.record_filled_trade(
                        portfolio=self.portfolio,
                        stock=self.stock_aapl,
                        trade_type="BUY",
                        quantity=1,
                        price=Decimal("100.00"),
                    )
            finally:
                connections.close_all()

        def sell_worker(thread_idx):
            connections.close_all()
            @retry_on_db_lock(max_retries=5, backoff_factor=0.05)
            def _get_pos():
                return Position.objects.filter(portfolio=self.portfolio, stock=self.stock_aapl, quantity__gt=0).first()

            try:
                for i in range(3):
                    # Only sell if positive shares held
                    pos = _get_pos()
                    if pos and pos.quantity > 0:
                        Trade.record_filled_trade(
                            portfolio=self.portfolio,
                            stock=self.stock_aapl,
                            trade_type="SELL",
                            quantity=1,
                            price=Decimal("105.00"),
                        )
            finally:
                connections.close_all()

        # Run 6 worker threads concurrently
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            futures = []
            for idx in range(3):
                futures.append(executor.submit(buy_worker, idx))
            for idx in range(3):
                futures.append(executor.submit(sell_worker, idx))

            for future in concurrent.futures.as_completed(futures):
                # Must not raise OperationalError: database is locked
                future.result()

        connections.close_all()
        self.portfolio.refresh_from_db()
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_aapl)
        self.assertGreaterEqual(pos.quantity, 0)
        self.assertGreater(self.portfolio.current_cash, Decimal("0.00"))

    def test_broker_reconciliation_with_short_and_long_positions(self):
        """
        Verifies that sync_portfolio_positions reconciles broker state cleanly:
        - Accurately tracks long and short positions
        - Closes out unlisted positions
        - Accurately synchronizes cash balance
        """
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()

        mock_positions_response = MagicMock()
        mock_positions_response.body = [
            # Long position: 50 shares of AAPL
            {
                "symbol": {"symbol": {"raw_symbol": "AAPL_TEST"}},
                "units": 50.0,
                "cost_basis": 150.0,
                "price": 155.0,
            },
            # Short position: -20 shares of NVDA
            {
                "symbol": {"symbol": {"raw_symbol": "NVDA_TEST"}},
                "units": -20.0,
                "cost_basis": 120.0,
                "price": 115.0,
            },
        ]

        mock_balance_response = MagicMock()
        # Confirmed cash and equity: reconciliation may close stale rows.
        mock_balance_response.body = [{"cash": 85000.50, "total": 95050.50}]

        # Seed an old stale position that should be closed out
        stale_pos, _ = Position.objects.get_or_create(
            portfolio=self.portfolio,
            stock=self.stock_msft,
            defaults={"quantity": 10, "current_price": Decimal("400.00"), "current_value": Decimal("4000.00")},
        )
        stale_pos.quantity = 10
        stale_pos.save()

        with patch.object(
            executor.snaptrade.account_information,
            "get_all_account_positions",
            return_value=mock_positions_response,
        ), patch.object(
            executor.snaptrade.account_information,
            "get_user_account_balance",
            return_value=mock_balance_response,
        ):
            synced = executor.sync_portfolio_positions(self.portfolio, user_secret="dummy_secret")

            self.portfolio.refresh_from_db()
            self.assertEqual(self.portfolio.current_cash, Decimal("85000.50"))

            # AAPL should be 50 shares
            pos_aapl = Position.objects.get(portfolio=self.portfolio, stock=self.stock_aapl)
            self.assertEqual(pos_aapl.quantity, 50)
            self.assertEqual(pos_aapl.current_price, Decimal("155.0000"))

            # NVDA short position should be -20 shares
            pos_nvda = Position.objects.get(portfolio=self.portfolio, stock=self.stock_nvda)
            self.assertEqual(pos_nvda.quantity, -20)
            self.assertEqual(pos_nvda.current_price, Decimal("115.0000"))
            # Gain on short when price drops: (120 - 115) * 20 = +$100
            self.assertEqual(pos_nvda.unrealized_pnl, Decimal("100.0000"))

            # Stale MSFT position should be closed to 0
            stale_pos.refresh_from_db()
            self.assertEqual(stale_pos.quantity, 0)
            self.assertEqual(stale_pos.current_value, Decimal("0.00"))

    def test_update_trade_status_idempotency_prevents_duplicate_position_updates(self):
        """Verifies that polling status on an already FILLED trade does not duplicate position updates."""
        trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )
        self.portfolio.refresh_from_db()
        cash_after_buy = self.portfolio.current_cash
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_aapl)
        self.assertEqual(pos.quantity, 10)

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        mock_order_response = MagicMock()
        mock_order_response.body = {
            "status": "FILLED",
            "filled_units": 10,
            "executed_price": 100.0,
        }

        with patch.object(
            executor.snaptrade.account_information,
            "get_user_account_order_detail_v2",
            return_value=mock_order_response,
        ):
            # Calling update_trade_status on already FILLED trade
            updated = executor.update_trade_status(trade, user_secret="dummy")
            self.assertTrue(updated)

            self.portfolio.refresh_from_db()
            pos.refresh_from_db()
            # Cash and shares must NOT be deducted a second time
            self.assertEqual(self.portfolio.current_cash, cash_after_buy)
            self.assertEqual(pos.quantity, 10)
