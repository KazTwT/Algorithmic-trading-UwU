"""E12: the scheduled digest — schedule arithmetic, payload, delivery, UI.

The digest is one email per day (or week) with equity and P&L, the fills, the
V8 vs V9 paper comparison, the next rebalance and the errors in the window.
These tests pin the schedule (US Eastern wall clock, quiet hours, weekly
weekday), the idempotent delivery (one SENT row per slot), the settings
parsing, the /digest/ page and the background worker.
"""

from __future__ import annotations

import datetime as dt
import threading
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio, Trade
from trading.models import AutomationLog, DigestDelivery, Stock, SystemSettings
from trading.services import digest
from trading.tests.support import AuthenticatedTestCase as TestCase


def _utc(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=dt_timezone.utc)


#: 2026-12-28 is a Monday; December is EST (UTC-5), so 08:00 ET = 13:00 UTC.
MONDAY_0800_ET = _utc(2026, 12, 28, 13, 0)
MONDAY_0900_ET = _utc(2026, 12, 28, 14, 0)
MONDAY_0700_ET = _utc(2026, 12, 28, 12, 0)


def _enable(**overrides):
    defaults = {
        "digest_enabled": True,
        "digest_frequency": "daily",
        "digest_hour_et": 8,
        "digest_weekday": 0,
        "digest_recipient": "ops@example.com",
        "digest_quiet_start_hour": 22,
        "digest_quiet_end_hour": 7,
    }
    defaults.update(overrides)
    SystemSettings.objects.update_or_create(pk=1, defaults=defaults)
    return SystemSettings.get_settings()


class ScheduleTests(TestCase):
    def setUp(self):
        self.settings = _enable()

    def test_quiet_hours_wrap_midnight(self):
        # 23:00 ET = 04:00 UTC next day; 03:00 ET = 08:00 UTC; 12:00 ET = 17:00 UTC.
        self.assertTrue(digest.quiet_hours_active(_utc(2026, 12, 29, 4, 0), self.settings))
        self.assertTrue(digest.quiet_hours_active(_utc(2026, 12, 28, 8, 0), self.settings))
        self.assertFalse(digest.quiet_hours_active(_utc(2026, 12, 28, 17, 0), self.settings))

    def test_quiet_hours_equal_means_no_window(self):
        self.settings.digest_quiet_start_hour = 0
        self.settings.digest_quiet_end_hour = 0
        self.settings.save()
        self.assertFalse(digest.quiet_hours_active(_utc(2026, 12, 28, 4, 0), self.settings))

    def test_quiet_hours_daytime_window(self):
        self.settings.digest_quiet_start_hour = 9
        self.settings.digest_quiet_end_hour = 17
        self.settings.save()
        self.assertTrue(digest.quiet_hours_active(_utc(2026, 12, 28, 15, 0), self.settings))
        self.assertFalse(digest.quiet_hours_active(_utc(2026, 12, 28, 23, 0), self.settings))

    def test_slot_for_daily_before_the_hour_is_yesterday(self):
        slot = digest.slot_for(MONDAY_0700_ET, self.settings)
        self.assertEqual(slot, _utc(2026, 12, 27, 13, 0))

    def test_slot_for_daily_after_the_hour_is_today(self):
        slot = digest.slot_for(MONDAY_0900_ET, self.settings)
        self.assertEqual(slot, MONDAY_0800_ET)

    def test_slot_for_weekly_uses_the_weekday(self):
        self.settings.digest_frequency = "weekly"
        self.settings.digest_weekday = 0  # Monday
        self.settings.save()
        # Monday 09:00 ET -> this Monday 08:00 ET.
        self.assertEqual(digest.slot_for(MONDAY_0900_ET, self.settings), MONDAY_0800_ET)
        # Tuesday 09:00 ET -> the Monday before.
        tuesday = _utc(2026, 12, 29, 14, 0)
        self.assertEqual(digest.slot_for(tuesday, self.settings), MONDAY_0800_ET)

    def test_next_slot_is_strictly_after_now(self):
        self.assertEqual(digest.next_slot(MONDAY_0700_ET, self.settings), MONDAY_0800_ET)
        self.assertEqual(
            digest.next_slot(MONDAY_0800_ET, self.settings),
            _utc(2026, 12, 29, 13, 0),
        )

    def test_next_slot_weekly(self):
        self.settings.digest_frequency = "weekly"
        self.settings.digest_weekday = 0
        self.settings.save()
        self.assertEqual(
            digest.next_slot(MONDAY_0900_ET, self.settings),
            _utc(2027, 1, 4, 13, 0),
        )

    def test_digest_due_false_when_disabled(self):
        self.settings.digest_enabled = False
        self.settings.save()
        self.assertFalse(digest.digest_due(MONDAY_0900_ET, self.settings))

    def test_digest_due_true_when_enabled_and_no_sent_row(self):
        self.assertTrue(digest.digest_due(MONDAY_0900_ET, self.settings))

    def test_digest_due_false_after_a_sent_row_for_the_slot(self):
        DigestDelivery.objects.create(
            period="daily", window_end=MONDAY_0800_ET, status="SENT", recipient="ops@example.com"
        )
        self.assertFalse(digest.digest_due(MONDAY_0900_ET, self.settings))

    def test_digest_due_false_in_quiet_hours(self):
        late = _utc(2026, 12, 29, 4, 0)  # 23:00 ET
        self.assertFalse(digest.digest_due(late, self.settings))


