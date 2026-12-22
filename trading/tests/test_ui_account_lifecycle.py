"""The v12 accounts page must offer a broker path and a working delete.

Two defects this pins down:

* "New account" used to create a paper book unconditionally, so there was no way
  to reach the SnapTrade flow from the new UI.
* There was no delete route at all, and the page listed inactive books, so even
  a soft-deleted book stayed on screen.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings


class AccountLifecycleTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def _book(self, name="Book A", **kwargs):
        return Portfolio.objects.create(
            name=name,
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            **kwargs,
        )

    # ---- the chooser -------------------------------------------------

    def test_accounts_page_offers_broker_and_paper_paths(self):
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn('id="new-acct-modal"', body)
        self.assertIn('id="broker-form"', body)
        self.assertIn(reverse("trading:snaptrade_auth"), body)
        self.assertIn(reverse("ui:create_account"), body)

    def test_new_account_button_opens_the_chooser_not_a_post(self):
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn('data-open="new-acct-modal"', body)

    # ---- delete ------------------------------------------------------

    def test_delete_requires_post(self):
        book = self._book()
        response = self.client.get(reverse("ui:delete_account", args=[book.id]))
        self.assertEqual(response.status_code, 405)
        book.refresh_from_db()
        self.assertTrue(book.is_active)

    def test_delete_requires_login(self):
        book = self._book()
        self.client.logout()
        response = self.client.post(reverse("ui:delete_account", args=[book.id]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
        book.refresh_from_db()
        self.assertTrue(book.is_active)

    def test_delete_soft_deletes_and_clears_broker_credentials(self):
        book = self._book(
            snaptrade_user_id="uid-1",
            snaptrade_account_id="acct-1",
            snaptrade_user_secret="secret-1",
        )
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            response = self.client.post(reverse("ui:delete_account", args=[book.id]))
        self.assertEqual(response.status_code, 302)
        book.refresh_from_db()
        self.assertFalse(book.is_active)
        self.assertEqual(book.snaptrade_user_id, "")
        self.assertEqual(book.snaptrade_account_id, "")
        self.assertEqual(book.snaptrade_user_secret, "")

    def test_deleted_book_leaves_the_page_and_the_switcher(self):
        book = self._book(name="Doomed Book")
        self.assertIn("Doomed Book", self.client.get(reverse("ui:accounts")).content.decode())
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertNotIn("Doomed Book", body)

    def test_failed_revoke_aborts_the_delete(self):
        book = self._book(name="Linked Book", snaptrade_user_id="uid-2")
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=False
        ):
            response = self.client.post(reverse("ui:delete_account", args=[book.id]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("err=revoke", response["Location"])
        book.refresh_from_db()
        self.assertTrue(book.is_active)
        self.assertEqual(book.snaptrade_user_id, "uid-2")

    def test_failed_revoke_is_reported_on_the_page(self):
        book = self._book(snaptrade_user_id="uid-3")
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=False
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))
        body = self.client.get(
            reverse("ui:accounts") + "?err=revoke"
        ).content.decode()
        self.assertIn("could not be revoked", body)

    def test_delete_retargets_the_engine(self):
        book = self._book(name="Target Book")
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = book
        settings_obj.save(update_fields=["target_portfolio"])
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))
        settings_obj.refresh_from_db()
        self.assertNotEqual(settings_obj.target_portfolio_id, book.id)

    def test_delete_unknown_book_is_404(self):
        response = self.client.post(reverse("ui:delete_account", args=[999999]))
        self.assertEqual(response.status_code, 404)

    # ---- filter counts ----------------------------------------------

    def test_filter_counts_match_the_cards(self):
        """The Invested/Cash chips must count the cards the filter actually shows.

        The template used ``holding_count`` (never supplied) so the chip rendered
        with no number, and the view counted ``is_active`` (always true for a
        listed book) instead of books that hold a position.  The chip used to say
        "Running", which read as "automation is on" — it only means the book
        holds a position.
        """
        from trading.models import Stock
        from portfolio.models import Position

        invested = self._book(name="Invested Book")
        self._book(name="Cash Book")
        stock = Stock.objects.create(
            ticker="AAPL", name="Apple", latest_close_price=Decimal("200.00")
        )
        Position.objects.create(
            portfolio=invested,
            stock=stock,
            quantity=1,
            average_cost=Decimal("200.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("200.00"),
        )
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn("All 2", body)
        self.assertIn("Invested 1", body)
        self.assertIn("Cash 1", body)
        self.assertNotIn("Running 1", body)

    # ---- create still works -----------------------------------------

    def test_create_paper_book_still_works(self):
        response = self.client.post(
            reverse("ui:create_account"), {"kind": "paper", "name": "Fresh Paper"}
        )
        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get(name="Fresh Paper")
        self.assertTrue(book.is_active)
        self.assertEqual(book.initial_cash, Decimal("100000.00"))
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.target_portfolio_id, book.id)
        self.assertFalse(settings_obj.auto_trading_enabled)

    # ---- unconfirmed broker connection (#321) -------------------------

    def test_unconfirmed_connection_shows_a_warning_not_a_success(self):
        book = self._book(name="Unvalued Book", sync_status="PARTIAL")
        body = self.client.get(
            reverse("ui:account", args=[book.id]) + "?connected=1&unconfirmed=1"
        ).content.decode()
        self.assertIn("broker balance could not be read", body)
        self.assertNotIn("This book is now the target portfolio", body)

    def test_confirmed_connection_still_shows_the_success_flash(self):
        book = self._book(name="Valued Book")
        body = self.client.get(
            reverse("ui:account", args=[book.id]) + "?connected=1"
        ).content.decode()
        self.assertIn("This book is now the target portfolio", body)
        self.assertNotIn("broker balance could not be read", body)


class AccountsCardFilterTests(TestCase):
    """The accounts page filters ``<section class="pf-card">`` cards, not rows.

    ``.pf-card{display:flex}`` overrode the ``hidden`` attribute so every card
    stayed visible, and the shared table filter appended a ``<tr>`` into the
    card grid.  The CSS now hides a hidden card and the script branches on
    whether the cards are rows.
    """

    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def _asset(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return b"".join(response.streaming_content).decode("utf-8")

    def test_hidden_card_is_display_none(self):
        css = self._asset("/static/ui/v12.css")
        self.assertIn(".pf-card[hidden]{display:none}", css)

    def test_filter_branches_on_row_cards(self):
        js = self._asset("/static/ui/v12.js")
        self.assertIn("var isRows = cards[0].tagName === 'TR';", js)
        self.assertIn("No accounts match that filter.", js)
        self.assertIn("No rows match that filter.", js)
