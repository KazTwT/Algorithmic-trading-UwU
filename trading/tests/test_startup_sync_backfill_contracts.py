"""#226/#228/#229/#230/#231 contract tests."""

import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio
from trading.management.commands.run_autotrader import SingleInstanceLock
from trading.models import PriceData, Stock
from trading.services.market_calendar import get_market_close_minute
from trading.services.momentum_calculator import MomentumCalculator


class SingleInstanceLockNamespaceTests(SimpleTestCase):
    def test_default_lock_is_per_database_namespace(self):
        with patch.dict(
            os.environ, {"QUANTTRADER_LOCK_NAMESPACE": "database-a"}, clear=False
        ):
            first = SingleInstanceLock().lockfile_path
        with patch.dict(
            os.environ, {"QUANTTRADER_LOCK_NAMESPACE": "database-b"}, clear=False
        ):
            second = SingleInstanceLock().lockfile_path
        self.assertNotEqual(first, second)
        self.assertIn("quanttrader-locks", first)


class SyncPortfolioCommandOutcomeTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Sync Outcome",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="sync-user",
            snaptrade_account_id="sync-account",
            snaptrade_user_secret="sync-secret",
            is_active=True,
        )

    def _run(self, executor):
        with patch(
            "trading.management.commands.sync_portfolio.get_trading_executor",
            return_value=executor,
        ):
            return call_command(
                "sync_portfolio",
                "--portfolio",
                self.portfolio.name,
                stdout=StringIO(),
            )

    def test_confirmed_sync_exits_successfully(self):
        class _Ok:
            def sync_portfolio_positions(self, portfolio):
                portfolio._broker_sync_ok = True
                portfolio.sync_status = "OK"
                return []

        self.assertIsNone(self._run(_Ok()))

    def test_partial_sync_exits_non_zero(self):
        class _Partial:
            def sync_portfolio_positions(self, portfolio):
                portfolio._broker_sync_ok = False
                portfolio._broker_sync_error = "balance endpoint 503"
                portfolio.sync_status = "PARTIAL"
                return []

        with self.assertRaises(CommandError) as ctx:
            self._run(_Partial())
        self.assertIn("incomplete", str(ctx.exception))

    def test_network_error_exits_non_zero(self):
        class _Exploding:
            def sync_portfolio_positions(self, portfolio):
                raise RuntimeError("positions endpoint timed out")

        with self.assertRaises(CommandError) as ctx:
            self._run(_Exploding())
        self.assertIn("timed out", str(ctx.exception))


class BackfillPriceDataContractTests(TestCase):
    def setUp(self):
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")

    def _bar(self, day, close):
        return {
            "date": day,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": close,
            "volume": 1000,
            "adjusted_close": close,
        }

    def test_duplicate_dates_are_collapsed_with_rth_provenance(self):
        first = date.today() - timedelta(days=3)
        second = first + timedelta(days=1)
        bars = [
            self._bar(first, 100.0),
            self._bar(first, 101.0),
            self._bar(second, 102.0),
        ]

        class _Client:
            def fetch_stock_data(self, **kwargs):
                return bars

        calculator = MomentumCalculator.__new__(MomentumCalculator)
        calculator.massive_client = _Client()
        with patch(
            "trading.services.price_cache.invalidate_latest_close_cache"
        ) as invalidate:
            written = calculator.backfill_price_data(self.stock, days_back=10)

        invalidate.assert_called_once_with(stock_ids=[self.stock.id])
        rows = list(PriceData.objects.filter(stock=self.stock).order_by("date"))
        self.assertEqual(written, 2)
        self.assertEqual([row.date for row in rows], [first, second])
        self.assertEqual(rows[0].close, Decimal("101.0"))
        for row in rows:
            self.assertEqual(row.session_kind, PriceData.SESSION_RTH)
            self.assertEqual(row.close_minute_et, get_market_close_minute(row.date))
