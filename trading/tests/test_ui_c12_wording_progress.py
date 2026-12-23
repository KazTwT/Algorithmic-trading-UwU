"""UI-C12: universe/signal wording and slow-action progress.

The universe toggle confirm said "Deactivate A?" while the button said
"Disable", and the slow endpoints (price refresh, momentum recalc, a strategy
cycle) only ever showed "Working…" with no hint that they can take minutes.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import Stock
from trading.tests.support import AuthenticatedTestCase as TestCase


def _stock(ticker: str, *, active: bool = True) -> Stock:
    return Stock.objects.create(
        ticker=ticker, name=f"{ticker} Inc", sector="Technology", is_active=active
    )


def _book(name: str = "Book A") -> Portfolio:
    return Portfolio.objects.create(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


def _button(html: str, needle: str) -> str:
    """The <button ...> tag whose attributes contain ``needle``."""
    for tag in re.findall(r"<button\b[^>]*>", html, re.S):
        if needle in tag:
            return tag
    raise AssertionError(f"no button carrying {needle!r}")


class UniverseWordingTests(TestCase):
    def setUp(self):
        self.active = _stock("AAA", active=True)
        self.inactive = _stock("BBB", active=False)
        self.html = self.client.get(reverse("ui:universe")).content.decode("utf-8")

    def _toggle(self, ticker: str) -> str:
        return _button(
            self.html, reverse("trading:toggle_stock_status", args=[ticker])
        )

    def test_disable_confirm_uses_the_button_verb(self):
        tag = self._toggle("AAA")
        self.assertIn('data-confirm="Disable AAA?', tag)
        self.assertNotIn("Deactivate", tag)

    def test_enable_confirm_uses_the_button_verb(self):
        tag = self._toggle("BBB")
        self.assertIn('data-confirm="Enable BBB?', tag)
        self.assertNotIn("Activate", tag)

    def test_toggle_confirm_says_what_happens(self):
        self.assertIn("stays in the universe", self._toggle("AAA"))
        self.assertIn("eligible for signals again", self._toggle("BBB"))

    def test_refresh_all_confirms_with_the_enabled_count(self):
        tag = _button(self.html, reverse("trading:refresh_all_stocks"))
        # Both stocks are is_active (AAA active, BBB inactive) -> 1 enabled.
        self.assertIn("all active tickers (1)?", tag)
        self.assertIn("data-slow=", tag)

    def test_row_refresh_has_a_slow_label(self):
        tag = _button(self.html, reverse("trading:refresh_stock", args=["AAA"]))
        self.assertIn('data-slow="Still fetching AAA price history', tag)

    def test_add_tickers_has_a_slow_label(self):
        self.assertIn('data-slow="Still downloading price history', self.html)

    def test_toggle_endpoint_message_matches_the_badge(self):
        url = reverse("trading:toggle_stock_status", args=["AAA"])
        first = self.client.post(url).json()
        self.assertEqual(first["message"], "AAA is now inactive.")
        second = self.client.post(url).json()
        self.assertEqual(second["message"], "AAA is now active.")


class SignalsWordingTests(TestCase):
    def setUp(self):
        self.book = _book()
        _stock("AAA", active=True)
        _stock("BBB", active=True)
        _stock("CCC", active=False)
        self.html = self.client.get(reverse("ui:signals")).content.decode("utf-8")

    def test_recalculate_confirms_with_the_active_count(self):
        tag = _button(self.html, reverse("trading:recalculate_momentum"))
        self.assertIn("Recalculate momentum for 2 active tickers?", tag)
        self.assertIn("data-slow=", tag)

    def test_recalculate_confirm_pluralizes_one_ticker(self):
        Stock.objects.filter(ticker="BBB").update(is_active=False)
        html = self.client.get(reverse("ui:signals")).content.decode("utf-8")
        tag = _button(html, reverse("trading:recalculate_momentum"))
        self.assertIn("Recalculate momentum for 1 active ticker?", tag)

    def test_generate_signals_has_a_slow_label(self):
        tag = _button(self.html, reverse("trading:generate_signals"))
        self.assertIn('data-slow="Still running the strategy cycle', tag)


class SlowProgressJsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.js = (
            Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")

    def test_slow_label_swaps_after_six_seconds(self):
        self.assertIn("var SLOW_AFTER = 6000;", self.js)
        self.assertIn("btn.getAttribute('data-slow')", self.js)

    def test_gives_up_after_three_minutes(self):
        self.assertIn("var GIVE_UP_AFTER = 180000;", self.js)
        self.assertIn("No response after 3 minutes", self.js)

    def test_label_is_restored_on_error(self):
        self.assertIn("btn.disabled = false;", self.js)
        self.assertIn("btn.innerHTML = label;", self.js)

    def test_confirm_guard_still_runs_first(self):
        self.assertIn("var ask = btn.getAttribute('data-confirm');", self.js)
        self.assertIn("if (ask && !window.confirm(ask)) return;", self.js)

    def test_button_is_marked_busy_while_working(self):
        self.assertIn("btn.setAttribute('aria-busy', 'true')", self.js)
        self.assertIn("btn.removeAttribute('aria-busy')", self.js)
