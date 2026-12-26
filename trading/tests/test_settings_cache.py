"""#67: the SystemSettings cache must not outlive a row version change."""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from trading.models import SystemSettings


class SettingsCacheTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_out_of_band_row_change_invalidates_the_cached_instance(self):
        settings = SystemSettings.get_settings()
        settings.max_capital_per_stock = Decimal("12345.00")
        settings.save()

        cached = SystemSettings.get_settings()
        self.assertEqual(cached.max_capital_per_stock, Decimal("12345.00"))

        # Simulate a TestCase rollback or another process writing the row
        # without going through save()'s cache invalidation hook.
        SystemSettings.objects.filter(pk=cached.pk).update(
            max_capital_per_stock=Decimal("54321.00"),
            updated_at=timezone.now() + timedelta(seconds=1),
        )

        fresh = SystemSettings.get_settings()
        self.assertEqual(fresh.max_capital_per_stock, Decimal("54321.00"))
