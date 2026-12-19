"""The account menu's Log out item must actually log you out.

Django 5+ ``LogoutView`` only accepts POST, so the old ``<a href="{% url
'logout' %}">`` returned 405 Method Not Allowed — a dead menu item.  It is now
a POST form, and the redirect lands on the styled login page instead of the
bare admin ``logged_out.html``.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase


class AccountMenuLogoutTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_logout_is_a_post_form_not_a_get_link(self):
        html = self._desk()
        self.assertNotIn('href="%s"' % reverse("logout"), html)
        form = re.search(
            r'<form[^>]*method="post"[^>]*action="%s"' % re.escape(reverse("logout")),
            html,
        )
        self.assertIsNotNone(form, "no POST form targeting the logout URL")
        self.assertIn("csrfmiddlewaretoken", html)

    def test_get_logout_is_still_rejected(self):
        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)

    def test_post_logout_ends_the_session(self):
        response = self.client.post(reverse("logout"))
        self.assertIn(response.status_code, (302, 200))
        self.assertNotIn("_auth_user_id", self.client.session)
        # and the desk is no longer reachable
        self.assertEqual(self.client.get(reverse("ui:desk")).status_code, 302)

    def test_logout_redirects_to_the_login_page(self):
        self.assertEqual(settings.LOGOUT_REDIRECT_URL, "/accounts/login/")
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/accounts/login/")
