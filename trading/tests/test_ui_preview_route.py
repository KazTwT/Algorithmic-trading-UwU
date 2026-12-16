"""The v12 UI preview pages are served straight off disk at /ui/.

They are standalone static mockups (own CSS/JS/fonts, no Django template
tags), so they are mounted with ``django.views.static.serve`` instead of being
ported into ``trading/templates``.  These tests pin the two things that would
break silently: the mount point and the path-traversal guard.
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
        response, body = _fetch("/ui/desk-v12.html")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"<!DOCTYPE html>", body)

    def test_relative_assets_serve(self):
        # The pages link fonts/, v12.css and v12.js relatively, so every one of
        # them has to resolve under the same /ui/ mount.
        for url in ("/ui/v12.css", "/ui/v12.js", "/ui/fonts/satoshi-400.woff2"):
            with self.subTest(url=url):
                response, body = _fetch(url)
                self.assertEqual(response.status_code, 200)
                self.assertGreater(len(body), 1000)

    def test_traversal_is_refused(self):
        for url in ("/ui/../settings.py", "/ui/desk-v12.html/../../settings.py"):
            with self.subTest(url=url):
                with self.assertRaises(Exception):
                    _fetch(url)

    def test_missing_page_404s(self):
        with self.assertRaises(Exception):
            _fetch("/ui/does-not-exist.html")
