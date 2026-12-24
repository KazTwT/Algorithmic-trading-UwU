"""UI-C5: modal accessibility/UX.

Escape and the backdrop used to hide a sheet and leave focus on ``<body>``,
Tab walked straight out of the dialog into the page behind it, the page kept
scrolling under the backdrop, and the delete sheet on the account page opened by
setting ``hidden = false`` directly so it never got the opener restore at all.
The shared modal script now traps Tab inside the open sheet, locks page scroll
while a sheet is up, and exposes ``window.uiModal`` so page scripts open
through the same path.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase as TestCase


def _base_html() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "templates" / "ui" / "base.html"
    return path.read_text(encoding="utf-8")


def _account_html() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "templates" / "ui" / "account.html"
    return path.read_text(encoding="utf-8")


def _css() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"
    return path.read_text(encoding="utf-8")


class ModalA11yScriptTests(TestCase):
    def setUp(self):
        self.base = _base_html()

    def test_shared_modal_api_is_exposed_for_page_scripts(self):
        self.assertIn(
            "window.uiModal = { open: openModal, close: closeModal };", self.base
        )

    def test_tab_is_trapped_inside_the_open_sheet(self):
        self.assertIn("if (e.key !== 'Tab') return;", self.base)
        self.assertIn("e.preventDefault(); last.focus();", self.base)
        self.assertIn("e.preventDefault(); first.focus();", self.base)

    def test_focusable_list_skips_hidden_controls(self):
        self.assertIn("el.getClientRects().length > 0", self.base)

    def test_scroll_is_locked_while_a_sheet_is_open(self):
        self.assertIn("lockScroll(true);", self.base)
        self.assertIn("lockScroll(false);", self.base)
        self.assertIn("html.modal-open,html.modal-open body{overflow:hidden}", _css())

    def test_backdrop_click_closes_the_sheet(self):
        self.assertIn("e.target.classList.contains('modal')", self.base)
        self.assertIn("closeModal(e.target)", self.base)

    def test_escape_closes_every_open_sheet(self):
        self.assertIn(
            "document.querySelectorAll('.modal:not([hidden])').forEach(closeModal);",
            self.base,
        )

    def test_switch_account_sheet_restores_focus_to_the_visible_menu_button(self):
        # #acct-switch lives in the popover, which shuts before the sheet
        # opens; focusing it on close would land on nothing.
        self.assertIn(
            "openModal(document.getElementById('acct-modal'), acctBtn)", self.base
        )


class DeleteSheetUsesSharedModalTests(TestCase):
    def setUp(self):
        self.account = _account_html()

    def test_delete_sheet_opens_through_the_shared_api(self):
        self.assertIn("window.uiModal.open(modal, btn);", self.account)
        self.assertNotIn("modal.hidden = false;", self.account)

    def test_delete_sheet_keeps_its_cancel_and_form(self):
        self.assertIn('id="del-modal"', self.account)
        self.assertIn("data-close>Cancel</button>", self.account)
        self.assertIn('id="del-form"', self.account)

    def test_account_page_renders_the_delete_sheet(self):
        book = Portfolio.objects.create(
            name="Delete Me",
            initial_cash=100000,
            current_cash=100000,
            total_value=100000,
            is_active=True,
            owner=self.operator,
        )
        html = self.client.get(
            reverse("ui:account", args=[book.id])
        ).content.decode("utf-8")
        self.assertIn('id="del-modal"', html)
        self.assertIn(f'data-id="{book.id}"', html)
        self.assertIn("window.uiModal.open(modal, btn);", html)
