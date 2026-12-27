"""Settings UI selector for the V9 paper candidate (behind the v9_enabled flag).

V9 is a paper candidate: the flag is off by default, the strategy option only
appears while the flag is on, and the V9 book picker only offers isolated
paper books -- never the V8 target and never a broker-connected account.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class V9SettingsTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1,
            defaults={
                "strategy": "v8",
                "v9_enabled": False,
                "v9_portfolio": None,
                "auto_trading_enabled": False,
            },
        )

    def _book(self, name="V9 Paper", **kwargs):
        defaults = {
            "initial_cash": Decimal("100000.00"),
            "current_cash": Decimal("100000.00"),
            "is_active": True,
            "owner": self.operator,
        }
        defaults.update(kwargs)
        return Portfolio.objects.create(name=name, **defaults)

    def _settings_html(self) -> str:
        return self.client.get(reverse("ui:settings")).content.decode("utf-8")

    def _post(self, **data):
        payload = {"format": "json"}
        payload.update(data)
        return self.client.post(reverse("trading:save_settings"), payload)

    def _book_select(self, html: str) -> str:
        match = re.search(
            r'<select[^>]*name="v9_portfolio_id"[^>]*>(.*?)</select>', html, re.S
        )
        self.assertIsNotNone(match, "v9 book select not found")
        return match.group(0)

    # --- the flag gates the selector ------------------------------------

    def test_flag_is_off_by_default_and_hides_the_v9_option(self):
        html = self._settings_html()
        self.assertNotIn('value="v9"', html)
        self.assertIn('name="v9_enabled"', html)
        self.assertIn('name="v9_portfolio_id"', html)
        self.assertIn("disabled", self._book_select(html))

    def test_flag_on_shows_the_v9_option_and_enables_the_book_picker(self):
        s = SystemSettings.get_settings()
        s.v9_enabled = True
        s.save()
        html = self._settings_html()
        self.assertIn('value="v9"', html)
        self.assertNotIn("disabled", self._book_select(html))

    def test_saving_the_flag_and_strategy_v9_in_one_post(self):
        response = self._post(strategy="v9", v9_enabled="on")
        self.assertEqual(response.status_code, 200)
        s = SystemSettings.get_settings()
        self.assertTrue(s.v9_enabled)
        self.assertEqual(s.strategy, "v9")

    def test_strategy_v9_without_the_flag_is_coerced_back_to_v8(self):
        self._post(strategy="v9")
        s = SystemSettings.get_settings()
        self.assertFalse(s.v9_enabled)
        self.assertEqual(s.strategy, "v8")

    def test_turning_the_flag_off_drops_strategy_back_to_v8(self):
        s = SystemSettings.get_settings()
        s.v9_enabled = True
        s.strategy = "v9"
        s.save()
        self._post(v9_enabled="")
        s = SystemSettings.get_settings()
        self.assertFalse(s.v9_enabled)
        self.assertEqual(s.strategy, "v8")

    # --- the isolated V9 paper book -------------------------------------

    def test_v9_book_accepts_an_isolated_paper_book(self):
        book = self._book()
        self._post(v9_portfolio_id=str(book.id))
        self.assertEqual(SystemSettings.get_settings().v9_portfolio_id, book.id)

    def test_v9_book_refuses_the_v8_target_book(self):
        target = self._book(name="V8 Target")
        s = SystemSettings.get_settings()
        s.target_portfolio = target
        s.save()
        self._post(v9_portfolio_id=str(target.id))
        self.assertIsNone(SystemSettings.get_settings().v9_portfolio_id)

    def test_v9_book_refuses_a_broker_connected_book(self):
        book = self._book(
            name="Broker Book",
            snaptrade_user_id="uid-1",
            snaptrade_account_id="acct-1",
            snaptrade_user_secret="secret-1",
        )
        self._post(v9_portfolio_id=str(book.id))
        self.assertIsNone(SystemSettings.get_settings().v9_portfolio_id)

    def test_v9_book_refuses_another_users_book(self):
        other = get_user_model().objects.create_user(
            username="someone-else", password=None
        )
        book = self._book(name="Theirs", owner=other)
        self._post(v9_portfolio_id=str(book.id))
        self.assertIsNone(SystemSettings.get_settings().v9_portfolio_id)

    def test_v9_book_refuses_an_inactive_book(self):
        book = self._book(name="Dormant", is_active=False)
        self._post(v9_portfolio_id=str(book.id))
        self.assertIsNone(SystemSettings.get_settings().v9_portfolio_id)

    def test_empty_v9_book_clears_the_stored_book(self):
        book = self._book()
        s = SystemSettings.get_settings()
        s.v9_portfolio = book
        s.save()
        self._post(v9_portfolio_id="")
        self.assertIsNone(SystemSettings.get_settings().v9_portfolio_id)

    def test_a_junk_v9_book_id_keeps_the_stored_book(self):
        book = self._book()
        s = SystemSettings.get_settings()
        s.v9_portfolio = book
        s.save()
        self._post(v9_portfolio_id="not-a-number")
        self.assertEqual(SystemSettings.get_settings().v9_portfolio_id, book.id)

    def test_moving_the_v8_target_onto_the_v9_book_clears_the_v9_book(self):
        book = self._book()
        s = SystemSettings.get_settings()
        s.v9_portfolio = book
        s.save()
        self._post(target_portfolio_id=str(book.id))
        s = SystemSettings.get_settings()
        self.assertEqual(s.target_portfolio_id, book.id)
        self.assertIsNone(s.v9_portfolio_id)

    def test_the_picker_offers_only_isolated_paper_books(self):
        target = self._book(name="V8 Target")
        s = SystemSettings.get_settings()
        s.target_portfolio = target
        s.save()
        self._book(name="V9 Paper")
        self._book(
            name="Broker Book",
            snaptrade_user_id="uid-1",
            snaptrade_account_id="acct-1",
            snaptrade_user_secret="secret-1",
        )
        options = self._book_select(self._settings_html())
        self.assertIn("V9 Paper", options)
        self.assertNotIn("V8 Target", options)
        self.assertNotIn("Broker Book", options)

    # --- the effective limits follow the selected engine ----------------

    def test_effective_limits_follow_the_v9_ceiling(self):
        s = SystemSettings.get_settings()
        s.v9_enabled = True
        s.strategy = "v9"
        s.save()
        html = self._settings_html()
        self.assertIn("Effective limits for V9", html)
        self.assertIn("3.85", html)
        self.assertIn("96.3% of equity", html)

    def test_effective_limits_stay_on_the_v8_ceiling_by_default(self):
        html = self._settings_html()
        self.assertIn("Effective limits for V8", html)
        self.assertIn("3.50", html)

    # --- the confirm dialog names the V9 fields -------------------------

    def test_the_confirm_dialog_lists_the_v9_fields(self):
        js = (
            Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("v9_enabled: 'V9 paper candidate'", js)
        self.assertIn("v9_portfolio_id: 'V9 paper book'", js)
        self.assertIn("v9: !v9Btn || v9Btn.getAttribute('aria-checked') === 'true'", js)
