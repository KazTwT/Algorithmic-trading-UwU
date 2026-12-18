"""The v12 design mockups are served straight off disk at /ui/preview/.

They are standalone static pages (own CSS/JS/fonts, no Django template tags),
so they are mounted with ``django.views.static.serve`` instead of being ported
into ``trading/templates``.  The live UI is the Django rewrite in
``trading.ui_urls`` at the site root; these tests pin the *preview* mount only --
the mount point, the showcase landing page, and the traversal guard.

The live pages are covered by ``trading.tests_ui_views``.
"""

from pathlib import Path

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

UI_ROOT = Path(settings.BASE_DIR) / "docs" / "ui-revamp"


def _fetch(url):
    """Resolve ``url`` and call the view directly, bypassing auth middleware."""

    match = resolve(url)
    request = RequestFactory().get(url)
    response = match.func(request, *match.args, **match.kwargs)
    if hasattr(response, "streaming_content"):
        body = b"".join(response.streaming_content)
    else:
        body = response.content
    return response, body


class UiPreviewRouteTests(SimpleTestCase):
    def test_mockup_pages_are_committed(self):
        self.assertTrue(
            (UI_ROOT / "desk-v12.html").is_file(),
            f"v12 mockup missing at {UI_ROOT}",
        )

    def test_desk_page_serves(self):
        response, body = _fetch("/ui/preview/desk-v12.html")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"<!DOCTYPE html>", body)

    def test_root_redirects_to_the_demo(self):
        # /ui/preview/ is the showcase page, not a bare screen: it is what a
        # reviewer lands on, and it links out to every other page.  Call the
        # view directly so the auth middleware does not turn this into a login
        # redirect.
        match = resolve("/ui/preview/")
        response = match.func(RequestFactory().get("/ui/preview/"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/ui/preview/demo.html")

    def test_demo_page_serves_and_links_every_screen(self):
        response, body = _fetch("/ui/preview/demo.html")
        self.assertEqual(response.status_code, 200)
        for page in (
            b"desk-v12.html",
            b"accounts-v12.html",
            b"account-v12.html",
            b"signals-v12.html",
            b"universe-v12.html",
            b"how-v12.html",
            b"simulator-v12.html",
            b"settings-v12.html",
            b"states-v12.html",
            b"desk-v10.html",
        ):
            with self.subTest(page=page):
                self.assertIn(page, body)

    def test_relative_assets_serve(self):
        # The pages link fonts/, v12.css and v12.js relatively, so every one of
        # them has to resolve under the same /ui/preview/ mount.
        for url in (
            "/ui/preview/v12.css",
            "/ui/preview/v12.js",
            "/ui/preview/fonts/satoshi-400.woff2",
        ):
            with self.subTest(url=url):
                response, body = _fetch(url)
                self.assertEqual(response.status_code, 200)
                self.assertGreater(len(body), 1000)

    def test_traversal_is_refused(self):
        for url in (
            "/ui/preview/../settings.py",
            "/ui/preview/desk-v12.html/../../settings.py",
        ):
            with self.subTest(url=url):
                with self.assertRaises(Exception):
                    _fetch(url)

    def test_missing_page_404s(self):
        with self.assertRaises(Exception):
            _fetch("/ui/preview/does-not-exist.html")
