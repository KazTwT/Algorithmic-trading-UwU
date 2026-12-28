"""UI-A12: the Settings section nav stays reachable on a phone.

``@media (max-width:720px)`` used to hide ``.ovl-nav`` while only the active
``.ovl-sec`` is displayed, so a phone was stuck on the first section (Trading)
with no way to open Risk / Orders / Costs / Data / Alerts / Access / Display /
Developer.  The sheet now keeps the nav as a horizontal, scrollable tab strip
between the header and the body, and the section script keeps the active tab
in view and resets the body scroll when the pane swaps.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from trading.models import SystemSettings


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _media_block(css: str, query: str) -> str:
    """Return the body of the first ``@media <query>{...}`` block."""
    start = css.index(f"@media {query}")
    open_at = css.index("{", start)
    depth = 0
    for i in range(open_at, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[open_at + 1 : i]
    raise AssertionError(f"unterminated @media {query}")


class SettingsMobileNavCssTests(TestCase):
    def setUp(self):
        self.css = _asset("v12.css")
        self.mobile = _media_block(self.css, "(max-width:720px)")

    def test_mobile_media_query_does_not_hide_the_nav(self):
        self.assertNotIn(".ovl-nav{display:none}", self.mobile)
        self.assertNotRegex(self.mobile, r"\.ovl-nav\s*\{[^}]*display\s*:\s*none")

    def test_mobile_nav_is_a_horizontal_scroll_strip(self):
        block = self.mobile.split(".ovl-nav{", 1)[1].split("}", 1)[0]
        self.assertIn("flex-direction:row", block)
        self.assertIn("overflow-x:auto", block)
        self.assertIn("grid-row:2", block)

    def test_mobile_sheet_gives_the_nav_its_own_row(self):
        sheet = self.mobile.split(".ovl-sheet{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-template-rows:auto auto 1fr auto", sheet)
        body = self.mobile.split(".ovl-body{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-row:3", body)
        foot = self.mobile.split(".ovl-foot{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-row:4", foot)

    def test_mobile_nav_items_do_not_shrink_or_wrap(self):
        block = self.mobile.split(".ovl-ni{", 1)[1].split("}", 1)[0]
        self.assertIn("flex:0 0 auto", block)
        self.assertIn("white-space:nowrap", block)
        self.assertIn(".ovl-nav-foot{display:none}", self.mobile)

    def test_desktop_nav_is_unchanged(self):
        desktop = self.css.split("@media (max-width:720px)", 1)[0]
        self.assertIn(".ovl-nav{\n  grid-row:2;border-right:1px solid var(--line)", desktop)
        self.assertIn("flex-direction:column", desktop)


class SettingsMobileNavMarkupTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123"
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode()

    def test_every_nav_link_targets_a_rendered_section(self):
        targets = re.findall(r'data-go="([^"]+)"', self.body)
        self.assertEqual(len(targets), 10)
        for target in targets:
            self.assertIn(f'id="{target}"', self.body, target)
            self.assertIn(f'href="#{target}"', self.body, target)

    def test_first_tab_is_marked_current(self):
        self.assertIn('data-go="sec-trading" aria-current="true"', self.body)

    def test_nav_is_labelled(self):
        self.assertIn('<nav class="ovl-nav" aria-label="Settings sections">', self.body)


class SettingsMobileNavScriptTests(TestCase):
    def setUp(self):
        self.js = _asset("v12.js")
        self.show = self.js.split("function show(id) {", 1)[1].split("\n    }", 1)[0]

    def test_show_marks_the_active_tab(self):
        self.assertIn("n.setAttribute('aria-current', 'true')", self.show)
        self.assertIn("n.removeAttribute('aria-current')", self.show)

    def test_show_scrolls_the_active_tab_into_view(self):
        self.assertIn(
            "n.scrollIntoView({block: 'nearest', inline: 'center'})", self.show
        )

    def test_show_resets_the_body_scroll(self):
        self.assertIn("body.scrollTop = 0", self.show)
        self.assertIn("document.querySelector('.ovl-body')", self.js)
