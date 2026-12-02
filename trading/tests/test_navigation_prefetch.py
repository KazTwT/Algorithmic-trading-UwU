"""#283: in-app navigation warms the next document before the click."""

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
