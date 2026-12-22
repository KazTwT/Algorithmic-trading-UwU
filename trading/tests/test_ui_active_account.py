"""The v12 account switcher: one owner, one active account, one target.

Every v12 page resolves the account through ``trading.services.active_account``.
These tests pin the contract:

* a book belongs to the operator who created it (legacy NULL-owner books stay
  visible to everyone);
* the session pointer wins over ``SystemSettings.target_portfolio``;
* switching is a POST that moves the session pointer *and* the engine target
  and lands on the desk;
* a book owned by somebody else is invisible and cannot be read or mutated.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.active_account import (
    SESSION_KEY,
    get_active_account,
    is_owned,
    owned_portfolios,
)


class ActiveAccountTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.other = User.objects.create_user(
            username="someone", password="devpass123"
        )
        self.client.force_login(self.user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def _book(self, name="Book A", owner=None, **kwargs):
        return Portfolio.objects.create(
            name=name,
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=owner,
            **kwargs,
        )

    # ---- ownership ---------------------------------------------------

    def test_owned_portfolios_hides_another_users_book(self):
        mine = self._book(name="Mine", owner=self.user)
        theirs = self._book(name="Theirs", owner=self.other)
        legacy = self._book(name="Legacy", owner=None)

        visible = list(owned_portfolios(self.user))
        self.assertIn(mine, visible)
        self.assertIn(legacy, visible)
        self.assertNotIn(theirs, visible)

    def test_is_owned_accepts_null_owner_and_rejects_other_user(self):
        self.assertTrue(is_owned(self._book(name="Legacy"), self.user))
        self.assertTrue(is_owned(self._book(name="Mine", owner=self.user), self.user))
        self.assertFalse(is_owned(self._book(name="Theirs", owner=self.other), self.user))

    def test_other_users_book_is_404_on_every_account_route(self):
        theirs = self._book(name="Theirs", owner=self.other)
        for name in ("ui:account", "ui:switch_account", "ui:rename_account", "ui:delete_account"):
            response = self.client.post(reverse(name, args=[theirs.id]))
            self.assertEqual(response.status_code, 404, name)
        theirs.refresh_from_db()
        self.assertTrue(theirs.is_active)
        self.assertEqual(theirs.name, "Theirs")

    def test_other_users_book_is_not_on_the_accounts_page(self):
        self._book(name="Mine", owner=self.user)
        self._book(name="Theirs", owner=self.other)
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn("Mine", body)
        self.assertNotIn("Theirs", body)

    # ---- resolution order --------------------------------------------

    def test_session_pointer_wins_over_target_portfolio(self):
        first = self._book(name="First", owner=self.user)
        second = self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        session = self.client.session
        session[SESSION_KEY] = second.id
        session.save()

        response = self.client.get(reverse("ui:accounts"))
        self.assertEqual(response.context["current_account"]["id"], second.id)

    def test_target_portfolio_is_the_default_without_a_pointer(self):
        first = self._book(name="First", owner=self.user)
        self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        response = self.client.get(reverse("ui:accounts"))
        self.assertEqual(response.context["current_account"]["id"], first.id)

    def test_stale_pointer_falls_back_to_target(self):
        first = self._book(name="First", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        session = self.client.session
        session[SESSION_KEY] = 999999
        session.save()

        response = self.client.get(reverse("ui:accounts"))
        self.assertEqual(response.context["current_account"]["id"], first.id)

    # ---- switching ---------------------------------------------------

    def test_switch_is_post_only(self):
        book = self._book(name="Book A", owner=self.user)
        response = self.client.get(reverse("ui:switch_account", args=[book.id]))
        self.assertEqual(response.status_code, 405)

    def test_switch_sets_session_and_target_and_lands_on_desk(self):
        first = self._book(name="First", owner=self.user)
        second = self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        response = self.client.post(reverse("ui:switch_account", args=[second.id]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"], f"{reverse('ui:desk')}?switched={second.id}"
        )
        self.assertEqual(self.client.session[SESSION_KEY], second.id)
        settings_obj.refresh_from_db()
        self.assertEqual(settings_obj.target_portfolio_id, second.id)

    def test_switch_does_not_touch_auto_trading(self):
        book = self._book(name="Book A", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = True
        settings_obj.save(update_fields=["auto_trading_enabled"])

        self.client.post(reverse("ui:switch_account", args=[book.id]))
        settings_obj.refresh_from_db()
        self.assertTrue(settings_obj.auto_trading_enabled)

    # ---- create / rename / delete ------------------------------------

    def test_create_sets_owner_and_makes_the_book_active(self):
        response = self.client.post(
            reverse("ui:create_account"), {"kind": "paper", "name": "Fresh Paper"}
        )
        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get(name="Fresh Paper")
        self.assertEqual(book.owner_id, self.user.id)
        self.assertEqual(self.client.session[SESSION_KEY], book.id)
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.target_portfolio_id, book.id)
        self.assertFalse(settings_obj.auto_trading_enabled)

    def test_rename_changes_only_the_name(self):
        book = self._book(name="Old Name", owner=self.user)
        response = self.client.post(
            reverse("ui:rename_account", args=[book.id]), {"name": "New Name"}
        )
        self.assertEqual(response.status_code, 302)
        book.refresh_from_db()
        self.assertEqual(book.name, "New Name")
        self.assertTrue(book.is_active)

    def test_rename_ignores_an_empty_name(self):
        book = self._book(name="Keep Me", owner=self.user)
        self.client.post(reverse("ui:rename_account", args=[book.id]), {"name": "   "})
        book.refresh_from_db()
        self.assertEqual(book.name, "Keep Me")

    def test_rename_dedupes_a_taken_name(self):
        self._book(name="Taken", owner=self.user)
        book = self._book(name="Mine", owner=self.user)
        self.client.post(reverse("ui:rename_account", args=[book.id]), {"name": "Taken"})
        book.refresh_from_db()
        self.assertTrue(book.name.startswith("Taken ("))
        self.assertNotEqual(book.name, "Taken")

    def test_delete_clears_the_session_pointer(self):
        book = self._book(name="Doomed", owner=self.user)
        session = self.client.session
        session[SESSION_KEY] = book.id
        session.save()

        from unittest.mock import patch

        with patch(
            "trading.services.portfolio_cleanup.revoke_broker", return_value=True
        ):
            self.client.post(reverse("ui:delete_account", args=[book.id]))

        self.assertNotIn(SESSION_KEY, self.client.session)

    # ---- the switcher shows env + cash -------------------------------

    def test_switcher_rows_carry_env_and_cash(self):
        self._book(name="Paper Book", owner=self.user)
        response = self.client.get(reverse("ui:accounts"))
        rows = response.context["accounts"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["env"], "Paper")
        self.assertIn("$100,000.00", rows[0]["cash"])
        self.assertIn("Paper", rows[0]["subtitle"])
        self.assertIn("$100,000.00", rows[0]["subtitle"])

    def test_settings_page_has_no_target_account_row(self):
        body = self.client.get(reverse("ui:settings")).content.decode()
        self.assertNotIn("Target account", body)
        self.assertNotIn("target_portfolio_id", body)

    # ---- the desk follows the active account -------------------------

    def test_desk_uses_the_active_account(self):
        first = self._book(name="First", owner=self.user)
        second = self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        session = self.client.session
        session[SESSION_KEY] = second.id
        session.save()

        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.context["main_portfolio"].id, second.id)

    # ---- UI-A10: switching / creating is never silent -----------------

    def test_create_redirect_carries_the_created_id(self):
        response = self.client.post(
            reverse("ui:create_account"), {"kind": "paper", "name": "Fresh Paper"}
        )
        book = Portfolio.objects.get(name="Fresh Paper")
        self.assertEqual(
            response["Location"], f"{reverse('ui:accounts')}?created={book.id}"
        )

    def test_accounts_flash_says_auto_trading_was_turned_off(self):
        book = self._book(name="Fresh Paper", owner=self.user)
        response = self.client.get(f"{reverse('ui:accounts')}?created={book.id}")
        flash = response.context["flash_ok"]
        self.assertIn("Fresh Paper", flash)
        self.assertIn("Auto-trading was turned off", flash)
        self.assertIn("target portfolio", flash)

    def test_accounts_flash_ignores_an_unknown_or_foreign_id(self):
        self._book(name="Mine", owner=self.user)
        theirs = self._book(name="Theirs", owner=self.other)
        for query in ("?created=999999", f"?created={theirs.id}", "?created=abc"):
            response = self.client.get(f"{reverse('ui:accounts')}{query}")
            self.assertEqual(response.context["flash_ok"], "", query)

    def test_desk_flash_names_the_switched_book(self):
        book = self._book(name="Second", owner=self.user)
        response = self.client.get(f"{reverse('ui:desk')}?switched={book.id}")
        flash = response.context["flash_ok"]
        self.assertIn("Second", flash)
        self.assertIn("auto-trading is off", flash)

    def test_desk_flash_warns_when_auto_trading_is_on(self):
        book = self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = True
        settings_obj.save(update_fields=["auto_trading_enabled"])
        response = self.client.get(f"{reverse('ui:desk')}?switched={book.id}")
        flash = response.context["flash_ok"]
        self.assertIn("Auto-trading is ON", flash)
        self.assertIn("next cycle may trade it", flash)

    def test_desk_flash_ignores_another_users_book(self):
        theirs = self._book(name="Theirs", owner=self.other)
        response = self.client.get(f"{reverse('ui:desk')}?switched={theirs.id}")
        self.assertEqual(response.context["flash_ok"], "")

    def test_accounts_cards_mark_the_target_book(self):
        first = self._book(name="First", owner=self.user)
        self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        response = self.client.get(reverse("ui:accounts"))
        rows = {r["name"]: r for r in response.context["rows"]}
        self.assertTrue(rows["First"]["is_target"])
        self.assertFalse(rows["Second"]["is_target"])
        self.assertIn("Target", response.content.decode())

    def test_switcher_rows_mark_the_target_book(self):
        first = self._book(name="First", owner=self.user)
        self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = first
        settings_obj.save(update_fields=["target_portfolio"])

        response = self.client.get(reverse("ui:accounts"))
        rows = {r["name"]: r for r in response.context["accounts"]}
        self.assertTrue(rows["First"]["is_target"])
        self.assertFalse(rows["Second"]["is_target"])

    def test_switch_forms_confirm_only_when_auto_trading_is_on(self):
        self._book(name="First", owner=self.user)
        self._book(name="Second", owner=self.user)
        settings_obj = SystemSettings.get_settings()

        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertNotIn("data-confirm=\"Auto-trading is ON", body)

        settings_obj.auto_trading_enabled = True
        settings_obj.save(update_fields=["auto_trading_enabled"])
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn("data-confirm=\"Auto-trading is ON", body)
        self.assertIn("the next cycle may trade it", body)

    def test_switcher_modal_copy_mentions_the_engine_target(self):
        self._book(name="First", owner=self.user)
        body = self.client.get(reverse("ui:accounts")).content.decode()
        self.assertIn("makes that book the", body)
        self.assertIn("engine target", body)

    def test_account_page_marks_the_target_book(self):
        book = self._book(name="First", owner=self.user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = book
        settings_obj.save(update_fields=["target_portfolio"])

        response = self.client.get(reverse("ui:account", args=[book.id]))
        self.assertTrue(response.context["is_target"])
        self.assertIn("Target", response.content.decode())
