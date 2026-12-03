"""#143: the overnight preflight is read-only and fails closed on gaps."""

import os
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.market_calendar import expected_decision_session


class OvernightPreflightTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.overnight_execution_mode = "off"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Preflight Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])
        self.expected = expected_decision_session()
        self.quotes = {
            ticker: (self.expected, Decimal("100.00"))
            for ticker in ("QQQ", "TQQQ", "QLD", "BIL")
        }

    def _run(self, quotes):
        executor = SimpleNamespace(
            client=SimpleNamespace(get_latest_quote=lambda symbol: {})
        )
        out = StringIO()
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.management.commands.overnight_preflight.expected_decision_session",
                return_value=self.expected,
            ),
            patch(
                "trading.management.commands.overnight_preflight.V10Engine"
            ) as engine_cls,
            patch.dict(os.environ, {"ALPACA_OVERNIGHT_QUOTE_FEED": "overnight"}),
        ):
            engine_cls.return_value.latest_quotes.return_value = quotes
            call_command("overnight_preflight", stdout=out)
        return out.getvalue()

    def test_preflight_passes_with_proven_closes_and_a_quote_feed(self):
        output = self._run(self.quotes)

        self.assertIn("rth_close: all V10 tickers proven", output)
        self.assertIn("quote_feed: two-sided quote provider present", output)
        self.assertIn("session_mode:", output)
        self.assertIn("night_interlock:", output)
        self.assertIn("night orders are LIMIT-only DAY/GTC", output)
        self.assertIn("overnight_window: phase=", output)
        self.assertIn("trading_day=", output)
        self.assertIn("Overnight preflight passed", output)

    def test_preflight_fails_in_paper_mode(self):
        self.settings.execution_mode = "paper"
        self.settings.save(update_fields=["execution_mode"])

        with self.assertRaises(CommandError) as ctx:
            self._run(self.quotes)

        self.assertIn("execution_mode", str(ctx.exception))

    def test_preflight_fails_closed_when_a_proven_close_is_missing(self):
        quotes = dict(self.quotes)
        quotes.pop("BIL")

        with self.assertRaises(CommandError) as ctx:
            self._run(quotes)

        self.assertIn("BIL", str(ctx.exception))

    def test_preflight_rejects_a_stale_verified_close(self):
        quotes = dict(self.quotes)
        quotes["QQQ"] = (self.expected.replace(year=self.expected.year - 1), Decimal("100.00"))

        with self.assertRaises(CommandError) as ctx:
            self._run(quotes)

        self.assertIn("QQQ", str(ctx.exception))

    def test_preflight_rejects_an_unknown_quote_feed(self):
        executor = SimpleNamespace(
            client=SimpleNamespace(get_latest_quote=lambda symbol: {})
        )
        out = StringIO()
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.management.commands.overnight_preflight.expected_decision_session",
                return_value=self.expected,
            ),
            patch(
                "trading.management.commands.overnight_preflight.V10Engine"
            ) as engine_cls,
            patch.dict(os.environ, {"ALPACA_OVERNIGHT_QUOTE_FEED": "mystery"}),
        ):
            engine_cls.return_value.latest_quotes.return_value = self.quotes
            with self.assertRaises(CommandError) as ctx:
                call_command("overnight_preflight", stdout=out)

        self.assertIn("quote_feed", str(ctx.exception))
