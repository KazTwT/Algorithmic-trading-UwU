"""Broker backend flag, DB fail-fast, RTH pinning and thin-session guards."""

import json
import os
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services.market_calendar import is_trading_day
from trading.services.massive_client import MassiveAPIClient
from trading.services.order_router import (
    _get_broker_executor,
    _is_broker_connected,
    get_order_router,
)
from trading.services.risk_manager import RiskViolationError
from trading.services.v10_history import completed_sessions_only

ET = dt_timezone(timedelta(hours=-5))


class SessionModeConfigTests(TestCase):
    def test_trading_session_mode_is_defined_and_valid(self):
        self.assertIn(
            settings.TRADING_SESSION_MODE,
            ("regular", "extended", "twenty_three_hour"),
        )


class AlpacaDirectEnvTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Direct Env Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.broker_backend = ""
        self.settings.save()

    def test_uppercase_env_flag_still_selects_alpaca_direct(self):
        env = {
            "ALPACA_DIRECT_EXECUTION": "TRUE",
            "APCA_API_KEY_ID": "test-key",
            "APCA_API_SECRET_KEY": "test-secret",
        }
        with patch.dict(os.environ, env, clear=False):
            self.assertTrue(_is_broker_connected(self.portfolio))
            with patch(
                "trading.services.alpaca_client.get_alpaca_execution_service",
                return_value="alpaca-direct",
            ):
                self.assertEqual(_get_broker_executor(self.portfolio), "alpaca-direct")

    def test_key_without_secret_is_not_connected(self):
        env = {
            "ALPACA_DIRECT_EXECUTION": "true",
            "APCA_API_KEY_ID": "test-key",
            "APCA_API_SECRET_KEY": "",
            "ALPACA_API_KEY": "",
            "ALPACA_SECRET_KEY": "",
        }
        with patch.dict(os.environ, env, clear=False):
            self.assertFalse(_is_broker_connected(self.portfolio))


class DatabaseFailFastTests(TestCase):
    def test_unreachable_postgres_is_not_silently_replaced_by_sqlite(self):
        from momentum_trader.settings import _database_backend

        unreachable = "postgres://user:pass@127.0.0.1:1/quanttrader"
        self.assertEqual(_database_backend(unreachable, False), "postgresql")
        # A broken URL never falls back to SQLite unless the operator opts in.
        self.assertEqual(_database_backend(unreachable, True), "sqlite3")
        self.assertEqual(_database_backend("", False), "sqlite3")


