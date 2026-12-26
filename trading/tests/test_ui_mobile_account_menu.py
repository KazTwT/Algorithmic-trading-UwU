"""UI-A13: the account menu stays reachable on a phone.

``@media (max-width:520px)`` used to hide ``.rail-foot`` while ``#acct`` — the
only route to Settings, Switch account and Log out — lives inside it, so a phone
had no way to reach any of the three.  The bottom bar now keeps the account
button as one more disc, the discs shrink to 40px so six items (five nav plus
the account, dev on) still fit a 320px bar, and the popover opens above the bar
instead of beside the rail.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from trading.models import SystemSettings


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _media_blocks(css: str, query: str) -> list[tuple[int, str]]:
    """Return ``(start, body)`` for every ``@media <query>{...}`` block."""
    out: list[tuple[int, str]] = []
    pos = 0
    while True:
        try:
            start = css.index(f"@media {query}", pos)
        except ValueError:
            return out
        open_at = css.index("{", start)
        depth = 0
        for i in range(open_at, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    out.append((start, css[open_at + 1 : i]))
                    pos = i + 1
                    break


def _rule(block: str, selector: str) -> str:
    """Return the declarations of the first ``selector{...}`` rule in ``block``."""
    return block.split(selector + "{", 1)[1].split("}", 1)[0]


class MobileAccountMenuCssTests(TestCase):
    def setUp(self):
        self.css = _asset("v12.css")
        # there are two (max-width:520px) blocks; the rail one is the one that
        # carries .rail-inner
        blocks = _media_blocks(self.css, "(max-width:520px)")
        start, self.mobile = next(b for b in blocks if ".rail-inner" in b[1])
        self.desktop = self.css[:start]

    def test_mobile_bar_does_not_hide_the_rail_foot(self):
        self.assertNotIn(".rail-foot{display:none}", self.mobile)
        self.assertNotIn(".logo-row,.rail-foot{display:none}", self.mobile)
        foot = _rule(self.mobile, ".rail-foot")
        self.assertIn("display:flex", foot)
        self.assertIn("flex-direction:row", foot)

    def test_mobile_bar_keeps_its_width_while_the_menu_is_open(self):
        # the account script adds .rail.open; without it here the bar would snap
        # to the 252px desktop rail width while the popover is up
        rail = _rule(self.mobile, ".rail,.rail:hover,.rail:focus-within,.rail.open")
        self.assertIn("width:100%", rail)
        self.assertIn("height:64px", rail)

    def test_account_button_is_a_bar_disc(self):
        acct = _rule(self.mobile, ".nav-item.acct")
        self.assertIn("width:48px", acct)
        self.assertIn("height:48px", acct)
        self.assertIn(".acct-cv{display:none}", self.mobile)

    def test_discs_shrink_so_six_items_fit_320(self):
        ico = _rule(self.mobile, ".ico")
        self.assertIn("width:40px", ico)
        self.assertIn("flex:0 0 40px", ico)
        item = _rule(self.mobile, ".nav-item")
        self.assertIn("width:48px", item)
        # 6 x 48 + 5 x 2 gap + 16 padding = 314 <= 320
        self.assertLessEqual(6 * 48 + 5 * 2 + 16, 320)

    def test_popover_opens_above_the_bar(self):
        pop = _rule(self.mobile, ".acct-pop")
        self.assertIn("left:8px", pop)
        self.assertIn("right:8px", pop)
        self.assertIn("width:auto", pop)
        self.assertIn("bottom:72px", pop)

    def test_desktop_rail_and_popover_are_unchanged(self):
        desktop = self.desktop
        self.assertIn(
            ".rail-foot{padding-left:12px;display:flex;flex-direction:column;gap:8px}",
            desktop,
        )
        self.assertIn("left:calc(var(--rail-open) + 8px);bottom:12px;width:252px", desktop)
        self.assertIn("height:44px;width:208px;padding:0", desktop)


class MobileAccountMenuMarkupTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123"
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:desk")).content.decode()

    def test_account_button_is_in_the_rail_foot(self):
        foot = self.body.split('<div class="rail-foot">', 1)[1].split("</aside>", 1)[0]
        self.assertIn('id="acct"', foot)
        self.assertIn('class="nav-item acct"', foot)

    def test_account_button_announces_the_menu(self):
        self.assertIn('aria-haspopup="menu"', self.body)
        self.assertIn('aria-expanded="false"', self.body)
        self.assertIn('aria-controls="acct-pop"', self.body)
        self.assertIn('aria-label="Account menu, current:', self.body)

    def test_menu_carries_all_five_destinations(self):
        pop = self.body.split('id="acct-pop"', 1)[1].split('<div class="shell">', 1)[0]
        self.assertIn('id="acct-switch"', pop)
        self.assertIn("Switch account", pop)
        self.assertIn(f'href="{reverse("ui:activity")}"', pop)
        self.assertIn("Activity", pop)
        self.assertIn(f'href="{reverse("ui:settings")}?next=', pop)
        self.assertIn("Settings", pop)
        self.assertIn(f'href="{reverse("password_change")}"', pop)
        self.assertIn("Change password", pop)
        self.assertIn(f'action="{reverse("logout")}"', pop)
        self.assertIn("Log out", pop)

    def test_menu_is_a_menu(self):
        self.assertIn('id="acct-pop" role="menu" aria-labelledby="acct" hidden', self.body)
        self.assertEqual(self.body.count('role="menuitem"'), 5)


class MobileAccountMenuScriptTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz2", password="devpass123"
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.html = self.client.get(reverse("ui:desk")).content.decode()

    def test_escape_closes_and_returns_focus_to_the_button(self):
        self.assertIn(
            "if (e.key === 'Escape' && !pop.hidden) { shut(); btn.focus(); }",
            self.html,
        )

    def test_outside_click_closes_the_menu(self):
        self.assertIn("!pop.contains(e.target) && !btn.contains(e.target)", self.html)

    def test_switch_account_hands_off_to_the_accounts_modal(self):
        # The popover shuts on the way to the sheet, so the visible #acct
        # button is the opener that gets focus back on close.
        self.assertIn(
            "openModal(document.getElementById('acct-modal'), acctBtn)", self.html
        )
        self.assertIn("if (sw) sw.addEventListener('click', shut);", self.html)
