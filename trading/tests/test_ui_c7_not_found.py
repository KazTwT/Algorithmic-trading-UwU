"""UI-C7: favicon, styled 404 and robots.txt.

Before this, every page load logged a 404 for ``/favicon.ico`` (no
``<link rel="icon">`` anywhere in the shell or the login page), an unknown path
returned Django's bare default 404 HTML, and ``/robots.txt`` was a 404 too.
"""

from __future__ import annotations

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase


class FaviconTests(TestCase):
    def test_shell_links_both_icons(self):
        html = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn('rel="icon"', html)
        self.assertIn("/static/ui/favicon.svg", html)
        self.assertIn("/static/ui/favicon.ico", html)

    def test_login_page_links_the_icon(self):
        html = Client().get(reverse("login")).content.decode("utf-8")
        self.assertIn("/static/ui/favicon.svg", html)
        self.assertIn("/static/ui/favicon.ico", html)

    def test_favicon_ico_redirects_to_the_static_file(self):
        response = Client().get("/favicon.ico")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/static/ui/favicon.ico")

    def test_icon_files_are_on_the_static_path(self):
        for name in ("ui/favicon.svg", "ui/favicon.ico"):
            self.assertIsNotNone(finders.find(name), f"{name} missing from staticfiles")

    def test_svg_icon_is_served(self):
        response = Client().get("/static/ui/favicon.svg")
        self.assertEqual(response.status_code, 200)
        body = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("<svg", body)


class NotFoundPageTests(TestCase):
    def _anon(self, path="/does-not-exist-xyz"):
        # AuthenticatedTestCase signs self.client in; a fresh client is anonymous.
        return Client().get(path)

    def test_unknown_path_returns_the_styled_404(self):
        response = self._anon()
        self.assertEqual(response.status_code, 404)
        html = response.content.decode("utf-8")
        self.assertIn("This page does not exist", html)
        self.assertIn("ui/v12.css", html)
        self.assertNotIn(
            "The requested resource was not found on this server.",
            html,
            "still rendering Django's bare default 404",
        )

    def test_404_renders_without_view_context(self):
        """Django's handler passes only request_path/exception, and the
        template must also survive a render with no context at all."""
        html = render_to_string("404.html")
        self.assertIn("This page does not exist", html)

    def test_404_shows_the_requested_path(self):
        html = self._anon().content.decode("utf-8")
        self.assertIn("/does-not-exist-xyz", html)

    def test_404_offers_sign_in_to_anonymous(self):
        html = self._anon().content.decode("utf-8")
        self.assertIn(f'href="{reverse("login")}"', html)
        self.assertNotIn(f'href="{reverse("ui:desk")}"', html)

    def test_404_offers_the_overview_to_a_signed_in_operator(self):
        html = self.client.get("/does-not-exist-xyz").content.decode("utf-8")
        self.assertIn(f'href="{reverse("ui:desk")}"', html)


class RobotsTests(SimpleTestCase):
    def test_robots_disallows_everything(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn("Disallow: /", response.content.decode("utf-8"))


class NotFoundIsCheapTests(SimpleTestCase):
    """A 404 must not run the context processors.

    Django's default handler renders 404.html through RequestContext, which
    runs ``market_status`` — portfolios, signals, positions, settings.  A bot
    walking random paths would turn every miss into a handful of queries.
    SimpleTestCase forbids database access outright, so this fails loudly if
    the handler ever goes back to the default.
    """

    def test_404_does_not_touch_the_database(self):
        response = self.client.get("/does-not-exist-xyz")
        self.assertEqual(response.status_code, 404)
        self.assertIn("This page does not exist", response.content.decode("utf-8"))