class RthBarPinningTests(TestCase):
    def test_weekend_and_holiday_bars_are_rejected(self):
        saturday = date(2026, 11, 28)
        holiday = date(2026, 12, 25)
        self.assertFalse(is_trading_day(saturday))
        self.assertFalse(is_trading_day(holiday))
        bars = [
            (saturday, 100.0, 101.0, 99.0, 100.0, 1000, 100.0),
            (holiday, 100.0, 101.0, 99.0, 100.0, 1000, 100.0),
        ]
        with patch(
            "trading.services.v10_history.get_eastern_time",
            return_value=datetime(2026, 12, 28, 10, 0, tzinfo=ET),
        ):
            self.assertEqual(completed_sessions_only(bars), [])

    def test_overnight_timestamp_is_pinned_to_the_et_session_date(self):
        # 02:00 UTC on Dec 1 is 21:00 ET on Nov 30.  The UTC date must not
        # create a phantom Dec-1 session.
        stamp = int(datetime(2026, 12, 1, 2, 0, tzinfo=dt_timezone.utc).timestamp())
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [stamp],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0],
                                    "high": [101.0],
                                    "low": [99.0],
                                    "close": [100.0],
                                    "volume": [1000],
                                }
                            ],
                            "adjclose": [{"adjclose": [100.0]}],
                        },
                    }
                ]
            }
        }

        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        client = MassiveAPIClient.__new__(MassiveAPIClient)
        with (
            patch("urllib.request.urlopen", return_value=_Response()),
            patch(
                "trading.services.v10_history.get_eastern_time",
                return_value=datetime(2026, 12, 1, 10, 0, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-10"
            )

        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["date"], date(2026, 11, 30))


class TargetPortfolioResolutionTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save(update_fields=["execution_mode"])

    def test_configured_alpaca_direct_target_is_not_replaced_by_snaptrade(self):
        from trading.services.autotrader import resolve_target_portfolio

        alpaca = Portfolio.objects.create(
            name="Configured Alpaca Direct",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        Portfolio.objects.create(
            name="Stray SnapTrade",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-user",
            snaptrade_account_id="snap-account",
            snaptrade_user_secret="snap-secret",
            is_active=True,
        )
        self.settings.target_portfolio = alpaca
        self.settings.save(update_fields=["target_portfolio"])

        with patch.dict(
            os.environ,
            {
                "ALPACA_DIRECT_EXECUTION": "1",
                "APCA_API_KEY_ID": "key",
                "APCA_API_SECRET_KEY": "secret",
            },
        ):
            resolved = resolve_target_portfolio(SystemSettings.get_settings())

        self.assertEqual(resolved.pk, alpaca.pk)

@override_settings(TRADING_SESSION_MODE="twenty_three_hour")
class ThinSessionOrderGuardTests(TestCase):
    def setUp(self):
        # Pin the clock to the thin session; the guard must not depend on the
        # wall-clock time at which the suite happens to run.
        self._clock = patch(
            "trading.services.market_calendar.is_market_open",
            return_value=False,
        )
        self._clock.start()
        self.addCleanup(self._clock.stop)
        self.portfolio = Portfolio.objects.create(
            name="Thin Session Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.router = get_order_router(self.portfolio)

    def test_market_order_is_rejected(self):
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("100.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "THIN_SESSION_MARKET_ORDER")

    def test_day_order_is_rejected(self):
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=1,
                price=Decimal("100.00"),
                limit_price=Decimal("100.00"),
                time_in_force="DAY",
            )
        self.assertEqual(ctx.exception.risk_code, "THIN_SESSION_DAY_ORDER")

    def test_wide_overnight_spread_is_rejected(self):
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=1,
                price=Decimal("100.00"),
                limit_price=Decimal("100.00"),
                time_in_force="GTC",
                ask_price=Decimal("102.00"),
                bid_price=Decimal("98.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "THIN_SESSION_WIDE_SPREAD")

    def test_market_order_is_allowed_at_the_regular_open(self):
        """#61: 23/5 mode must not forbid the next-open V10 rotation."""
        with patch(
            "trading.services.market_calendar.is_market_open",
            return_value=True,
        ):
            trade = self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("100.00"),
            )
        self.assertIsNotNone(trade)

    def test_overnight_order_without_any_reference_is_rejected(self):
        """#62: no quote and no close means the liquidity guard cannot run."""
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=1,
                price=Decimal("100.00"),
                limit_price=Decimal("100.00"),
                time_in_force="GTC",
            )
        self.assertEqual(ctx.exception.risk_code, "THIN_SESSION_NO_QUOTE")

    def test_overnight_limit_far_from_last_close_is_rejected(self):
        self.stock._cached_latest_close = Decimal("100.00")
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=1,
                price=Decimal("130.00"),
                limit_price=Decimal("130.00"),
                time_in_force="GTC",
            )
        self.assertEqual(ctx.exception.risk_code, "THIN_SESSION_WIDE_SPREAD")

    def test_overnight_limit_near_last_close_is_allowed(self):
        self.stock._cached_latest_close = Decimal("100.00")
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.50"),
            limit_price=Decimal("100.50"),
            time_in_force="GTC",
        )
        self.assertIsNotNone(trade)

    def test_tight_gtc_limit_is_allowed(self):
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            time_in_force="GTC",
            ask_price=Decimal("100.20"),
            bid_price=Decimal("99.90"),
        )
        self.assertIsNotNone(trade)
