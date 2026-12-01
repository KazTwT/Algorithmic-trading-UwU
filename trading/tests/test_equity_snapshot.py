"""#71: equity snapshots are throttled, index-backed, and retained."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio, Trade
from trading.models import Stock


class EquitySnapshotTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Snapshot Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def test_repeated_fills_write_at_most_one_snapshot(self):
        Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )
        Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )

        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(),
            1,
        )

    def test_recent_snapshot_is_reused_without_writing(self):
        from unittest.mock import patch

        first = EquitySnapshot.maybe_record_snapshot(self.portfolio)
        with patch.object(
            EquitySnapshot,
            "record_snapshot",
            side_effect=AssertionError("should not write"),
        ):
            second = EquitySnapshot.maybe_record_snapshot(self.portfolio)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(),
            1,
        )

    def test_drawdown_carries_the_peak_without_a_table_scan(self):
        first = EquitySnapshot.record_snapshot(self.portfolio)
        self.portfolio.current_cash = Decimal("90000.00")
        self.portfolio.total_value = Decimal("90000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])
        second = EquitySnapshot.record_snapshot(self.portfolio)

        self.assertEqual(first.drawdown_pct, Decimal("0.00"))
        self.assertEqual(second.drawdown_pct, Decimal("10.00"))
        self.assertEqual(
            Decimal(str(second.metadata["peak_equity"])),
            Decimal("100000"),
        )

    def test_legacy_snapshot_without_peak_metadata_does_not_reset_drawdown(self):
        EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=2),
            total_equity=Decimal("100000.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
            source="legacy",
            metadata={},
        )
        EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=1),
            total_equity=Decimal("90000.00"),
            cash_balance=Decimal("90000.00"),
            positions_value=Decimal("0.00"),
            source="legacy",
            metadata={},
        )

        self.portfolio.current_cash = Decimal("90000.00")
        self.portfolio.total_value = Decimal("90000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])

        snapshot = EquitySnapshot.record_snapshot(self.portfolio)

        self.assertEqual(snapshot.drawdown_pct, Decimal("10.00"))
        self.assertEqual(
            Decimal(str(snapshot.metadata["peak_equity"])),
            Decimal("100000"),
        )

    def test_peak_persists_across_a_recovery(self):
        EquitySnapshot.record_snapshot(self.portfolio)
        self.portfolio.current_cash = Decimal("90000.00")
        self.portfolio.total_value = Decimal("90000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])
        EquitySnapshot.record_snapshot(self.portfolio)
        self.portfolio.current_cash = Decimal("95000.00")
        self.portfolio.total_value = Decimal("95000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])
        recovered = EquitySnapshot.record_snapshot(self.portfolio)

        # 95k against the 100k peak is still a 5% drawdown.
        self.assertEqual(recovered.drawdown_pct, Decimal("5.00"))
        self.assertEqual(
            Decimal(str(recovered.metadata["peak_equity"])),
            Decimal("100000"),
        )

    def test_all_expired_snapshots_are_pruned_in_one_write(self):
        expired = [
            EquitySnapshot.objects.create(
                portfolio=self.portfolio,
                timestamp=timezone.now() - timedelta(days=days),
                total_equity=Decimal("50000.00"),
                cash_balance=Decimal("50000.00"),
                positions_value=Decimal("0.00"),
                source="legacy",
            )
            for days in (120, 150, 200)
        ]
        recent = EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=10),
            total_equity=Decimal("100000.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
            source="legacy",
        )

        EquitySnapshot.record_snapshot(self.portfolio)

        remaining = set(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).values_list(
                "pk", flat=True
            )
        )
        self.assertTrue(all(snapshot.pk not in remaining for snapshot in expired))
        self.assertIn(recent.pk, remaining)

    def test_snapshots_older_than_the_retention_window_are_pruned(self):
        old = EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=timezone.now() - timedelta(days=200),
            total_equity=Decimal("50000.00"),
            cash_balance=Decimal("50000.00"),
            positions_value=Decimal("0.00"),
            source="legacy",
        )

        EquitySnapshot.record_snapshot(self.portfolio)

        self.assertFalse(
            EquitySnapshot.objects.filter(pk=old.pk).exists()
        )
        self.assertEqual(
            EquitySnapshot.objects.filter(portfolio=self.portfolio).count(),
            1,
        )
