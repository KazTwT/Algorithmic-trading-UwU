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

    def test_desk_offers_broker_and_paper_paths(self):
        body = self.client.get(reverse("ui:desk")).content.decode()
        self.assertIn('id="new-acct-modal"', body)
        self.assertIn('id="broker-form"', body)
        self.assertIn(reverse("trading:snaptrade_auth"), body)
        self.assertIn(reverse("ui:create_account"), body)

    def test_new_account_button_opens_the_chooser_not_a_post(self):
        body = self.client.get(reverse("ui:desk")).content.decode()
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

    def test_deleted_book_leaves_the_switcher(self):
        book = self._book(name="Doomed Book")
        self.assertIn("Doomed Book", self.client.get(reverse("ui:desk")).content.decode())
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))
        body = self.client.get(reverse("ui:desk")).content.decode()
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

    def test_failed_revoke_is_reported_on_the_desk(self):
        book = self._book(snaptrade_user_id="uid-3")
        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=False
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))
        body = self.client.get(
            reverse("ui:desk") + "?err=revoke"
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

    # ---- the removed accounts page -----------------------------------

    def test_accounts_page_redirects_to_the_desk(self):
        response = self.client.get(reverse("ui:accounts"))
        self.assertRedirects(response, reverse("ui:desk"))


class AccountInputHardeningTests(TestCase):
    """Overlong names, sub-cent cash, deleted-book switches, cross-owner retargets."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(self.user)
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

    def test_create_account_trims_an_overlong_name(self):
        self.client.post(
            reverse("ui:create_account"),
            {"kind": "paper", "name": "N" * 150},
        )

        book = Portfolio.objects.get(owner=self.user)
        self.assertEqual(len(book.name), 100)

    def test_rename_account_trims_an_overlong_name(self):
        book = self._book(owner=self.user)

        self.client.post(
            reverse("ui:rename_account", args=[book.id]),
            {"name": "R" * 120},
        )

        book.refresh_from_db()
        self.assertEqual(len(book.name), 100)

    def test_create_account_sub_cent_cash_falls_back_to_the_default(self):
        self.client.post(
            reverse("ui:create_account"),
            {"kind": "paper", "name": "Tiny Cash", "initial_cash": "0.001"},
        )

        book = Portfolio.objects.get(name="Tiny Cash")
        self.assertEqual(book.initial_cash, Decimal("100000.00"))

    def test_switch_account_rejects_a_deleted_book(self):
        book = self._book(owner=self.user)
        book.is_active = False
        book.save(update_fields=["is_active"])

        response = self.client.post(reverse("ui:switch_account", args=[book.id]))

        self.assertEqual(response.status_code, 404)
        self.assertNotEqual(
            SystemSettings.get_settings().target_portfolio_id, book.id
        )

    def test_delete_does_not_retarget_to_another_users_book(self):
        mine = self._book(name="Mine", owner=self.user)
        other = get_user_model().objects.create_user(username="other", password="x")
        theirs = self._book(name="Theirs", owner=other)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = mine
        settings_obj.save(update_fields=["target_portfolio"])

        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            self.client.post(reverse("ui:delete_account", args=[mine.id]))

        settings_obj.refresh_from_db()
        self.assertNotEqual(settings_obj.target_portfolio_id, theirs.id)
