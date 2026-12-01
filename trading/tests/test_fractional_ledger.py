"""#73: position ledger arithmetic must preserve fractional shares."""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock


class FractionalLedgerTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Fractional Ledger",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def _position(self, quantity):
        return Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=Decimal(str(quantity)),
            average_cost=Decimal("100.0000"),
            current_price=Decimal("100.0000"),
            current_value=Decimal(str(quantity)) * Decimal("100.00"),
        )

    def test_sell_keeps_the_fractional_remainder(self):
        position = self._position("1.4")

        removed = position.remove_shares(Decimal("1"), Decimal("110"))

        self.assertEqual(removed, Decimal("1"))
        self.assertEqual(position.quantity, Decimal("0.4"))

    def test_buy_keeps_the_fractional_remainder(self):
        position = self._position("0.4")

        position.add_shares(Decimal("1"), Decimal("120"))

        self.assertEqual(position.quantity, Decimal("1.4"))
        expected_cost = (
            Decimal("0.4") * Decimal("100.0000") + Decimal("1") * Decimal("120")
        ) / Decimal("1.4")
        self.assertEqual(
            position.average_cost,
            expected_cost.quantize(Decimal("0.0001")),
        )

    def test_full_fractional_sale_zeroes_the_position(self):
        position = self._position("0.4")

        position.remove_shares(Decimal("0.4"), Decimal("110"))

        self.assertEqual(position.quantity, Decimal("0"))
        self.assertEqual(position.average_cost, Decimal("0"))

    def test_fractional_tranche_is_reduced_without_truncation(self):
        position = self._position("1.4")
        position.tranches = [
            {"index": 1, "quantity": 1.4, "entry_price": "100.0000"}
        ]
        position.save(update_fields=["tranches"])

        position.remove_shares(Decimal("1"), Decimal("110"))

        self.assertEqual(position.quantity, Decimal("0.4"))
        self.assertEqual(
            Decimal(str(position.tranches[0]["quantity"])), Decimal("0.4")
        )

    def test_short_cover_preserves_a_fractional_remainder(self):
        position = self._position("0")
        position.open_short(Decimal("0.4"), Decimal("100"))
        self.assertEqual(position.quantity, Decimal("-0.4"))

        position.cover_short(Decimal("0.1"), Decimal("90"))

        self.assertEqual(position.quantity, Decimal("-0.3"))
