"""First-paint contract for the v12 UI shell.

Three things used to make a page load flash the wrong theme and re-fetch its
assets on every navigation:

1. ``<html data-theme>`` came from the session while ``v12.js`` re-applied
   ``localStorage`` at the end of ``<body>`` — so the server painted one theme
   and the script flipped it a frame later.
2. ``color-scheme`` was declared only for the light theme, so a dark page
   painted a white canvas before the stylesheet resolved.
3. The asset URLs carried a hand-bumped ``?v=20`` and WhiteNoise's default
   max-age is 60s, so the browser re-validated CSS and JS constantly.

These tests pin the fixes.  They are deliberately about the *rendered* HTML and
the *served* headers, not about the source files, because the bug was a
disagreement between the two.
"""

from __future__ import annotations

import re

from django.test import Client
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase

HASHED_ASSET = re.compile(r"/static/ui/v12\.(?:css|js)\?v=([0-9a-f]{10})")


class UIFirstPaintTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    # -- 1. the theme is decided before the stylesheet resolves --------------

    def test_theme_script_runs_before_the_stylesheet(self):
        html = self._desk()
        head = html.split("</head>", 1)[0]
        script_at = head.find("instrument-theme")
        css_at = head.find("v12.css")
        self.assertGreater(script_at, -1, "no inline theme script in <head>")
        self.assertGreater(css_at, -1, "stylesheet missing from <head>")
        self.assertLess(
            script_at,
            css_at,
            "the theme script must precede the stylesheet or the page paints "
            "the server's theme and flips afterwards",
        )

    def test_theme_script_is_not_deferred(self):
        """A deferred script runs after first paint, which is the bug."""
        html = self._desk()
        head = html.split("</head>", 1)[0]
        inline = head[head.find("<script>") : head.find("</script>")]
        self.assertNotIn("defer", inline)
        self.assertNotIn("async", inline)

    def test_session_theme_is_rendered_server_side(self):
        self.client.post(
            reverse("ui:prefs"),
            data='{"theme": "light"}',
            content_type="application/json",
        )
        html = self._desk()
        self.assertIn('data-theme="light"', html.split(">", 2)[1] + ">")

    def test_the_switch_can_reach_the_session_copy(self):
        """The server renders <html data-theme> from the session, so the switch
        has to POST /ui/prefs/ — localStorage alone never updates it."""
        html = self._desk()
        self.assertIn('name="prefs-url"', html)
        self.assertIn(reverse("ui:prefs"), html)
        response = self.client.get("/static/ui/v12.js")
        js = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("prefs-url", js)
        self.assertIn("__savePref", js)

    def test_the_script_trusts_the_server_theme_when_local_storage_is_empty(self):
        """A cold load has no localStorage entry.  The script used to default
        that to 'dark' and overwrite the session theme the server had just
        rendered, so the POST was pointless."""
        response = self.client.get("/static/ui/v12.js")
        js = b"".join(response.streaming_content).decode("utf-8")
        self.assertNotIn(
            "if (saved !== 'light' && saved !== 'dark') saved = 'dark';",
            js,
            "the empty-localStorage fallback must not hardcode dark",
        )
        self.assertIn("root.getAttribute('data-theme')", js)

    # -- 2. the canvas is the right colour before any body rule --------------

    def test_color_scheme_is_declared_on_the_root(self):
        response = self.client.get("/static/ui/v12.css")
        self.assertEqual(response.status_code, 200)
        css = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("html{color-scheme:dark}", css)
        self.assertIn('html[data-theme="light"]{color-scheme:light}', css)

    # -- 3. the assets are content-hashed and cached hard --------------------

    def test_asset_urls_carry_a_content_hash(self):
        html = self._desk()
        hashes = HASHED_ASSET.findall(html)
        self.assertEqual(len(hashes), 2, f"expected css+js hashed, got {hashes}")
        self.assertNotEqual(hashes[0], hashes[1], "css and js share a digest")

    def test_ui_assets_are_served_immutable(self):
        html = self._desk()
        url = HASHED_ASSET.search(html).group(0)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        cache_control = response.headers.get("Cache-Control", "")
        self.assertIn("immutable", cache_control)
        self.assertIn("max-age=315360000", cache_control)

    def test_other_static_files_keep_the_short_max_age(self):
        """Only /static/ui/ is content-hashed, so only it may be immutable."""
        response = self.client.get("/static/trading/css/app.css")
        self.assertEqual(response.status_code, 200)
        cache_control = response.headers.get("Cache-Control", "")
        self.assertNotIn("immutable", cache_control)
