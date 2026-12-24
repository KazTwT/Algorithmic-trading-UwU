"""UI-B32: /universe/ filters and pages server-side.

The page used to render every ticker at once (551 rows, 882 KB of HTML) and
filter them in the browser, so the chips counted rows the page never showed.
The chips are links and the search box is a GET form now: a chip's count is
the number of rows that filter returns, and the table renders one page of
``UNIVERSE_PAGE_SIZE`` rows.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import UNIVERSE_PAGE_SIZE


def _stock(
    ticker: str,
    *,
    active: bool = True,
    bar: date | None = None,
    name: str | None = None,
    sector: str = "ETF",
) -> Stock:
    stock = Stock.objects.create(
        ticker=ticker, name=name or ticker, sector=sector, is_active=active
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


def _states(html: str) -> list[str]:
    return re.findall(r'data-state="([^"]+)"', html)


def _chip(html: str, value: str) -> int:
    match = re.search(r'data-filter-value="%s">[A-Za-z]+ (\d+)<' % value, html)
    assert match, f"chip {value} not found"
    return int(match.group(1))


class UniverseStateFilterTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        old = today - timedelta(days=30)
        _stock("FRESH", bar=today)
        _stock("OLDACT", bar=old)
        _stock("OFFNEW", active=False, bar=today)
        _stock("OFFOLD", active=False, bar=old)
        _stock("NOBAR", bar=None)
        self.url = reverse("ui:universe")

    def _get(self, query: str = "") -> str:
        response = self.client.get(self.url + query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_state_filter_returns_only_that_state(self):
        html = self._get("?state=active")
        self.assertEqual(_states(html), ["active"])
        self.assertIn(">FRESH<", html)
        self.assertNotIn(">OLDACT<", html)

    def test_state_filter_stale_and_inactive(self):
        self.assertEqual(_states(self._get("?state=stale")), ["stale", "stale"])
        self.assertEqual(
            _states(self._get("?state=inactive")), ["inactive", "inactive"]
        )

    def test_chip_counts_stay_global_while_a_filter_is_active(self):
        html = self._get("?state=stale")
        self.assertEqual(_chip(html, "all"), 5)
        self.assertEqual(_chip(html, "active"), 1)
        self.assertEqual(_chip(html, "stale"), 2)
        self.assertEqual(_chip(html, "inactive"), 2)

    def test_the_selected_chip_is_marked_current(self):
        html = self._get("?state=stale")
        self.assertRegex(
            html, r'aria-current="true" data-filter-value="stale">Stale 2<'
        )
        self.assertNotIn('aria-current="true" data-filter-value="all"', html)

    def test_an_unknown_state_falls_back_to_all(self):
        html = self._get("?state=bogus")
        self.assertEqual(len(_states(html)), 5)

    def test_search_matches_ticker_name_and_sector(self):
        _stock(
            "AAPL",
            name="Apple Inc",
            sector="Technology",
            bar=timezone.now().date(),
        )
        self.assertEqual(_states(self._get("?q=apple")), ["active"])
        self.assertEqual(_states(self._get("?q=technology")), ["active"])
        self.assertEqual(_states(self._get("?q=AAPL")), ["active"])

    def test_search_and_state_combine(self):
        html = self._get("?state=stale&q=old")
        self.assertEqual(_states(html), ["stale"])

    def test_a_search_with_no_match_says_so(self):
        html = self._get("?q=zzzz")
        self.assertEqual(_states(html), [])
        self.assertIn("No tickers match this filter.", html)

    def test_the_search_form_keeps_the_state_filter(self):
        html = self._get("?state=stale")
        self.assertIn('<input type="hidden" name="state" value="stale">', html)

    def test_chip_links_carry_the_search_term(self):
        html = self._get("?q=old")
        self.assertIn('href="?state=stale&amp;q=old"', html)


class UniversePagingTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        for i in range(UNIVERSE_PAGE_SIZE + 20):
            _stock(f"T{i:03d}", bar=today)
        self.url = reverse("ui:universe")

    def _get(self, query: str = "") -> str:
        response = self.client.get(self.url + query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_the_first_page_renders_one_page_of_rows(self):
        html = self._get()
        self.assertEqual(len(_states(html)), UNIVERSE_PAGE_SIZE)
        self.assertIn(">T000<", html)
        self.assertNotIn(">T119<", html)

    def test_the_second_page_renders_the_rest(self):
        html = self._get("?page=2")
        self.assertEqual(len(_states(html)), 20)
        self.assertIn(">T119<", html)
        self.assertNotIn(">T000<", html)

    def test_the_pager_reports_the_window_and_the_total(self):
        html = self._get()
        self.assertIn("Showing 1–100 of 120", html)
        self.assertIn("Page 1 of 2", html)
        self.assertIn("page=2", html)

    def test_the_pager_carries_the_state_filter(self):
        html = self._get("?state=active")
        self.assertIn("?state=active&amp;page=2", html)

    def test_the_chip_counts_cover_the_whole_universe_not_the_page(self):
        html = self._get()
        self.assertEqual(_chip(html, "all"), 120)
        self.assertEqual(_chip(html, "active"), 120)

    def test_the_discover_panel_still_lists_every_tracked_ticker(self):
        html = self._get()
        match = re.search(
            r'<script id="tracked-tickers" type="application/json">(.*?)</script>',
            html,
            re.S,
        )
        self.assertIsNotNone(match)
        self.assertIn("T119", match.group(1))

    def test_an_out_of_range_page_clamps_to_the_last_page(self):
        html = self._get("?page=999")
        self.assertEqual(len(_states(html)), 20)
        self.assertIn("Page 2 of 2", html)
