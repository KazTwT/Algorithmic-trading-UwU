"""Settings Save changes closes Settings and returns to the page it came from.

The account-menu link carries ``?next=``; the settings view validates it (same
host, not Settings itself) and falls back to the desk, so a direct visit or a
hand-edited URL cannot bounce the user off-site or loop.  The X, Cancel and the
save script all read the same validated target.
"""

from __future__ import annotations

from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class SettingsSaveReturnTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"strategy": "v8", "auto_trading_enabled": False}
        )

    def _settings(self, query: str = "") -> str:
        return self.client.get(reverse("ui:settings") + query).content.decode("utf-8")

    def test_the_account_menu_link_carries_the_current_page(self):
        body = self.client.get(reverse("ui:signals")).content.decode("utf-8")
        self.assertIn(
            f'href="{reverse("ui:settings")}?next={reverse("ui:signals")}"', body
        )

    def test_the_settings_page_returns_to_the_next_page(self):
        body = self._settings(f"?next={reverse('ui:signals')}")
        self.assertIn(f'data-return="{reverse("ui:signals")}"', body)
        self.assertIn(f'<a class="ovl-x" href="{reverse("ui:signals")}"', body)
        self.assertIn(f'<a class="btn btn-ghost" href="{reverse("ui:signals")}"', body)

    def test_direct_entry_falls_back_to_the_desk(self):
        body = self._settings()
        self.assertIn(f'data-return="{reverse("ui:desk")}"', body)

    def test_an_offsite_next_is_ignored(self):
        body = self._settings("?next=https://evil.example/x")
        self.assertIn(f'data-return="{reverse("ui:desk")}"', body)
        self.assertNotIn("evil.example", body)

    def test_a_protocol_relative_next_is_ignored(self):
        body = self._settings("?next=//evil.example/x")
        self.assertIn(f'data-return="{reverse("ui:desk")}"', body)
        self.assertNotIn("evil.example", body)

    def test_next_pointing_back_at_settings_falls_back_to_the_desk(self):
        body = self._settings(f"?next={reverse('ui:settings')}")
        self.assertIn(f'data-return="{reverse("ui:desk")}"', body)

    def test_next_keeps_its_query_string(self):
        body = self._settings("?next=/signals/?tab=open")
        self.assertIn('data-return="/signals/?tab=open"', body)

    def test_the_save_script_navigates_to_the_return_target(self):
        from pathlib import Path

        from django.conf import settings as django_settings

        js = (
            Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("form.getAttribute('data-return')", js)
        self.assertIn("location.href = back", js)
