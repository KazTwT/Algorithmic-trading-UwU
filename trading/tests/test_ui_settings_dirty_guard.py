"""UI-C15: Settings asks before throwing away unsaved edits.

Settings is a modal: the X, the Cancel button and the browser Back button all
leave the page, and every one of them used to drop the edits without a word.
The form now diffs itself against the values the page loaded with, disables
Save while nothing changed, shows an "Unsaved changes" note in the footer, and
confirms before Cancel / close / Back leave the page.  Reading preferences are
part of that diff too — nothing in Settings applies or persists until Save
changes succeeds.  A successful save sets ``leaving`` first so the navigation
it triggers is not blocked by the guard.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


def _v12_js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _v12_css() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"
    return path.read_text(encoding="utf-8")


def _settings_block() -> str:
    """The 4g settings-save IIFE, where the guard lives."""
    js = _v12_js()
    return js.split("/* ---- 4g. settings save", 1)[1].split(
        "/* ---- 4g2.", 1
    )[0]


class SettingsDirtyGuardTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v10", "auto_trading_enabled": False}
        )
        self.body = self.client.get(reverse("ui:settings")).content.decode("utf-8")

    def test_dirty_state_is_diffed_against_the_loaded_values(self):
        block = _settings_block()
        self.assertIn("var initial = snapshot();", block)
        self.assertIn("function isDirty()", block)
        self.assertIn("Object.keys(initial).some", block)

    def test_reading_preferences_are_part_of_the_unsaved_diff(self):
        block = _settings_block()
        self.assertNotIn("prefsDirty", block)
        self.assertNotIn("revertPrefs", block)
        self.assertIn("function isDirty()", block)
        self.assertIn("var now = snapshot();", block)
        # snapshot() walks form.elements, which now includes ui_pref_* fields
        self.assertIn("form.elements", block)

    def test_save_is_disabled_while_nothing_changed(self):
        block = _settings_block()
        self.assertIn("submit.disabled = !dirty;", block)
        self.assertIn("syncDirty();", block)

    def test_switches_and_number_fields_trigger_the_dirty_check(self):
        block = _settings_block()
        self.assertIn("form.addEventListener('input', syncDirty);", block)
        self.assertIn("form.addEventListener('change', syncDirty);", block)
        self.assertIn("closest('[data-switch]')", block)
        # snapshot() walks form.elements, so the hidden switch inputs and the
        # number fields are both part of the comparison
        self.assertIn("form.elements", block)

    def test_cancel_and_close_confirm_before_dropping_edits(self):
        block = _settings_block()
        self.assertIn("Discard unsaved changes?", block)
        self.assertIn("function confirmLeave()", block)
        cancel = block.split("document.querySelectorAll('[data-cancel-settings]')", 1)[1]
        self.assertIn("confirmLeave()", cancel)
        self.assertIn("e.preventDefault()", cancel)
        self.assertNotIn("revertPrefs", cancel)

    def test_browser_back_is_guarded(self):
        block = _settings_block()
        self.assertIn("window.addEventListener('beforeunload'", block)
        unload = block.split("window.addEventListener('beforeunload'", 1)[1]
        self.assertIn("e.preventDefault()", unload)
        self.assertIn("e.returnValue = ''", unload)

    def test_the_guard_does_not_block_the_navigation_after_a_successful_save(self):
        block = _settings_block()
        then_block = block.split(".then(function () {", 1)[1].split("})", 1)[0]
        self.assertIn("leaving = true;", then_block)
        self.assertLess(
            then_block.index("leaving = true;"),
            then_block.index("location.href = back"),
        )

    def test_a_failed_save_puts_the_button_back(self):
        block = _settings_block()
        catch_block = block.split(".catch(function (err) {", 1)[1].split("});", 1)[0]
        self.assertIn("saving = false;", catch_block)
        self.assertIn("syncDirty();", catch_block)

    def test_the_footer_shows_unsaved_changes(self):
        self.assertIn("Unsaved changes · <b>Save changes</b> to apply", _v12_js())
        self.assertIn('id="set-saved" aria-live="polite"', self.body)

    def test_the_dirty_note_is_styled_with_the_warn_colour(self):
        css = _v12_css()
        self.assertIn(".ovl-foot .saved.dirty", css)
        self.assertIn("saved.classList.toggle('dirty', dirty)", _v12_js())
