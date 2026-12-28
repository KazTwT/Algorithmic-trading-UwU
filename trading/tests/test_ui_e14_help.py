"""E14: onboarding and help — first-run checklist, glossary, FAQ, error links.

The help page is the long-form answer behind every ``?err=`` flash line, the
glossary defines the words the pages print, and the desk shows a dismissible
first-run checklist until the reader closes it.  The ELI5 copy stays inside
``.e5-simp`` spans, which the stylesheet only shows while developer mode and
ELI5 are both on.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.test import Client
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import _FLASH_HELP


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _make_book(name: str = "Help Book") -> Portfolio:
    return Portfolio.objects.create(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


class HelpPageTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.response = self.client.get(reverse("ui:help"))
        self.assertEqual(self.response.status_code, 200)
        self.html = self.response.content.decode("utf-8")

    def test_help_page_renders_the_four_sections(self):
        for anchor in ("start", "glossary", "faq", "rules", "broker", "accounts", "promotion"):
            with self.subTest(anchor=anchor):
                self.assertIn(f'id="{anchor}"', self.html)
                self.assertIn(f'aria-labelledby="{anchor}"', self.html)

    def test_glossary_is_a_definition_list(self):
        self.assertIn('<dl class="gloss">', self.html)
        for term in ("Vote", "Gross exposure", "Rebalance grid", "Kill switch", "Promotion gate"):
            with self.subTest(term=term):
                self.assertIn(f"<dt>{term}</dt>", self.html)

    def test_faq_uses_native_details(self):
        self.assertIn('<details>', self.html)
        self.assertIn("<summary>Why did nothing happen today?</summary>", self.html)
        self.assertGreaterEqual(self.html.count("<details>"), 6)

    def test_do_and_dont_lists_exist(self):
        self.assertIn('<div class="do">', self.html)
        self.assertIn('<div class="dont">', self.html)
        self.assertIn("<h3>Do</h3>", self.html)
        self.assertIn("<h3>Don't</h3>", self.html)

    def test_help_page_links_to_the_live_pages(self):
        for name in ("ui:how", "ui:compare", "ui:settings", "ui:accounts", "ui:desk"):
            with self.subTest(name=name):
                self.assertIn(f'href="{reverse(name)}"', self.html)

    def test_help_page_keeps_the_shell(self):
        self.assertIn('class="skip-link" href="#main"', self.html)
        self.assertIn('id="main" tabindex="-1"', self.html)
        self.assertIn('<aside class="rail" aria-label="Sidebar">', self.html)

    def test_help_page_requires_login(self):
        response = Client().get(reverse("ui:help"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])

    def test_every_error_anchor_exists_on_the_help_page(self):
        for code, (anchor, _label) in _FLASH_HELP.items():
            with self.subTest(code=code):
                self.assertIn(f'id="{anchor}"', self.html)

    def test_eli5_copy_is_inside_e5_simp_spans(self):
        # The simplified sentence is only ever inside .e5-simp, which the
        # stylesheet hides unless developer mode and ELI5 are both on.
        self.assertIn('class="e5-simp"', self.html)
        visible = re.sub(r'<span class="e5-simp">.*?</span>', "", self.html, flags=re.S)
        self.assertNotIn("It counts how many of SPY's long-run averages", visible)
        self.assertIn("It counts how many of SPY's long-run averages", self.html)

    def test_eli5_stays_hidden_by_default_in_css(self):
        css = _asset("v12.css")
        self.assertIn(".e5-simp{display:none}", css)
        self.assertIn('html[data-dev="on"][data-eli5="on"] .e5-simp{display:inline}', css)


class HelpLinkTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def test_topbar_carries_a_help_link_on_every_page(self):
        _make_book()
        for name in ("ui:desk", "ui:how", "ui:settings", "ui:activity"):
            with self.subTest(name=name):
                body = self.client.get(reverse(name)).content.decode("utf-8")
                self.assertIn(f'href="{reverse("ui:help")}"', body)
                self.assertIn('aria-label="Help"', body)

    def test_help_link_is_marked_current_on_the_help_page(self):
        body = self.client.get(reverse("ui:help")).content.decode("utf-8")
        self.assertIn('aria-label="Help" aria-current="page"', body)


class FirstRunTourTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_tour_shows_once_a_book_exists(self):
        _make_book()
        html = self._desk()
        self.assertIn('id="tour-t"', html)
        self.assertIn("First run", html)
        self.assertIn(f'action="{reverse("ui:tour_done")}"', html)
        self.assertIn(f'href="{reverse("ui:help")}"', html)

    def test_tour_is_hidden_on_an_empty_desk(self):
        html = self._desk()
        self.assertNotIn('id="tour-t"', html)
        self.assertIn('<p class="e-t">No accounts yet</p>', html)

    def test_dismissing_the_tour_hides_it(self):
        _make_book()
        response = self.client.post(reverse("ui:tour_done"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("ui:desk"))
        self.assertNotIn('id="tour-t"', self._desk())

    def test_tour_dismissal_is_per_session(self):
        _make_book()
        self.client.post(reverse("ui:tour_done"))
        self.assertNotIn('id="tour-t"', self._desk())
        fresh = Client()
        fresh.force_login(self.operator)
        self.assertIn('id="tour-t"', fresh.get(reverse("ui:desk")).content.decode("utf-8"))

    def test_tour_done_is_post_only(self):
        response = self.client.get(reverse("ui:tour_done"))
        self.assertEqual(response.status_code, 405)

    def test_tour_done_requires_login(self):
        response = Client().post(reverse("ui:tour_done"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])


class ErrorStateHelpLinkTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        _make_book()

    def test_desk_error_links_to_the_matching_help_anchor(self):
        html = self.client.get(reverse("ui:desk") + "?err=revoke").content.decode("utf-8")
        self.assertIn("That account was not deleted", html)
        self.assertIn(f'href="{reverse("ui:help")}#accounts"', html)
        self.assertIn("How accounts work", html)

    def test_broker_errors_link_to_the_broker_section(self):
        for code in ("broker_state", "broker_no_accounts", "broker_error"):
            with self.subTest(code=code):
                html = self.client.get(
                    reverse("ui:desk") + f"?err={code}"
                ).content.decode("utf-8")
                self.assertIn(f'href="{reverse("ui:help")}#broker"', html)

    def test_compare_errors_link_to_the_promotion_section(self):
        for code in ("blocked", "phrase", "override"):
            with self.subTest(code=code):
                html = self.client.get(
                    reverse("ui:compare") + f"?err={code}"
                ).content.decode("utf-8")
                self.assertIn(f'href="{reverse("ui:help")}#promotion"', html)

    def test_unknown_error_code_renders_no_link(self):
        html = self.client.get(reverse("ui:desk") + "?err=nope").content.decode("utf-8")
        self.assertNotIn(f'{reverse("ui:help")}#', html)

    def test_no_error_renders_no_help_link(self):
        html = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertNotIn(f'{reverse("ui:help")}#', html)


class HelpCssTests(TestCase):
    def setUp(self):
        self.css = _asset("v12.css")

    def test_glossary_is_a_two_column_grid(self):
        self.assertIn(".gloss{", self.css)
        self.assertIn("grid-template-columns:minmax(120px,180px) minmax(0,1fr)", self.css)

    def test_faq_summary_has_a_visible_focus_ring(self):
        self.assertIn(".faq summary:focus-visible{outline:2px solid var(--t1)", self.css)

    def test_help_stacks_on_a_phone(self):
        self.assertIn(".gloss{grid-template-columns:1fr;gap:2px}", self.css)
        self.assertIn(".help-cols{grid-template-columns:1fr;gap:18px}", self.css)
