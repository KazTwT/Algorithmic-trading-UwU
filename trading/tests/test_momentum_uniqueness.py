"""#117: MomentumScore must be unique per stock and calculation date."""

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from trading.models import MomentumScore, Stock


class MomentumScoreUniquenessTests(TestCase):
    def setUp(self):
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.day = date(2026, 11, 30)

    def _make(self, day=None):
        return MomentumScore.objects.create(
            stock=self.stock,
            calculation_date=day or self.day,
            momentum_score=Decimal("1.000000"),
            period_start=date(2026, 1, 1),
            period_end=day or self.day,
        )

    def test_duplicate_stock_and_date_is_rejected(self):
        self._make()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._make()

        self.assertEqual(MomentumScore.objects.count(), 1)

    def test_same_stock_on_a_different_date_is_allowed(self):
        self._make()
        self._make(date(2026, 12, 1))

        self.assertEqual(MomentumScore.objects.count(), 2)
