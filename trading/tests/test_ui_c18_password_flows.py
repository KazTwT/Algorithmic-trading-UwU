"""UI-C18: self-service account security and the auxiliary surfaces.

The login page had no way back in once the password was lost, the URLconf
exposed only ``/accounts/login/`` and ``/accounts/logout/``, and ``/admin/``
served Django's stock sign-in page in a different shell.  This pins the reset
and change flows, the account-menu entry point, the branded admin sign-in and
the ``noindex`` header on the operator-only surfaces.
"""

from __future__ import annotations

import re

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from trading.auth_views import (
    RESET_MAX_PER_ADDRESS,
    InstrumentAdminAuthenticationForm,
    InstrumentPasswordResetForm,
    InstrumentSetPasswordForm,
)
from trading.tests import support  # noqa: F401  (installs cache isolation)

PASSWORD = "operator-pass-123"


def _user(username="kaz", **extra):
    return get_user_model().objects.create_user(
        username=username, password=PASSWORD, **extra
    )


class LoginPageLinksTests(TestCase):
    def test_login_page_offers_a_forgot_password_link(self):
        body = self.client.get(reverse("login")).content.decode()
        self.assertIn(f'href="{reverse("password_reset")}"', body)
        self.assertIn("Forgot password?", body)

    def test_login_page_keeps_the_v12_shell(self):
        body = self.client.get(reverse("login")).content.decode()
        self.assertIn("ui/v12.css", body)
        self.assertIn('data-theme="dark"', body)
        self.assertEqual(body.count('class="input"'), 2)


class PasswordResetFlowTests(TestCase):
    def setUp(self):
        self.user = _user(email="operator@example.com")

    def test_reset_form_renders_in_the_auth_shell(self):
        response = self.client.get(reverse("password_reset"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("ui/v12.css", body)
        self.assertIn("Reset password", body)
        self.assertIn('class="input"', body)
        self.assertIn(f'href="{reverse("login")}"', body)

    def test_reset_form_uses_the_v12_email_widget(self):
        response = self.client.get(reverse("password_reset"))
        self.assertIsInstance(response.context["form"], InstrumentPasswordResetForm)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_reset_email_carries_a_working_link(self):
        response = self.client.post(
            reverse("password_reset"), {"email": "operator@example.com"}
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn("Reset your Instrument password", message.subject)
        self.assertEqual(message.to, ["operator@example.com"])

        match = re.search(r"/accounts/reset/[^/\s]+/[^/\s]+/", message.body)
        self.assertIsNotNone(match, message.body)
        link = match.group(0)

        # Django redirects the token URL to a ``set-password`` URL first so the
        # token does not leak through the Referer header.
        form = self.client.get(link, follow=True)
        self.assertEqual(form.status_code, 200)
        self.assertIsInstance(form.context["form"], InstrumentSetPasswordForm)

        posted = self.client.post(
            form.request["PATH_INFO"],
            {
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertRedirects(posted, reverse("password_reset_complete"))
        self.assertTrue(
            self.client.login(username="kaz", password="brand-new-pass-456")
        )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_unknown_address_sends_nothing_but_still_redirects(self):
        response = self.client.post(
            reverse("password_reset"), {"email": "nobody@example.com"}
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_reset_requests_are_capped_per_address(self):
        for _ in range(RESET_MAX_PER_ADDRESS):
            response = self.client.post(
                reverse("password_reset"), {"email": "operator@example.com"}
            )
            self.assertEqual(response.status_code, 302)

        blocked = self.client.post(
            reverse("password_reset"), {"email": "operator@example.com"}
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Too many reset requests", blocked.content.decode())
        self.assertEqual(len(mail.outbox), RESET_MAX_PER_ADDRESS)

    def test_done_and_complete_pages_render_in_the_shell(self):
        for name in ("password_reset_done", "password_reset_complete"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            body = response.content.decode()
            self.assertIn("ui/v12.css", body, name)
            self.assertIn(f'href="{reverse("login")}"', body, name)


class PasswordChangeFlowTests(TestCase):
    def setUp(self):
        self.user = _user()

    def test_change_form_requires_a_signed_in_operator(self):
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_change_form_renders_in_the_shell(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("ui/v12.css", body)
        self.assertIn("Change password", body)
        self.assertEqual(body.count('class="input"'), 3)

    def test_change_password_then_sign_in_with_the_new_one(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": PASSWORD,
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertRedirects(response, reverse("password_change_done"))
        self.client.logout()
        self.assertTrue(self.client.login(username="kaz", password="brand-new-pass-456"))

    def test_wrong_current_password_is_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": "not-the-password",
                "new_password1": "brand-new-pass-456",
                "new_password2": "brand-new-pass-456",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_done_page_renders_in_the_shell(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("password_change_done"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("ui/v12.css", response.content.decode())


class AccountMenuEntryPointTests(TestCase):
    def setUp(self):
        self.client.force_login(_user())

    def test_account_menu_links_to_password_change(self):
        body = self.client.get(reverse("ui:desk")).content.decode()
        pop = body.split('id="acct-pop"', 1)[1].split('<div class="shell">', 1)[0]
        self.assertIn(f'href="{reverse("password_change")}"', pop)
        self.assertIn("Change password", pop)


class AdminSurfaceTests(TestCase):
    def test_admin_site_is_branded(self):
        self.assertEqual(admin.site.site_header, "Instrument admin")
        self.assertEqual(admin.site.site_title, "Instrument admin")
        self.assertEqual(admin.site.index_title, "Data administration")
        self.assertIs(admin.site.login_form, InstrumentAdminAuthenticationForm)

    def test_admin_login_uses_the_instrument_shell(self):
        response = self.client.get("/admin/login/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("ui/v12.css", body)
        self.assertIn("Admin sign in", body)
        self.assertIn("Instrument", body)
        self.assertEqual(body.count('class="input"'), 2)
        self.assertIn(f'href="{reverse("login")}"', body)

    def test_admin_login_is_noindex(self):
        response = self.client.get("/admin/login/")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_preview_pages_are_noindex(self):
        # The design previews stay behind the operator login; they are an
        # internal surface, so they are noindex rather than public.
        self.client.force_login(_user())
        response = self.client.get("/ui/preview/demo.html")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_operator_pages_are_not_noindex(self):
        self.client.force_login(_user())
        response = self.client.get(reverse("ui:desk"))
        self.assertNotIn("X-Robots-Tag", response)

    def test_admin_login_still_works_for_staff(self):
        get_user_model().objects.create_superuser(
            username="admin-operator", password="correct-horse-battery"
        )
        response = self.client.post(
            "/admin/login/",
            {
                "username": "admin-operator",
                "password": "correct-horse-battery",
                "next": "/admin/",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/admin/")
