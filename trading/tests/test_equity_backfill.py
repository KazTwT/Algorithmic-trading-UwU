"""Tests for the broker-history equity backfill (``trading.services.equity_backfill``).

Every source is injected, so nothing here touches SnapTrade or Alpaca.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio
from trading.services import equity_backfill
from trading.services.equity_backfill import (
    BACKFILL_SOURCE,
    backfill_equity_if_empty,
    backfill_equity_snapshots,
    fetch_alpaca_portfolio_history,
    fetch_snaptrade_balance_history,
)

ET = ZoneInfo("America/New_York")


def _days(n, start=date(2026, 12, 1)):
    return [start + timedelta(days=i) for i in range(n)]


class EquityBackfillTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Backfill Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def _source(self, points):
        return [("fake", lambda portfolio: points)]

    def test_writes_one_snapshot_per_day_oldest_first(self):
        days = _days(3)
        points = [(d, Decimal("100000") + i * 100) for i, d in enumerate(days)]

        result = backfill_equity_snapshots(self.portfolio, sources=self._source(points))

        self.assertTrue(result["ok"])
        self.assertEqual(result["written"], 3)
        rows = list(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).order_by("timestamp")
        )
        self.assertEqual([r.total_equity for r in rows], [p[1] for p in points])
        self.assertEqual([r.timestamp.astimezone(ET).date() for r in rows], days)
        self.assertTrue(all(r.source == BACKFILL_SOURCE for r in rows))

    def test_drawdown_and_peak_are_carried_across_the_curve(self):
        days = _days(3)
        points = [
            (days[0], Decimal("100000")),
            (days[1], Decimal("110000")),
            (days[2], Decimal("99000")),
        ]

        backfill_equity_snapshots(self.portfolio, sources=self._source(points))

        rows = list(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).order_by("timestamp")
        )
        self.assertEqual(rows[0].drawdown_pct, Decimal("0.00"))
        self.assertEqual(rows[1].drawdown_pct, Decimal("0.00"))
        self.assertEqual(rows[2].drawdown_pct, Decimal("10.00"))
        self.assertEqual(Decimal(rows[2].metadata["peak_equity"]), Decimal("110000"))

    def test_pre_funding_zeros_and_duplicate_days_are_dropped(self):
        days = _days(4)
        points = [
            (days[0], Decimal("0")),
            (days[1], Decimal("100000")),
            (days[2], Decimal("101000")),
            (days[2], Decimal("102000")),
            (days[3], Decimal("103000")),
        ]

        result = backfill_equity_snapshots(self.portfolio, sources=self._source(points))

        self.assertEqual(result["written"], 3)
        rows = list(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).order_by("timestamp")
        )
        self.assertEqual(
            [r.total_equity for r in rows],
            [Decimal("100000.00"), Decimal("102000.00"), Decimal("103000.00")],
        )

    def test_points_older_than_the_window_are_dropped(self):
        old = timezone.now().date() - timedelta(days=400)
        recent = timezone.now().date() - timedelta(days=1)
        points = [(old, Decimal("90000")), (recent, Decimal("100000"))]

        result = backfill_equity_snapshots(
            self.portfolio, days=365, sources=self._source(points)
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["written"], 0)
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 0
        )

    def test_a_single_point_is_not_a_curve(self):
        result = backfill_equity_snapshots(
            self.portfolio,
            sources=self._source([(timezone.now().date(), Decimal("100000"))]),
        )

        self.assertFalse(result["ok"])
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 0
        )

    def test_a_failing_source_falls_through_to_the_next(self):
        days = _days(2)
        points = [(d, Decimal("100000")) for d in days]

        def boom(portfolio):
            raise RuntimeError("balance history is disabled")

        result = backfill_equity_snapshots(
            self.portfolio,
            sources=[("snaptrade", boom), ("alpaca", lambda p: points)],
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["source"], "alpaca")
        self.assertEqual(result["attempts"][0]["source"], "snaptrade")
        self.assertIn("disabled", result["attempts"][0]["error"])

    def test_rerun_replaces_the_backfilled_rows_instead_of_duplicating(self):
        days = _days(3)
        points = [(d, Decimal("100000")) for d in days]
        backfill_equity_snapshots(self.portfolio, sources=self._source(points))

        backfill_equity_snapshots(self.portfolio, sources=self._source(points))

        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 3
        )

    def test_rerun_leaves_live_snapshots_alone(self):
        live = EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now(),
            total_equity=Decimal("106478.07"),
            cash_balance=Decimal("348.44"),
            positions_value=Decimal("106129.63"),
            source="trade_fill",
        )
        days = _days(3)
        backfill_equity_snapshots(
            self.portfolio, sources=self._source([(d, Decimal("100000")) for d in days])
        )

        self.assertTrue(EquitySnapshot.objects.filter(pk=live.pk).exists())
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 4
        )

    def test_dry_run_writes_nothing(self):
        days = _days(3)
        result = backfill_equity_snapshots(
            self.portfolio,
            dry_run=True,
            sources=self._source([(d, Decimal("100000")) for d in days]),
        )

        self.assertEqual(result["written"], 3)
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 0
        )

    def test_backfill_if_empty_skips_a_populated_portfolio(self):
        days = _days(3)
        backfill_equity_snapshots(
            self.portfolio, sources=self._source([(d, Decimal("100000")) for d in days])
        )

        with patch.object(
            equity_backfill,
            "backfill_equity_snapshots",
            side_effect=AssertionError("should not run"),
        ):
            result = backfill_equity_if_empty(self.portfolio)

        self.assertEqual(result["reason"], "already_populated")
        self.assertEqual(result["written"], 0)

    def test_backfill_if_empty_runs_when_the_hero_is_empty(self):
        days = _days(3)
        with patch.object(
            equity_backfill,
            "default_sources",
            return_value=self._source([(d, Decimal("100000")) for d in days]),
        ):
            result = backfill_equity_if_empty(self.portfolio)

        self.assertTrue(result["ok"])
        self.assertEqual(result["written"], 3)

    def test_backfill_if_empty_without_a_portfolio_is_a_no_op(self):
        with patch.object(equity_backfill, "target_portfolio", return_value=None):
            result = backfill_equity_if_empty()

        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "no_portfolio")


class EquityBackfillRetentionTests(TestCase):
    """The 90-day prune must not delete the backfilled year."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Retention Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_record_snapshot_keeps_backfilled_rows_past_the_window(self):
        old_backfill = EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=200),
            total_equity=Decimal("90000.00"),
            cash_balance=Decimal("0.00"),
            positions_value=Decimal("0.00"),
            source=BACKFILL_SOURCE,
            metadata={"peak_equity": "90000.00"},
        )
        old_live = EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=200),
            total_equity=Decimal("90000.00"),
            cash_balance=Decimal("90000.00"),
            positions_value=Decimal("0.00"),
            source="legacy",
        )

        EquitySnapshot.record_snapshot(self.portfolio)

        self.assertTrue(EquitySnapshot.objects.filter(pk=old_backfill.pk).exists())
        self.assertFalse(EquitySnapshot.objects.filter(pk=old_live.pk).exists())


class EquityBackfillSourceTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Source Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            snaptrade_user_id="user-1",
            snaptrade_account_id="acct-1",
            snaptrade_user_secret="secret-1",
        )

    def test_snaptrade_balance_history_reads_date_and_total_value(self):
        response = MagicMock()
        response.body = {
            "currency": "USD",
            "data": [
                {"date": "2026-12-18", "total_value": "106443.30"},
                {"date": "2026-12-19", "total_value": "106478.07"},
            ],
        }
        executor = MagicMock()
        executor.snaptrade.account_information.get_account_balance_history.return_value = (
            response
        )

        with patch(
            "trading.services.snaptrade_client.get_trading_executor",
            return_value=executor,
        ):
            points = fetch_snaptrade_balance_history(self.portfolio)

        self.assertEqual(
            points,
            [
                (date(2026, 12, 18), Decimal("106443.30")),
                (date(2026, 12, 19), Decimal("106478.07")),
            ],
        )
        kwargs = executor.snaptrade.account_information.get_account_balance_history.call_args.kwargs
        self.assertEqual(kwargs["account_id"], "acct-1")
        self.assertEqual(kwargs["user_secret"], "secret-1")

    def test_snaptrade_balance_history_needs_a_connected_account(self):
        bare = Portfolio.objects.create(
            name="Bare Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

        self.assertEqual(fetch_snaptrade_balance_history(bare), [])

    def test_alpaca_portfolio_history_reads_epoch_timestamps(self):
        client = MagicMock()
        client.api_key = "key"
        client.secret_key = "secret"
        client.request.return_value = {
            "timestamp": [1766106000, 1766192400],
            "equity": [100000.0, 100486.77],
        }

        points = fetch_alpaca_portfolio_history(self.portfolio, client=client)

        self.assertEqual(
            points,
            [
                (date(2025, 12, 19), Decimal("100000.0")),
                (date(2025, 12, 20), Decimal("100486.77")),
            ],
        )
        client.request.assert_called_once_with(
            "GET",
            "account/portfolio/history",
            params={"period": "1y", "timeframe": "1d"},
        )

    def test_alpaca_portfolio_history_without_keys_is_a_no_op(self):
        client = MagicMock()
        client.api_key = ""
        client.secret_key = ""

        self.assertEqual(fetch_alpaca_portfolio_history(self.portfolio, client=client), [])
        client.request.assert_not_called()


class BackfillEquityHistoryCommandTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Command Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_command_writes_the_curve(self):
        days = _days(3)
        points = [(d, Decimal("100000")) for d in days]
        out = StringIO()

        with patch.object(
            equity_backfill,
            "default_sources",
            return_value=[("fake", lambda p: points)],
        ):
            call_command(
                "backfill_equity_history", "--portfolio", str(self.portfolio.pk), stdout=out
            )

        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 3
        )
        self.assertIn("3 points", out.getvalue())

    def test_command_reports_when_no_source_answers(self):
        out = StringIO()
        with patch.object(equity_backfill, "default_sources", return_value=[]):
            call_command(
                "backfill_equity_history", "--portfolio", str(self.portfolio.pk), stdout=out
            )

        self.assertIn("no source returned a curve", out.getvalue())
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(), 0
        )
