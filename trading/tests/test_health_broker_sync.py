"""#111: broker-mode health must include sync freshness, not just liveness."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.watchdog import check_system_health


class BrokerSyncHealthTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.auto_trading_enabled = True
        self.settings.execution_interval_minutes = 15
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Broker Health Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            last_synced_at=timezone.now(),
            sync_status="OK",
            snaptrade_user_id="health-user",
            snaptrade_account_id="health-account",
            snaptrade_user_secret="health-secret",
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        watchdog_patch = patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        )
        watchdog_patch.start()
        self.addCleanup(watchdog_patch.stop)

        # #322: these tests are about broker sync, not V10 history readiness.
        # V10.1 was retired on 2026-12-25 and the history gate is gone.
        # The V8 cross-section gate is not what these tests exercise either.
        panel_patch = patch(
            "trading.services.watchdog._v8_panel_health",
            return_value={
                "expected_session": "2026-12-16",
                "last_session": "2026-12-16",
                "stale": False,
            },
        )
        panel_patch.start()
        self.addCleanup(panel_patch.stop)

    def test_fresh_broker_sync_is_healthy(self):
        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertTrue(health["broker_sync"]["fresh"])
        self.assertEqual(health["broker_sync"]["status"], "OK")
        self.assertFalse(health["broker_sync"]["error_present"])

    def test_stale_broker_sync_reports_degraded(self):
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now() - timedelta(days=3)
        )

        # Pin the session open: outside market hours a stale sync is expected
        # (UI-A4) and this test is about the in-session gate.
        with patch(
            "trading.services.watchdog._autotrader_session_open",
            return_value=True,
        ):
            health = check_system_health()

        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["broker_sync"]["fresh"])
        self.assertGreater(health["broker_sync"]["age_seconds"], 60)
        self.assertTrue(health["broker_sync"]["session_open"])
        self.assertFalse(health["broker_sync"]["stale_expected"])

        with patch(
            "trading.services.watchdog._autotrader_session_open",
            return_value=True,
        ):
            strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)

    def test_stale_broker_sync_while_market_closed_is_healthy(self):
        # Weekend/holiday: the daemon sleeps, so the last good sync ages past
        # stale_after.  That is expected, not a 503.
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now() - timedelta(days=3),
            sync_status="OK",
        )

        with patch(
            "trading.services.watchdog._autotrader_session_open",
            return_value=False,
        ):
            health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["broker_sync"]["fresh"])
        self.assertFalse(health["broker_sync"]["session_open"])
        self.assertTrue(health["broker_sync"]["stale_expected"])

    def test_failed_broker_sync_stays_degraded_while_market_closed(self):
        # A real failure (PARTIAL) is not excused by a closed market.
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now() - timedelta(days=3),
            sync_status="PARTIAL",
            broker_sync_error="balance endpoint did not confirm cash/equity",
        )

        with patch(
            "trading.services.watchdog._autotrader_session_open",
            return_value=False,
        ):
            health = check_system_health()

        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["broker_sync"]["stale_expected"])

        with patch(
            "trading.services.watchdog._autotrader_session_open",
            return_value=False,
        ):
            strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)

    def test_autotrader_session_open_follows_the_market_calendar(self):
        from trading.services import watchdog as watchdog_mod

        with patch(
            "trading.services.market_calendar.is_market_open",
            return_value=False,
        ):
            self.assertFalse(watchdog_mod._autotrader_session_open(self.settings))

        with patch(
            "trading.services.market_calendar.is_market_open",
            return_value=True,
        ):
            self.assertTrue(watchdog_mod._autotrader_session_open(self.settings))

        # market_hours_only off: the daemon runs around the clock.
        self.settings.market_hours_only = False
        self.settings.save(update_fields=["market_hours_only"])
        with patch(
            "trading.services.market_calendar.is_market_open",
            return_value=False,
        ):
            self.assertTrue(watchdog_mod._autotrader_session_open(self.settings))

    def test_partial_broker_sync_reports_degraded(self):
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            sync_status="PARTIAL",
            broker_sync_error="balance endpoint did not confirm cash/equity",
        )

        health = check_system_health()

        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["broker_sync"]["fresh"])
        # Public probe says an explanation exists, not what it says.
        self.assertTrue(health["broker_sync"]["error_present"])
        self.assertNotIn("balance", str(health["broker_sync"]))

        strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)

    def test_stale_sync_is_not_unhealthy_when_auto_trading_is_paused(self):
        self.settings.auto_trading_enabled = False
        self.settings.save(update_fields=["auto_trading_enabled"])
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=None,
            sync_status="PARTIAL",
        )

        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["broker_sync"]["fresh"])

    def test_paper_mode_ignores_broker_sync_freshness(self):
        self.settings.execution_mode = "paper"
        self.settings.save(update_fields=["execution_mode"])
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=None,
            sync_status="PARTIAL",
        )

        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertIsNone(health["broker_sync"])
