"""#52: batch endpoints must recognise an Alpaca-direct live account."""

import os
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from trading.tests.support import AuthenticatedTestCase as TestCase

from portfolio.models import Portfolio, Trade
from trading.models import PriceData, Stock, SystemSettings, TradingSignal


class _DirectExecutor:
    """Alpaca-direct executor: no SnapTrade batch helper, only place order."""

    def __init__(self):
        self.place_calls = []

    def place_advanced_order(self, **kwargs):
        self.place_calls.append(kwargs)
        return Trade.objects.create(
            portfolio=kwargs["portfolio"],
            stock=kwargs["stock"],
            trade_type=kwargs["action"],
            order_type=kwargs["order_type"],
            quantity=kwargs["quantity"],
            price=kwargs["price"],
            status="SUBMITTED",
            external_order_id=kwargs["client_order_id"],
        )


class AlpacaDirectBatchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Alpaca Direct Live",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            is_active=True,
        )
        PriceData.objects.create(
            stock=self.stock,
            date="2026-11-30",
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            volume=1000,
        )
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
        )

    def test_live_direct_batch_routes_to_broker_not_paper(self):
        executor = _DirectExecutor()
        env = {
            "ALPACA_DIRECT_EXECUTION": "1",
            "APCA_API_KEY_ID": "key",
            "APCA_API_SECRET_KEY": "secret",
        }

        with (
            patch.dict(os.environ, env),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "portfolio.models.Trade.record_filled_trade",
                side_effect=AssertionError("paper ledger must not fill a live desk"),
            ),
        ):
            response = self.client.post(
                reverse("trading:execute_all_signals"),
                {"portfolio_id": self.portfolio.id},
            )

        self.assertEqual(response.status_code, 200, response.content.decode())
        payload = response.json()
        self.assertTrue(payload["success"], payload)
        self.assertEqual(len(executor.place_calls), 1)
        self.assertEqual(executor.place_calls[0]["action"], "BUY")
        self.assertEqual(
            Trade.objects.filter(
                portfolio=self.portfolio, status="SUBMITTED"
            ).count(),
            1,
        )
        self.assertFalse(TradingSignal.objects.filter(pk=self.signal.pk).exists())

    def test_direct_account_requires_both_halves_of_the_key(self):
        from trading.services.order_router import _is_broker_connected

        # Explicitly clear every accepted alias: the harness environment may
        # already export ALPACA_* credentials, and the fallback would otherwise
        # mask the missing half.
        both = {
            "ALPACA_DIRECT_EXECUTION": "1",
            "APCA_API_KEY_ID": "key",
            "APCA_API_SECRET_KEY": "secret",
            "ALPACA_API_KEY": "",
            "ALPACA_SECRET_KEY": "",
        }
        missing_secret = {
            "ALPACA_DIRECT_EXECUTION": "1",
            "APCA_API_KEY_ID": "key",
            "APCA_API_SECRET_KEY": "",
            "ALPACA_API_KEY": "",
            "ALPACA_SECRET_KEY": "",
        }
        with patch.dict(os.environ, both):
            self.assertTrue(_is_broker_connected(self.portfolio))
        with patch.dict(os.environ, missing_secret):
            self.assertFalse(_is_broker_connected(self.portfolio))
