"""External alert delivery: email with dedupe, redaction, and the changelog page.

The alert publisher mails every alert once per ``ALERT_DEDUPE_SECONDS`` window
per title+type, redacts details before they reach the wire, falls back to the
first superuser email when no recipient is configured, and never lets a mail
failure kill the publishing cycle.  The changelog page renders CHANGELOG.md as
plain text.
"""

from __future__ import annotations

from unittest.mock import patch

from django.core import mail
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.notification_service import (
    ALERT_DEDUPE_SECONDS,
    get_notification_publisher,
)
from trading.tests.support import AuthenticatedTestCase as TestCase


def _make_settings(**overrides):
    defaults = {
        "auto_trading_enabled": False,
        "digest_recipient": "ops@example.com",
    }
    defaults.update(overrides)
    SystemSettings.objects.update_or_create(pk=1, defaults=defaults)
    return SystemSettings.get_settings()


class ExternalAlertDeliveryTests(TestCase):
    def setUp(self):
        _make_settings()
        self.publisher = get_notification_publisher()
        self.publisher.reset()
        mail.outbox.clear()

    def _publish(self, title="Nightly backup failed", message="boom", alert_type="DANGER", details=None):
        return self.publisher.publish_alert(title, message, alert_type=alert_type, details=details)

    def test_first_alert_in_window_mails_once(self):
        self._publish(details={"dest_dir": "/backups/nightly"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.com"])
        self.assertIn("[DANGER] Nightly backup failed", mail.outbox[0].subject)
        self.assertIn("boom", mail.outbox[0].body)
        self.assertIn("/backups/nightly", mail.outbox[0].body)

    def test_duplicate_title_type_within_window_is_not_mailed(self):
        self._publish()
        self._publish()
        self._publish()
        self.assertEqual(len(mail.outbox), 1)

    def test_different_title_or_type_is_mailed_again(self):
        self._publish(title="Nightly backup failed", alert_type="DANGER")
        self._publish(title="Autotrader thread frozen", alert_type="DANGER")
        self._publish(title="Nightly backup failed", alert_type="WARNING")
        self.assertEqual(len(mail.outbox), 3)

    def test_details_are_redacted_before_they_reach_the_wire(self):
        self._publish(details={"Authorization": "Bearer super-secret-token", "dest_dir": "/b"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("super-secret-token", mail.outbox[0].body)
        self.assertIn("/b", mail.outbox[0].body)

    def test_no_recipient_skips_mail_without_raising(self):
        _make_settings(digest_recipient="")
        self._publish()
        self.assertEqual(len(mail.outbox), 0)

    def test_fallback_to_first_superuser_email(self):
        _make_settings(digest_recipient="")
        from django.contrib.auth import get_user_model

        User = get_user_model()
        User.objects.create_user(username="boss", password=None, is_superuser=True, email="boss@example.com")
        self._publish()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["boss@example.com"])

    def test_mail_failure_does_not_kill_the_cycle(self):
        with patch("trading.services.notification_service.send_mail", side_effect=RuntimeError("smtp down")):
            payload = self._publish()
        self.assertEqual(payload["title"], "Nightly backup failed")
        self.assertEqual(len(mail.outbox), 0)

    def test_dedupe_key_is_title_and_type(self):
        self._publish(title="T", alert_type="WARNING")
        self._publish(title="T", alert_type="DANGER")
        self.assertEqual(len(mail.outbox), 2)


class ChangelogPageTests(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(pk=1, defaults={"auto_trading_enabled": False})

    def test_changelog_page_renders(self):
        response = self.client.get(reverse("ui:changelog"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("What's new", html)
        self.assertIn("Release notes", html)

    def test_changelog_page_shows_the_file_contents(self):
        response = self.client.get(reverse("ui:changelog"))
        html = response.content.decode("utf-8")
        from pathlib import Path
        notes = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
        text = notes.read_text(encoding="utf-8")
        self.assertIn("External alert delivery", html)
        self.assertIn("Unreleased", html)