class PayloadTests(TestCase):
    def setUp(self):
        self.settings = _enable()
        self.book = Portfolio.objects.create(
            name="V8 Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.book
        self.settings.save()
        self.now = MONDAY_0900_ET
        EquitySnapshot.objects.create(
            portfolio=self.book,
            timestamp=self.now - timedelta(hours=30),
            total_equity=Decimal("100000.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
        )
        EquitySnapshot.objects.create(
            portfolio=self.book,
            timestamp=self.now - timedelta(hours=1),
            total_equity=Decimal("101000.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("1000.00"),
        )
        self.stock = Stock.objects.create(ticker="AAPL", name="Apple")
        Trade.objects.create(
            portfolio=self.book,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("10"),
            price=Decimal("200.00"),
            filled_quantity=Decimal("10"),
            filled_price=Decimal("200.00"),
            filled_at=self.now - timedelta(hours=2),
            status="FILLED",
            source="v8",
        )
        error_log = AutomationLog.objects.create(
            action="ERROR",
            status="ERROR",
            details="<script>alert(1)</script> broker timeout",
        )
        # ``timestamp`` is auto_now_add, so pin it inside the digest window;
        # otherwise the test only passes while the wall clock is before ``now``.
        AutomationLog.objects.filter(pk=error_log.pk).update(
            timestamp=self.now - timedelta(hours=1)
        )

    def test_build_digest_reports_the_equity_change(self):
        payload = digest.build_digest("daily", now=self.now)
        block = payload["v8_equity"]
        self.assertEqual(block["book"], "V8 Book")
        self.assertAlmostEqual(block["equity"], 101000.0)
        self.assertAlmostEqual(block["change"], 1000.0)
        self.assertAlmostEqual(block["pct"], 1.0)

    def test_build_digest_counts_fills_and_errors(self):
        payload = digest.build_digest("daily", now=self.now)
        self.assertEqual(payload["fills"]["count"], 1)
        self.assertEqual(payload["fills"]["rows"][0]["ticker"], "AAPL")
        self.assertEqual(payload["errors"]["count"], 1)
        self.assertIn("broker timeout", payload["errors"]["rows"][0]["details"])

    def test_render_text_has_every_section(self):
        text = digest.render_text(digest.build_digest("daily", now=self.now))
        for heading in (
            "EQUITY & P&L",
            "FILLS",
            "V8 vs V9 (paper)",
            "NEXT REBALANCE",
            "ERRORS",
            "STATE",
        ):
            with self.subTest(heading=heading):
                self.assertIn(heading, text)
        self.assertIn("AAPL", text)

    def test_render_html_escapes_the_error_detail(self):
        html = digest.render_html(digest.build_digest("daily", now=self.now))
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_subject_for_carries_the_eastern_date(self):
        payload = digest.build_digest("daily", now=self.now)
        self.assertEqual(digest.subject_for(payload), "Instrument — daily digest · 2026-12-28")

    def test_weekly_window_is_seven_days(self):
        payload = digest.build_digest("weekly", now=self.now)
        self.assertEqual(payload["window_hours"], 168)
        self.assertEqual(payload["window_end"] - payload["window_start"], timedelta(hours=168))


class DeliveryTests(TestCase):
    def setUp(self):
        self.settings = _enable()
        self.now = MONDAY_0900_ET

    def test_dry_run_returns_the_text_and_creates_no_row(self):
        result = digest.send_digest("daily", now=self.now, dry_run=True)
        self.assertEqual(result["status"], "dry_run")
        self.assertIn("EQUITY & P&L", result["text"])
        self.assertEqual(result["recipient"], "ops@example.com")
        self.assertEqual(DigestDelivery.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_send_records_a_sent_row_and_mails_once(self):
        result = digest.send_digest("daily", now=self.now)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.com"])
        row = DigestDelivery.objects.get()
        self.assertEqual(row.status, "SENT")
        self.assertEqual(row.period, "daily")
        self.assertEqual(row.window_end, MONDAY_0800_ET)

    def test_second_send_for_the_same_slot_is_skipped(self):
        digest.send_digest("daily", now=self.now)
        again = digest.send_digest("daily", now=self.now + timedelta(minutes=5))
        self.assertEqual(again["status"], "skipped")
        self.assertEqual(again["reason"], "already_sent")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(DigestDelivery.objects.count(), 1)

    def test_disabled_is_skipped(self):
        self.settings.digest_enabled = False
        self.settings.save()
        result = digest.send_digest("daily", now=self.now)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "disabled")
        self.assertEqual(len(mail.outbox), 0)

    def test_quiet_hours_is_skipped(self):
        late = _utc(2026, 12, 29, 4, 0)  # 23:00 ET
        result = digest.send_digest("daily", now=late)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "quiet_hours")
        self.assertEqual(len(mail.outbox), 0)

    def test_force_sends_even_when_disabled(self):
        self.settings.digest_enabled = False
        self.settings.save()
        result = digest.send_digest("daily", now=self.now, force=True)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(len(mail.outbox), 1)

    def test_no_recipient_records_a_skipped_row(self):
        self.settings.digest_recipient = ""
        self.settings.save()
        result = digest.send_digest("daily", now=self.now)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "no_recipient")
        row = DigestDelivery.objects.get()
        self.assertEqual(row.status, "SKIPPED")
        self.assertEqual(row.recipient, "")

    def test_failure_records_a_failed_row(self):
        with patch.object(digest, "send_mail", side_effect=RuntimeError("smtp down")):
            result = digest.send_digest("daily", now=self.now)
        self.assertEqual(result["status"], "failed")
        self.assertIn("smtp down", result["error"])
        row = DigestDelivery.objects.get()
        self.assertEqual(row.status, "FAILED")
        self.assertIn("smtp down", row.detail)

    def test_unique_constraint_blocks_a_second_sent_row_for_the_slot(self):
        DigestDelivery.objects.create(
            period="daily", window_end=MONDAY_0800_ET, status="SENT", recipient="a@example.com"
        )
        with self.assertRaises(IntegrityError):
            DigestDelivery.objects.create(
                period="daily", window_end=MONDAY_0800_ET, status="SENT", recipient="b@example.com"
            )

    def test_test_period_ignores_enabled_and_quiet_hours(self):
        self.settings.digest_enabled = False
        self.settings.save()
        late = _utc(2026, 12, 29, 4, 0)
        result = digest.send_digest("test", now=late)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(DigestDelivery.objects.get().period, "test")

    def test_tick_is_not_due_when_disabled(self):
        self.settings.digest_enabled = False
        self.settings.save()
        self.assertEqual(digest.tick(self.now)["status"], "not_due")
        self.assertEqual(len(mail.outbox), 0)

    def test_tick_sends_when_due(self):
        result = digest.tick(self.now)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(len(mail.outbox), 1)

    def test_default_recipient_falls_back_to_the_superuser_email(self):
        self.settings.digest_recipient = ""
        self.settings.save()
        self.operator.email = "boss@example.com"
        self.operator.is_superuser = True
        self.operator.save()
        self.assertEqual(digest.default_recipient(), "boss@example.com")


class SettingsParsingTests(TestCase):
    def setUp(self):
        self.settings = _enable(digest_recipient="ops@example.com")

    def _post(self, **data):
        payload = {"full_form": "1", "format": "json"}
        payload.update(data)
        return self.client.post(reverse("trading:save_settings"), payload)

    def test_digest_fields_are_saved(self):
        response = self._post(
            digest_enabled="on",
            digest_frequency="weekly",
            digest_hour_et="7",
            digest_weekday="3",
            digest_recipient="new@example.com",
            digest_quiet_start_hour="21",
            digest_quiet_end_hour="6",
        )
        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=1)
        self.assertTrue(row.digest_enabled)
        self.assertEqual(row.digest_frequency, "weekly")
        self.assertEqual(row.digest_hour_et, 7)
        self.assertEqual(row.digest_weekday, 3)
        self.assertEqual(row.digest_recipient, "new@example.com")
        self.assertEqual(row.digest_quiet_start_hour, 21)
        self.assertEqual(row.digest_quiet_end_hour, 6)

    def test_hour_is_clamped_to_the_day(self):
        self._post(digest_hour_et="99", digest_quiet_start_hour="-4")
        row = SystemSettings.objects.get(pk=1)
        self.assertEqual(row.digest_hour_et, 23)
        self.assertEqual(row.digest_quiet_start_hour, 0)

    def test_junk_hour_keeps_the_stored_value(self):
        self._post(digest_hour_et="not-a-number")
        self.assertEqual(SystemSettings.objects.get(pk=1).digest_hour_et, 8)

    def test_junk_frequency_keeps_the_stored_value(self):
        self._post(digest_frequency="hourly")
        self.assertEqual(SystemSettings.objects.get(pk=1).digest_frequency, "daily")

    def test_bad_recipient_keeps_the_stored_address(self):
        self._post(digest_recipient="not-an-email")
        self.assertEqual(SystemSettings.objects.get(pk=1).digest_recipient, "ops@example.com")

    def test_blank_recipient_clears_it(self):
        self._post(digest_recipient="")
        self.assertEqual(SystemSettings.objects.get(pk=1).digest_recipient, "")

    def test_digest_switch_off_when_absent_from_a_full_form(self):
        self._post(digest_enabled="")
        self.assertFalse(SystemSettings.objects.get(pk=1).digest_enabled)


