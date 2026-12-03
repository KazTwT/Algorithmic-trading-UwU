"""#253: dashboard trade ordering/range queries must use a created_at index."""

from decimal import Decimal

from django.db import connection

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.tests.support import TestCase


class TradeCreatedAtIndexTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Created At Index Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        for index in range(40):
            Trade.objects.create(
                portfolio=self.portfolio,
                stock=self.stock,
                trade_type="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("100.00"),
                status="FILLED",
            )

    def _plan(self, sql):
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN QUERY PLAN " + sql)
            return [row[-1] for row in cursor.fetchall()]

    def test_created_at_field_is_indexed(self):
        field = Trade._meta.get_field("created_at")
        leading_indexes = [
            tuple(index.fields)
            for index in Trade._meta.indexes
            if index.fields and index.fields[0] == "created_at"
        ]
        self.assertTrue(field.db_index or leading_indexes)

    def test_recent_trades_ordering_uses_the_index_without_a_temp_sort(self):
        if connection.vendor != "sqlite":
            self.skipTest("EXPLAIN QUERY PLAN assertions are SQLite-specific")

        plan = self._plan(
            "SELECT id FROM trades WHERE quantity > 0 "
            "ORDER BY created_at DESC LIMIT 8"
        )
        self.assertFalse(
            any("TEMP B-TREE FOR ORDER BY" in step for step in plan),
            plan,
        )
        self.assertTrue(
            any(
                "USING INDEX" in step or "USING COVERING INDEX" in step
                for step in plan
            ),
            plan,
        )

    def test_activity_grid_range_uses_an_index(self):
        if connection.vendor != "sqlite":
            self.skipTest("EXPLAIN QUERY PLAN assertions are SQLite-specific")

        plan = self._plan(
            "SELECT COUNT(*) FROM trades "
            "WHERE created_at >= '2026-01-01T00:00:00'"
        )
        self.assertTrue(
            any(
                "USING INDEX" in step or "USING COVERING INDEX" in step
                for step in plan
            ),
            plan,
        )
