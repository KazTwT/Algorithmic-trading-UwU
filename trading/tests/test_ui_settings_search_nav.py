"""UI-B9: jumping to a settings section while a search is active showed it blank.

Typing "stop loss" hides every non-matching ``.row``.  Clicking a nav item then
called ``show(id)``, which un-hides the section but not its rows, so Display
opened with 0 of its 2 rows visible and the search box still holding the term.
The nav handler now clears ``#set-q`` and fires ``input`` before ``show(id)``.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from trading.models import SystemSettings


def _js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _nav_handler() -> str:
    """The ``navs`` click binding from the settings IIFE."""
    js = _js()
    block = js.split("/* ---- 4f. settings", 1)[1]
    return block.split("Array.prototype.forEach.call(navs, function (a) {", 1)[1].split(
        "\n    });", 1
    )[0]


class SettingsSearchNavScriptTests(TestCase):
    def setUp(self):
        self.handler = _nav_handler()

    def test_nav_click_clears_the_search_box(self):
        self.assertIn("q.value = ''", self.handler)

    def test_nav_click_re_runs_the_filter_so_rows_come_back(self):
        self.assertIn("q.dispatchEvent(new Event('input'))", self.handler)

    def test_the_search_is_cleared_before_the_section_is_shown(self):
        self.assertLess(
            self.handler.index("q.dispatchEvent"),
            self.handler.index("show(a.getAttribute('data-go'))"),
        )

    def test_the_clear_is_guarded_so_an_empty_box_is_a_no_op(self):
        self.assertIn("if (q && q.value) {", self.handler)

    def test_the_input_handler_still_restores_every_row_when_the_term_is_empty(self):
        js = _js()
        block = js.split("/* ---- 4f. settings", 1)[1]
        handler = block.split("q.addEventListener('input', function () {", 1)[1].split(
            "\n      });", 1
        )[0]
        self.assertIn("row.hidden = !match", handler)
        self.assertIn("sec.hidden = false", handler)
        self.assertIn("sec.classList.toggle('on', sec.id === active)", handler)


class SettingsSearchNavMarkupTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123"
        )
        self.client.force_login(user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode()

    def test_the_search_box_and_the_nav_are_both_on_the_page(self):
        self.assertIn('id="set-q"', self.body)
        self.assertIn('data-go="sec-display"', self.body)
        self.assertIn('id="sec-display"', self.body)