class DigestPageTests(TestCase):
    def setUp(self):
        self.settings = _enable()
        self.response = self.client.get(reverse("ui:digest"))
        self.assertEqual(self.response.status_code, 200)
        self.html = self.response.content.decode("utf-8")

    def test_page_renders_the_three_panels(self):
        for anchor in ("digest-schedule", "digest-preview", "digest-log"):
            with self.subTest(anchor=anchor):
                self.assertIn(f'id="{anchor}"', self.html)
                self.assertIn(f'aria-labelledby="{anchor}"', self.html)

    def test_page_shows_the_schedule_and_the_preview(self):
        self.assertIn("Daily at 8:00 ET", self.html)
        self.assertIn("ops@example.com", self.html)
        self.assertIn("EQUITY &amp; P&amp;L", self.html)
        self.assertIn("NEXT REBALANCE", self.html)

    def test_page_shows_the_empty_delivery_log(self):
        self.assertIn("No digest has been attempted yet.", self.html)

    def test_page_lists_delivery_rows(self):
        DigestDelivery.objects.create(
            period="daily",
            window_end=MONDAY_0800_ET,
            status="SENT",
            recipient="ops@example.com",
            subject="Instrument — daily digest · 2026-12-28",
            detail="1 message(s)",
        )
        html = self.client.get(reverse("ui:digest")).content.decode("utf-8")
        self.assertIn("Instrument — daily digest · 2026-12-28", html)
        self.assertIn("1 message(s)", html)

    def test_period_switch_renders_the_weekly_preview(self):
        html = self.client.get(reverse("ui:digest") + "?period=weekly").content.decode("utf-8")
        self.assertIn("over 168h", html)

    def test_page_requires_login(self):
        anonymous = Client()
        response = anonymous.get(reverse("ui:digest"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_send_test_button_posts_to_the_test_endpoint(self):
        self.assertIn(f'action="{reverse("ui:digest_send_test")}"', self.html)
        self.assertIn("Send test digest", self.html)

    def test_settings_page_has_the_digest_section(self):
        html = self.client.get(reverse("ui:settings")).content.decode("utf-8")
        self.assertIn('id="sec-digest"', html)
        self.assertIn('name="digest_enabled"', html)
        self.assertIn('name="digest_frequency"', html)
        self.assertIn('name="digest_hour_et"', html)
        self.assertIn('name="digest_weekday"', html)
        self.assertIn('name="digest_recipient"', html)
        self.assertIn('name="digest_quiet_start_hour"', html)
        self.assertIn('name="digest_quiet_end_hour"', html)
        self.assertIn(f'href="{reverse("ui:digest")}"', html)


class DigestSendTestEndpointTests(TestCase):
    def setUp(self):
        self.settings = _enable()

    def test_post_sends_a_test_digest_and_redirects(self):
        response = self.client.post(reverse("ui:digest_send_test"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("sent=1", response["Location"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(DigestDelivery.objects.get().period, "test")

    def test_get_is_not_allowed(self):
        response = self.client.get(reverse("ui:digest_send_test"))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(len(mail.outbox), 0)

    def test_post_requires_login(self):
        anonymous = Client()
        response = anonymous.post(reverse("ui:digest_send_test"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
        self.assertEqual(len(mail.outbox), 0)

    def test_failure_redirects_with_the_error_code(self):
        with patch.object(digest, "send_mail", side_effect=RuntimeError("smtp down")):
            response = self.client.post(reverse("ui:digest_send_test"))
        self.assertIn("err=failed", response["Location"])
        html = self.client.get(response["Location"]).content.decode("utf-8")
        self.assertIn("could not be sent", html)


class DigestWorkerTests(TestCase):
    def setUp(self):
        digest.stop_digest_thread()

    def test_thread_starts_once_and_stops(self):
        called = threading.Event()
        with patch.object(digest, "tick", side_effect=lambda *a, **k: called.set()):
            thread = digest.start_digest_thread(interval_seconds=60)
            try:
                self.assertTrue(thread.is_alive())
                self.assertEqual(thread.name, "DigestThread")
                self.assertIs(digest.start_digest_thread(interval_seconds=60), thread)
                self.assertTrue(called.wait(5.0))
            finally:
                digest.stop_digest_thread()
        self.assertFalse(thread.is_alive())

    def test_worker_survives_a_tick_error(self):
        calls = []
        done = threading.Event()

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("db blip")
            done.set()

        with patch.object(digest, "tick", side_effect=flaky):
            thread = digest.start_digest_thread(interval_seconds=0.05)
            try:
                self.assertTrue(done.wait(5.0))
                self.assertTrue(thread.is_alive())
            finally:
                digest.stop_digest_thread()
        self.assertGreaterEqual(len(calls), 2)


class DigestCommandTests(TestCase):
    def setUp(self):
        self.settings = _enable()

    def test_dry_run_prints_the_text_and_sends_nothing(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("send_digest", "--dry-run", stdout=out)
        self.assertIn("EQUITY & P&L", out.getvalue())
        self.assertEqual(len(mail.outbox), 0)

    def test_force_sends(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("send_digest", "--force", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Digest sent", out.getvalue())
