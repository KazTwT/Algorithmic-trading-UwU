"""UI-B10: the universe filter chips must count what the filter actually shows.

The chips counted ``is_active`` and ``stale`` independently, so "623 active ·
23 stale" summed past the 627 total, and clicking Active showed 603 cards
because ``data-state`` is exclusive.  The badge, ``data-state`` and the counts
now all read one ``state`` per ticker: inactive > stale > active.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase


def _stock(ticker: str, *, active: bool, bar: date | None) -> Stock:
    stock = Stock.objects.create(
        ticker=ticker, name=ticker, sector="ETF", is_active=active
    )
    if bar is not None:
        PriceData.objects.create(
            stock=stock,
            date=bar,
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.50"),
            volume=1000,
        )
    return stock


def _chip(html: str, value: str) -> int:
    match = re.search(
        r'data-filter-value="%s">[A-Za-z]+ (\d+)<' % value, html
    )
    assert match, f"chip {value} not found"
    return int(match.group(1))


def _states(html: str) -> list[str]:
    return re.findall(r'data-state="([^"]+)"', html)


class UniverseFilterCountTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        old = today - timedelta(days=30)
        _stock("FRESH", active=True, bar=today)  # active
        _stock("OLDACT", active=True, bar=old)  # stale
        _stock("OFFNEW", active=False, bar=today)  # inactive
        _stock("OFFOLD", active=False, bar=old)  # inactive (stale too)
        _stock("NOBAR", active=True, bar=None)  # stale, no price at all
        self.html = self.client.get(reverse("ui:universe")).content.decode("utf-8")

    def test_chips_count_the_same_states_the_filter_uses(self):
        self.assertEqual(_chip(self.html, "all"), 5)
        self.assertEqual(_chip(self.html, "active"), 1)
        self.assertEqual(_chip(self.html, "stale"), 2)
        self.assertEqual(_chip(self.html, "inactive"), 2)

    def test_the_chips_sum_to_the_total(self):
        total = _chip(self.html, "all")
        parts = sum(
            _chip(self.html, v) for v in ("active", "stale", "inactive")
        )
        self.assertEqual(parts, total)

    def test_every_data_state_is_one_of_the_three_chip_values(self):
        states = _states(self.html)
        self.assertEqual(len(states), 5)
        self.assertEqual(set(states), {"active", "stale", "inactive"})

    def test_the_state_counts_match_the_rendered_data_state_attributes(self):
        states = _states(self.html)
        self.assertEqual(states.count("active"), _chip(self.html, "active"))
        self.assertEqual(states.count("stale"), _chip(self.html, "stale"))
        self.assertEqual(states.count("inactive"), _chip(self.html, "inactive"))

    def test_the_subcopy_does_not_sum_past_the_total(self):
        match = re.search(
            r"(\d+) active · (\d+) stale · (\d+) inactive", self.html
        )
        self.assertIsNotNone(match)
        parts = [int(g) for g in match.groups()]
        self.assertEqual(sum(parts), _chip(self.html, "all"))

    def test_an_inactive_stale_ticker_is_labelled_inactive_not_stale(self):
        # The badge and data-state used to disagree for this case.
        row = self.html.split('data-state="inactive"', 1)[1].split("</tr>", 1)[0]
        self.assertIn(">Inactive<", row)
        self.assertNotIn(">Stale<", row)
