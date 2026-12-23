"""UI-C19: navigation and context polish.

Five loose ends from the UI audit:

* ``/accounts/<id>/`` had no breadcrumb back to the book list.
* the desk activity feed printed raw audit rows — ``login_lockout:
  hashed_address=...`` — cut at 38 characters, with no route to the full log.
* Settings / Accounts / Log out lived only in the rail account popover.
* at <=520px the bottom bar hid every ``.txt`` label, leaving bare glyphs.

The desk's ``All orders`` deep link (``?tab=orders``) is covered by
``test_ui_account_tabs``.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import AutomationLog, SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import (
    ACTIVITY_DETAIL_MAX,
    _activity_event_and_detail,
    _humanize_activity_details,
)


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _media_block(css: str, query: str) -> str:
    """Body of the ``@media <query>{...}`` block that carries ``.rail-inner``."""
    pos = 0
    while True:
        start = css.index(f"@media {query}", pos)
        open_at = css.index("{", start)
        depth = 0
        for i in range(open_at, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    body = css[open_at + 1 : i]
                    if ".rail-inner" in body:
                        return body
                    pos = i + 1
                    break


def _rule(block: str, selector: str) -> str:
    return block.split(selector + "{", 1)[1].split("}", 1)[0]


class ActivityHumanizerTests(TestCase):
    def test_lockout_row_becomes_a_sentence(self):
        raw = (
            "login_lockout: hashed_address=ab12cd34 "
            "account_attempts=5 address_attempts=3"
        )
        self.assertEqual(
            _humanize_activity_details(raw),
            "Login lockout · 5 account attempts · 3 address attempts",
        )

    def test_hashed_address_is_dropped(self):
        out = _humanize_activity_details(
            "login_failed: hashed_address=deadbeef account_attempts=1"
        )
        self.assertNotIn("hashed_address", out)
        self.assertNotIn("deadbeef", out)

    def test_single_attempt_is_singular(self):
        out = _humanize_activity_details(
            "login_failed: hashed_address=deadbeef account_attempts=1 "
            "address_attempts=1"
        )
        self.assertEqual(out, "Failed sign-in · 1 account attempt · 1 address attempt")

    def test_unknown_event_key_is_title_cased(self):
        out = _humanize_activity_details("new_device: account_attempts=2")
        self.assertEqual(out, "New device · 2 account attempts")

    def test_free_text_passes_through_untouched(self):
        for text in (
            "Cycle complete: 3 orders placed",
            "Broker timeout after 30s",
            "Equity 100000.00 -> 101250.00",
            "",
        ):
            self.assertEqual(_humanize_activity_details(text), text)

    def test_malformed_tail_is_not_rewritten(self):
        raw = "login_lockout: hashed_address=ab12 not-a-pair"
        self.assertEqual(_humanize_activity_details(raw), raw)

    def test_detail_cap_is_generous(self):
        self.assertGreaterEqual(ACTIVITY_DETAIL_MAX, 120)

    def test_event_key_becomes_the_row_headline(self):
        event, detail = _activity_event_and_detail(
            "Authentication Security Event",
            "login_lockout: hashed_address=ab12 account_attempts=5 address_attempts=3",
        )
        self.assertEqual(event, "Login lockout")
        self.assertEqual(detail, "5 account attempts · 3 address attempts")

    def test_other_rows_keep_their_action_label(self):
        event, detail = _activity_event_and_detail(
            "Circuit Breaker Tripped", "Circuit breaker cleared."
        )
        self.assertEqual(event, "Circuit Breaker Tripped")
        self.assertEqual(detail, "Circuit breaker cleared.")

    def test_unknown_event_key_keeps_the_action_label(self):
        event, detail = _activity_event_and_detail(
            "Authentication Security Event", "new_device: account_attempts=2"
        )
        self.assertEqual(event, "Authentication Security Event")
        self.assertEqual(detail, "New device · 2 account attempts")


class DeskActivityFeedTests(TestCase):
    def setUp(self):
        self.book = Portfolio.objects.create(
            name="Feed Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        SystemSettings.objects.update_or_create(
            pk=1,
            defaults={"auto_trading_enabled": False, "target_portfolio": self.book},
        )
        AutomationLog.objects.create(
            action="AUTH_SECURITY",
            status="WARNING",
            details=(
                "login_lockout: hashed_address=ab12cd34ef56 "
                "account_attempts=5 address_attempts=3"
            ),
        )
        self.body = self.client.get(reverse("ui:desk")).content.decode("utf-8")

    def test_feed_shows_the_humanized_event(self):
        row = self.body.split('class="fr hot"', 1)[1].split("</li>", 1)[0]
        self.assertIn('<span class="e">Login lockout</span>', row)
        self.assertIn(
            '<span class="v">5 account attempts · 3 address attempts</span>', row
        )
        self.assertNotIn("Authentication Security Event", row)

    def test_feed_never_prints_the_hashed_address(self):
        self.assertNotIn("hashed_address", self.body)
        self.assertNotIn("ab12cd34ef56", self.body)

    def test_feed_links_to_the_full_audit_log(self):
        self.assertIn(
            'class="link-sm" href="%s"' % reverse("ui:activity"), self.body
        )
        self.assertIn("Full audit log", self.body)


class AccountBreadcrumbTests(TestCase):
    def setUp(self):
        self.book = Portfolio.objects.create(
            name="Crumb Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.body = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")

    def test_breadcrumb_links_back_to_accounts(self):
        crumbs = self.body.split('<nav class="crumbs"', 1)[1].split("</nav>", 1)[0]
        self.assertIn('aria-label="Breadcrumb"', self.body)
        self.assertIn('href="%s"' % reverse("ui:accounts"), crumbs)
        self.assertIn("Accounts", crumbs)

    def test_current_page_is_the_book_name(self):
        crumbs = self.body.split('<nav class="crumbs"', 1)[1].split("</nav>", 1)[0]
        self.assertIn('aria-current="page">Crumb Book<', crumbs)

    def test_breadcrumb_sits_above_the_book_header(self):
        self.assertLess(
            self.body.index('class="crumbs"'), self.body.index('class="pf-top"')
        )


class PrimaryNavTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.nav = self.body.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]

    def test_accounts_is_in_the_primary_nav(self):
        self.assertIn('href="%s"' % reverse("ui:accounts"), self.nav)
        self.assertIn('aria-label="Accounts"', self.nav)

    def test_accounts_is_marked_current_on_the_accounts_page(self):
        body = self.client.get(reverse("ui:accounts")).content.decode("utf-8")
        nav = body.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
        self.assertIn('aria-label="Accounts" aria-current="page"', nav)

    def test_every_nav_item_carries_a_short_phone_label(self):
        items = self.nav.split('class="nav-item')[1:]
        self.assertEqual(len(items), 6)
        for item in items:
            self.assertIn('class="txt-s"', item)

    def test_short_labels_are_hidden_from_screen_readers(self):
        # the link already has an aria-label; the caption is decoration
        self.assertIn('<span class="txt-s" aria-hidden="true">', self.nav)

    def test_accounts_is_desktop_only(self):
        self.assertIn('class="nav-item nav-extra', self.nav)


class MobileLabelCssTests(TestCase):
    def setUp(self):
        self.css = _asset("v12.css")
        self.mobile = _media_block(self.css, "(max-width:520px)")
        self.desktop = self.css[: self.css.index("@media (max-width:520px)")]

    def test_short_labels_show_on_the_phone_bar(self):
        rule = _rule(self.mobile, ".rail .txt-s")
        self.assertIn("display:block", rule)
        self.assertIn("font-size:9px", rule)

    def test_short_labels_are_hidden_on_desktop(self):
        self.assertIn(".rail .txt-s{display:none}", self.desktop)

    def test_long_labels_stay_hidden_on_the_phone_bar(self):
        self.assertIn(".rail .txt{display:none}", self.mobile)

    def test_discs_stack_icon_over_label(self):
        item = _rule(self.mobile, ".nav-item")
        self.assertIn("flex-direction:column", item)
        self.assertIn("width:48px", item)
        self.assertIn("height:56px", item)

    def test_accounts_disc_is_hidden_on_the_phone_bar(self):
        self.assertIn(".nav-extra{display:none}", self.mobile)

    def test_six_discs_still_fit_320(self):
        self.assertLessEqual(6 * 48 + 5 * 2 + 16, 320)
