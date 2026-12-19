"""P0: the pre-v12 UI is a dead end — nothing can fall back to it.

The legacy pages live under ``/legacy/`` and are only mounted while
``LEGACY_UI_ENABLED`` is on (the test suite).  In production the whole tree
404s, the v12 templates never link to it, and the SnapTrade callback lands in
the v12 UI instead of rendering ``trading/snaptrade_success.html``.
"""

import importlib
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import clear_url_caches

import trading.urls as trading_urls

UI_TEMPLATE_DIR = Path(settings.BASE_DIR) / "trading" / "templates" / "ui"

# Every ``{% url 'trading:<name>' %}`` the v12 templates are allowed to use.
# These are the shared POST/API endpoints; the page views are all legacy.
LEGACY_PAGE_NAMES = {
    "dashboard",
    "dashboard_direct",
    "portfolio_direct",
    "home",
    "personal_portfolio",
    "how_it_works",
    "how_it_works_math",
    "dashboard_alt",
    "portfolio_detail",
    "delete_portfolio",
    "rename_portfolio",
    "portfolio_list",
    "create_portfolio",
    "momentum_scores",
    "trading_signals",
    "universe",
    "settings",
    "test_simulator",
    "simulator",
}


def _reload_urlconf():
    # Reload the root urlconf too: its ``include('trading.urls')`` holds a
    # URLResolver whose ``url_patterns`` cached_property would otherwise keep
    # the pre-reload pattern list.
    import momentum_trader.urls as root_urls

    importlib.reload(trading_urls)
    importlib.reload(root_urls)
    clear_url_caches()


class LegacyUIGateTests(SimpleTestCase):
    def tearDown(self):
        _reload_urlconf()

    def test_legacy_tree_is_not_mounted_when_disabled(self):
        with override_settings(LEGACY_UI_ENABLED=False):
            _reload_urlconf()
            patterns = [str(p.pattern) for p in trading_urls.urlpatterns]
            self.assertFalse(
                [p for p in patterns if p.startswith("legacy/")],
                "the /legacy/ tree must not be routable in production",
            )
            # The shared endpoints the v12 UI posts to stay mounted.
            self.assertIn("snaptrade/callback/", patterns)
            self.assertIn("portfolio/<int:portfolio_id>/sync/", patterns)

    def test_legacy_tree_is_mounted_for_the_test_suite(self):
        self.assertTrue(settings.LEGACY_UI_ENABLED)
        patterns = [str(p.pattern) for p in trading_urls.urlpatterns]
        self.assertIn("legacy/", patterns)

    def test_legacy_pages_404_when_disabled(self):
        with override_settings(LEGACY_UI_ENABLED=False):
            _reload_urlconf()
            # secure=True skips the http->https redirect so the URLconf is
            # actually consulted.
            response = self.client.get("/legacy/", secure=True)
            self.assertEqual(response.status_code, 404)


class NoLegacyLinksTests(SimpleTestCase):
    def test_v12_templates_never_link_to_a_legacy_page(self):
        url_re = re.compile(r"{%\s*url\s+['\"]trading:([A-Za-z0-9_]+)['\"]")
        offenders = []
        for path in sorted(UI_TEMPLATE_DIR.glob("*.html")):
            text = path.read_text(encoding="utf-8")
            if "/legacy/" in text:
                offenders.append(f"{path.name}: /legacy/ link")
            for name in url_re.findall(text):
                if name in LEGACY_PAGE_NAMES:
                    offenders.append(f"{path.name}: trading:{name}")
        self.assertEqual(offenders, [])

    def test_snaptrade_success_template_is_gone(self):
        legacy_dir = Path(settings.BASE_DIR) / "trading" / "templates" / "trading"
        self.assertFalse((legacy_dir / "snaptrade_success.html").exists())
        source = (Path(settings.BASE_DIR) / "trading" / "views.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("snaptrade_success.html", source)
