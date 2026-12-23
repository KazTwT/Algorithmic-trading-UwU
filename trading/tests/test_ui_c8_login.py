"""UI-C8: the login page wears the Instrument shell and skips signed-in users.

Before this the form was a standalone page with an inline ``<style>`` block,
the old QuantTrader title and no theme support, and an operator who was
already signed in still got a 200 login form at ``/accounts/login/``.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse


class LoginShellTests(TestCase):
    def setUp(self):
        cache.clear()
        self.anonymous = Client()

    def _html(self, path=None):
        response = self.anonymous.get(path or reverse("login"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_login_page_loads_the_v12_stylesheet(self):
        self.assertIn("ui/v12.css", self._html())

    def test_login_page_is_instrument_branded(self):
        html = self._html()
        self.assertIn("Instrument", html)
        self.assertNotIn("QuantTrader", html)

    def test_login_page_drops_the_old_inline_shell(self):
        html = self._html()
        self.assertNotIn("#f6f7f9", html)
        self.assertNotIn("place-items: center", html)

    def test_login_page_prepaints_the_stored_theme(self):
        html = self._html()
        self.assertIn('data-theme="dark"', html)
        self.assertIn("instrument-theme", html)

    def test_login_page_offers_a_theme_switch(self):
        html = self._html()
        self.assertIn('id="theme"', html)
        self.assertIn("Switch to light mode", html)

    def test_login_fields_carry_the_input_class(self):
        self.assertEqual(self._html().count('class="input"'), 2)

    def test_login_form_posts_back_to_the_login_url(self):
        html = self._html()
        self.assertIn(f'action="{reverse("login")}"', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertIn('name="next"', html)

    def test_next_is_kept_in_the_form(self):
        html = self._html("/accounts/login/?next=/accounts/")
        self.assertIn('value="/accounts/"', html)

    def test_offsite_next_is_not_echoed_into_the_form(self):
        html = self._html("/accounts/login/?next=https://evil.example/")
        self.assertNotIn("evil.example", html)

    def test_failed_login_keeps_the_shell_and_shows_the_error(self):
        response = self.anonymous.post(
            reverse("login"), {"username": "nobody", "password": "wrong"}
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("ui/v12.css", html)
        self.assertIn('class="auth-err"', html)
        self.assertIn('role="alert"', html)

    def test_lockout_renders_inside_the_shell(self):
        for index in range(5):
            self.anonymous.post(
                reverse("login"),
                {"username": "nobody", "password": f"wrong-{index}"},
            )
        response = self.anonymous.post(
            reverse("login"), {"username": "nobody", "password": "wrong-final"}
        )
        self.assertEqual(response.status_code, 429)
        html = response.content.decode("utf-8")
        self.assertIn("Too many failed sign-in attempts", html)
        self.assertIn("ui/v12.css", html)


class SignedInRedirectTests(TestCase):
    def setUp(self):
        cache.clear()
        self.operator = get_user_model().objects.create_user(
            username="c8-operator", password="correct-horse-battery"
        )
        self.client.force_login(self.operator)

    def test_signed_in_operator_is_sent_to_the_desk(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_signed_in_operator_honours_a_safe_next(self):
        response = self.client.get(reverse("login") + "?next=/accounts/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/accounts/")

    def test_signed_in_operator_ignores_an_offsite_next(self):
        response = self.client.get(reverse("login") + "?next=https://evil.example/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_next_pointing_at_the_login_page_does_not_loop(self):
        response = self.client.get(reverse("login") + "?next=/accounts/login/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_anonymous_still_gets_the_form(self):
        response = Client().get(reverse("login"))
        self.assertEqual(response.status_code, 200)

    def test_logout_returns_to_the_login_form(self):
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("login"))
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
