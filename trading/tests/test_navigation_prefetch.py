"""#283: in-app navigation warms the next document before the click."""

import re
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase


class NavigationPrefetchTests(TestCase):
    def test_primary_nav_links_are_speculative_prefetch_targets(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        self.assertIn('type="speculationrules"', html)
        self.assertIn('"prefetch"', html)
        self.assertIn("a[data-prefetch='true']", html)
        self.assertGreaterEqual(html.count('data-prefetch="true"'), 7)

        # Fallback for browsers without Speculation Rules: hover/focus/touch
        # appends a <link rel="prefetch"> for the same destinations.
        self.assertIn("hint.rel = 'prefetch'", html)
        for event_name in ("pointerover", "pointerdown", "focusin", "touchstart"):
            self.assertIn(event_name, html)

    def test_prefetch_targets_are_same_origin_and_skip_the_current_url(self):
        """#283: only real in-app destinations may be warmed."""
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        anchors = re.findall(r"<a\b[^>]*data-prefetch=\"true\"[^>]*>", html)
        self.assertGreaterEqual(len(anchors), 7)
        for anchor in anchors:
            match = re.search(r"\bhref=\"([^\"]+)\"", anchor)
            self.assertIsNotNone(match, anchor)
            href = match.group(1)
            self.assertTrue(
                href.startswith("/") and not href.startswith("//"),
                f"prefetch target is not same-origin: {href}",
            )

        script = re.search(
            r"<script>(.*?hint\.rel = 'prefetch'.*?)</script>", html, re.S
        )
        self.assertIsNotNone(script)
        self.assertIn("url.origin === window.location.origin", script.group(1))
        self.assertIn("url.href !== window.location.href", script.group(1))

    def test_document_navigation_crossfades_instead_of_flashing(self):
        css = (
            Path(settings.BASE_DIR)
            / "trading"
            / "static"
            / "trading"
            / "css"
            / "app.css"
        ).read_text(encoding="utf-8")
        self.assertIn("@view-transition", css)
        self.assertIn("navigation: auto", css)
