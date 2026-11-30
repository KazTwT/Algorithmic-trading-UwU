from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from portfolio.models import Portfolio
from trading.services.snaptrade_client import TradingExecutor


class _Response:
    def __init__(self, body):
        self.body = body


class _DeprecatedGuardAccountInfo:
    """Fail the test if a deprecated SnapTrade endpoint is touched."""

    def get_user_holdings(self, **kwargs):
        raise AssertionError("get_user_holdings is deprecated")

    def get_user_account_details(self, **kwargs):
        raise AssertionError("get_user_account_details is deprecated")

    def get_user_account_orders(self, **kwargs):
        raise AssertionError("get_user_account_orders is deprecated")

    def get_user_account_recent_orders(self, **kwargs):
        raise AssertionError("get_user_account_recent_orders is deprecated")

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response(
            [{"cash": 5000.0, "total": 5000.0, "buying_power": 5000.0}]
        )

    def get_account_details(self, **kwargs):
        return _Response({"balance": {"cash": 5000.0, "total": 5000.0}})

    def get_user_account_orders_v2(self, **kwargs):
        return _Response({"orders": []})


class _DeprecatedGuardSnapTrade:
    def __init__(self):
        self.account_information = _DeprecatedGuardAccountInfo()


class SnapTradeDeprecationTests(TestCase):
    def test_sync_uses_only_supported_account_endpoints(self):
        portfolio = Portfolio.objects.create(
            name="Deprecation Guard Portfolio",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("5000.00"),
            snaptrade_user_id="user-1",
            snaptrade_account_id="acct-1",
            snaptrade_user_secret="secret-1",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _DeprecatedGuardSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            synced = executor.sync_portfolio_positions(portfolio)

        self.assertEqual(synced, [])
        portfolio.refresh_from_db()
        self.assertEqual(portfolio.current_cash, Decimal("5000.00"))

    def test_service_source_does_not_call_deprecated_methods(self):
        source = (
            Path(settings.BASE_DIR)
            / "trading"
            / "services"
            / "snaptrade_client.py"
        ).read_text(encoding="utf-8")
        for name in (
            "get_user_holdings",
            "get_user_account_details",
            "get_user_account_orders",
            "get_user_account_recent_orders",
            "get_user_account_order_detail",
        ):
            self.assertNotIn(f".{name}(", source)
