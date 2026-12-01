"""#54/#55/#56: fractional positions, direct-broker sync, and truncated books."""

import os
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from trading.tests.support import AuthenticatedTestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.alpaca_client import AlpacaExecutionService


class _FakeAlpaca:
    is_paper = True

    def __init__(self, account, positions):
        self.account = account
        self.positions = positions

    def get_account(self):
        return self.account

    def list_positions(self):
        return self.positions


def _position(symbol, qty, price):
    return {
        "symbol": symbol,
        "qty": qty,
        "avg_entry_price": str(price),
        "current_price": str(price),
        "market_value": str(Decimal(qty) * Decimal(str(price))),
        "unrealized_pl": "0.00",
    }


class FractionalPositionSyncTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Fractional Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_fractional_positions_are_preserved_not_rounded(self):
        service = AlpacaExecutionService(
            client=_FakeAlpaca(
                {"cash": "100000.00", "equity": "100200.00"},
                [_position("QQQ", "1.6", "100.00"), _position("SPY", "0.4", "100.00")],
            )
        )

        service.sync_portfolio_positions(self.portfolio)

        qqq = Position.objects.get(
            portfolio=self.portfolio, stock__ticker="QQQ"
        )
        spy = Position.objects.get(
            portfolio=self.portfolio, stock__ticker="SPY"
        )
        self.assertEqual(qqq.quantity, Decimal("1.6"))
        self.assertEqual(spy.quantity, Decimal("0.4"))
        # Not doubled to 2 and not erased to zero.
        self.assertNotEqual(qqq.quantity, Decimal("2"))
        self.assertNotEqual(spy.quantity, Decimal("0"))


class TruncatedBookSyncTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Truncated Book Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )

    def test_empty_positions_with_real_holdings_do_not_zero_the_book(self):
        service = AlpacaExecutionService(
            client=_FakeAlpaca(
                {"cash": "100000.00", "equity": "150000.00"}, []
            )
        )

        service.sync_portfolio_positions(self.portfolio)

        self.portfolio.refresh_from_db()
        self.position.refresh_from_db()
        self.assertEqual(self.position.quantity, Decimal("10"))
        self.assertEqual(self.position.current_value, Decimal("1000.00"))
        self.assertEqual(self.portfolio.sync_status, "PARTIAL")
        self.assertFalse(getattr(self.portfolio, "_broker_sync_ok", False))

    def test_genuinely_flat_account_still_closes_stale_rows(self):
        service = AlpacaExecutionService(
            client=_FakeAlpaca(
                {"cash": "100000.00", "equity": "100000.00"}, []
            )
        )

        service.sync_portfolio_positions(self.portfolio)

        self.portfolio.refresh_from_db()
        self.position.refresh_from_db()
        self.assertEqual(self.position.quantity, Decimal("0"))
        self.assertEqual(self.portfolio.sync_status, "OK")


class _DirectSyncExecutor:
    def sync_portfolio_positions(self, portfolio, user_secret=None):
        portfolio.sync_status = "OK"
        portfolio.last_synced_at = timezone.now()
        portfolio._broker_sync_ok = True
        portfolio.save(update_fields=["sync_status", "last_synced_at"])
        return []


class DirectBrokerSyncEndpointTests(AuthenticatedTestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Alpaca Direct Sync",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_sync_endpoint_accepts_an_alpaca_direct_portfolio(self):
        with patch.dict(
            os.environ,
            {
                "ALPACA_DIRECT_EXECUTION": "1",
                "APCA_API_KEY_ID": "key",
                "APCA_API_SECRET_KEY": "secret",
            },
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=_DirectSyncExecutor(),
        ):
            response = self.client.post(
                reverse("trading:sync_portfolio", args=[self.portfolio.id])
            )

        self.assertEqual(response.status_code, 200, response.content.decode())
        payload = response.json()
        self.assertNotIn("not connected", payload.get("error", "").lower())
        self.assertTrue(payload["success"], payload)
