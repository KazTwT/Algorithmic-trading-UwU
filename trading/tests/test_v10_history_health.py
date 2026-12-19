"""#322: the health probe must see a missing/stale V10.1 decision history.

The host refuses to plan when the four-fund history is missing, stale or
unverified, but ``/api/health/`` stayed green.  These tests pin the new
``v10_history`` section and the degrade gate.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from trading.models import PriceData, Stock, SystemSettings
from trading.services.market_calendar import is_trading_day
from trading.services.v10_history import HISTORY_TICKERS
from trading.services.watchdog import check_system_health

EXPECTED = date(2026, 12, 16)


def _sessions(expected=EXPECTED):
    start = expected - timedelta(days=350)
    days = []
    cursor = start
    while cursor <= expected:
        if is_trading_day(cursor):
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _seed_history(expected=EXPECTED, tickers=HISTORY_TICKERS, skip=()):
    days = _sessions(expected)
    for ticker in tickers:
        if ticker in skip:
            continue
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker, defaults={"name": ticker}
        )
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=Decimal("100"),
                    high=Decimal("101"),
                    low=Decimal("99"),
                    close=Decimal("100"),
                    adjusted_close=Decimal("100"),
                    volume=1000,
                    session_kind=PriceData.SESSION_RTH,
                    close_minute_et=16 * 60,
                )
                for day in days
            ]
        )


class V10HistoryHealthTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.strategy = "v10"
        self.settings.save()

        watchdog_patch = patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        )
        watchdog_patch.start()
        self.addCleanup(watchdog_patch.stop)

        # Pin the decision session so the seeded history is deterministic.
        session_patch = patch(
            "trading.services.market_calendar.expected_decision_session",
            return_value=EXPECTED,
        )
        session_patch.start()
        self.addCleanup(session_patch.stop)

    def test_health_degrades_when_v10_history_is_missing(self):
        health = check_system_health()

        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 503)
        self.assertTrue(health["v10_history"]["stale"])
        self.assertEqual(
            health["v10_history"]["stale_tickers"], list(HISTORY_TICKERS)
        )

    def test_health_stays_healthy_with_complete_fresh_v10_history(self):
        _seed_history()

        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["v10_history"]["stale"])
        self.assertEqual(health["v10_history"]["stale_tickers"], [])
        for ticker in HISTORY_TICKERS:
            row = health["v10_history"]["tickers"][ticker]
            self.assertFalse(row["stale"])
            self.assertTrue(row["expected_present"])
            self.assertEqual(row["missing_sessions"], 0)

    def test_health_does_not_degrade_when_auto_trading_is_disabled(self):
        self.settings.auto_trading_enabled = False
        self.settings.save(update_fields=["auto_trading_enabled"])

        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        # The readiness is still reported, just not gated on.
        self.assertTrue(health["v10_history"]["stale"])

    def test_health_does_not_degrade_when_strategy_is_v8(self):
        self.settings.strategy = "v8"
        self.settings.save(update_fields=["strategy"])

        health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(health["http_status"], 200)
        self.assertTrue(health["v10_history"]["stale"])

    def test_health_names_only_the_stale_ticker(self):
        _seed_history(skip=("TQQQ",))

        health = check_system_health()

        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["v10_history"]["stale_tickers"], ["TQQQ"])
        self.assertTrue(health["v10_history"]["tickers"]["TQQQ"]["stale"])
        self.assertFalse(health["v10_history"]["tickers"]["QQQ"]["stale"])

    def test_health_payload_exposes_no_prices(self):
        _seed_history()

        health = check_system_health()

        payload = str(health["v10_history"])
        self.assertNotIn("100", payload)
        self.assertNotIn("close", payload)
        self.assertNotIn("adjusted", payload)
