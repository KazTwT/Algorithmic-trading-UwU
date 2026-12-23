"""UI-C2: the universe Eligibility card printed the slot weight as a fraction.

``slot_max_weight`` is stored as a fraction (``0.0400`` = 4%), but the card
rendered ``{{ settings.slot_max_weight }}%``, so the page read
"Slot weight 0.0400%".  The view now passes the value already scaled to a
percentage and the card formats it with two decimals.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class UniverseSlotWeightTests(TestCase):
    def _slot_weight(self) -> str:
        html = self.client.get(reverse("ui:universe")).content.decode("utf-8")
        match = re.search(r"<span>Slot weight</span><b>([^<]*)</b>", html)
        self.assertIsNotNone(match, "Slot weight row missing")
        return match.group(1)

    def test_the_default_fraction_renders_as_a_percentage(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"slot_max_weight": Decimal("0.0400")}
        )
        self.assertEqual(self._slot_weight(), "4.00%")

    def test_a_non_default_weight_is_scaled_too(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"slot_max_weight": Decimal("0.1250")}
        )
        self.assertEqual(self._slot_weight(), "12.50%")

    def test_the_raw_fraction_never_reaches_the_page(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"slot_max_weight": Decimal("0.0400")}
        )
        self.assertNotIn("0.0400%", self._slot_weight())
