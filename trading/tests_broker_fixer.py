import decimal
import datetime
from unittest.mock import MagicMock, patch
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.snaptrade_client import (
    TradingExecutor,
    get_trading_executor,
    _UNIVERSAL_SYMBOL_CACHE,
    _UNIVERSAL_SYMBOL_BY_TICKER_CACHE,
)
from trading.services.order_router import OrderRouterService
import snaptrade_client.request_after_hook as rah


@override_settings(
    SNAPTRADE_CLIENT_ID="test-client",
    SNAPTRADE_CLIENT_SECRET="test-secret",
)
class SnapTradeBrokerFixerTests(TestCase):
    def setUp(self):
        _UNIVERSAL_SYMBOL_BY_TICKER_CACHE.clear()
        _UNIVERSAL_SYMBOL_CACHE.clear()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Broker Test Portfolio",
            snaptrade_user_id="usr_test_123",
            snaptrade_account_id="acc_test_456",
            snaptrade_user_secret="sec_test_789",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )

    def tearDown(self):
        _UNIVERSAL_SYMBOL_BY_TICKER_CACHE.clear()
        _UNIVERSAL_SYMBOL_CACHE.clear()
        cache.delete("system_settings_singleton")

    def test_compute_request_signature_monkey_patch_decimal_and_datetime(self):
        """compute_request_signature handles Decimal, datetime, and date without TypeError."""
        body = {
            "price": Decimal("120.50"),
            "units": Decimal("10"),
            "notional_value": Decimal("1205.00"),
            "timestamp": datetime.datetime(2026, 11, 13, 12, 0, 0),
            "date": datetime.date(2026, 11, 13),
            "nested": {
                "stop": Decimal("115.25"),
                "list": [Decimal("1"), Decimal("2.5")],
            },
        }
        # This must execute without raising TypeError: Object of type Decimal is not JSON serializable
        sig = rah.compute_request_signature("/trade/place?query=1", "test_consumer_key", body)
        self.assertIsInstance(sig, str)
        self.assertTrue(len(sig) > 0)

    def test_place_advanced_order_payload_sanitization_and_universal_symbol_id(self):
        """place_advanced_order sanitizes units/price/stop to int/float and attaches universal_symbol_id."""
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        mock_resp = MagicMock()
        mock_resp.body = {"id": "snap_ord_1", "status": "SUBMITTED"}

        mock_ref_resp = MagicMock()
        mock_ref_resp.body = [
            {"id": "universal-nvda-uuid", "symbol": "NVDA", "raw_symbol": "NVDA"}
        ]

        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo, \
             patch.object(executor.snaptrade.reference_data, "get_symbols_by_ticker", return_value=mock_ref_resp) as mock_ref:

            trade = executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="STOP_LIMIT",
                quantity=Decimal("10"),
                price=Decimal("115.50"),
                stop_price=Decimal("110.00"),
                extra_params={
                    "stop_loss": {"stop_price": Decimal("105.00"), "units": Decimal("10")},
                },
            )

            self.assertIsNotNone(trade)
            self.assertEqual(trade.status, "SUBMITTED")

            # Check place_force_order call body
            body = mock_pfo.call_args[1]["body"]
            # universal_symbol_id and symbol are mutually exclusive
            self.assertNotIn("symbol", body)
            self.assertEqual(body["universal_symbol_id"], "universal-nvda-uuid")
            self.assertIn(type(body["units"]), (int, float))
            self.assertEqual(body["units"], 10)
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertIsInstance(body["price"], float)
            self.assertEqual(body["price"], 115.50)
            self.assertIsInstance(body["stop"], float)
            self.assertEqual(body["stop"], 110.00)

            # Check bracket stop_loss leg
            self.assertIn(type(body["stop_loss"]["units"]), (int, float))
            self.assertFalse(isinstance(body["stop_loss"]["units"], Decimal))
            self.assertIsInstance(body["stop_loss"]["stop_price"], float)

            # Verify in-memory cache was populated
            mock_ref.assert_called_once_with(query="NVDA")
            # Calling again should use cache without secondary API call
            cached_id = executor.get_universal_symbol_id("NVDA")
            self.assertEqual(cached_id, "universal-nvda-uuid")
            self.assertEqual(mock_ref.call_count, 1)

    def test_execute_buy_orders_sanitizes_units_and_notional(self):
        """execute_buy_orders uses float notional_value and int units fallback."""
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        mock_resp = MagicMock()
        mock_resp.body = {"id": "snap_buy_1", "status": "SUBMITTED"}

        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo:
            trades = executor.execute_buy_orders(
                portfolio=self.portfolio,
                buy_list=[self.stock],
                total_value=Decimal("500.00"),
            )
            self.assertEqual(len(trades), 1)
            body = mock_pfo.call_args[1]["body"]
            self.assertIsInstance(body["notional_value"], float)
            self.assertEqual(body["notional_value"], 500.00)

    def test_execute_sell_orders_payload_and_universal_symbol_id(self):
        """execute_sell_orders provides universal_symbol_id alongside symbol and int/float units."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=15,
            average_cost=Decimal("100.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("1800.00"),
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        mock_resp = MagicMock()
        mock_resp.body = {"id": "snap_sell_1", "status": "SUBMITTED"}

        mock_ref_resp = MagicMock()
        mock_ref_resp.body = [{"id": "universal-nvda-uuid", "symbol": "NVDA"}]

        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo, \
             patch.object(executor.snaptrade.reference_data, "get_symbols_by_ticker", return_value=mock_ref_resp):

            trades = executor.execute_sell_orders(
                portfolio=self.portfolio,
                sell_list=[self.stock],
            )
            self.assertEqual(len(trades), 1)
            body = mock_pfo.call_args[1]["body"]
            self.assertNotIn("symbol", body)
            self.assertEqual(body["universal_symbol_id"], "universal-nvda-uuid")
            self.assertIn(type(body["units"]), (int, float))
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertEqual(body["units"], 15)

    def test_replace_broker_order_sanitizes_units_stop_price(self):
        """replace_broker_order passes int/float units, price, and stop."""
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        mock_rep = MagicMock()
        mock_rep.body = {"id": "rep_1", "status": "SUBMITTED"}

        with patch.object(executor.snaptrade.trading, "replace_order", return_value=mock_rep) as mock_ro:
            executor.replace_broker_order(
                order_id="ord_test_replace",
                new_quantity=Decimal("20"),
                new_stop_price=Decimal("98.50"),
                new_limit_price=Decimal("125.00"),
                portfolio=self.portfolio,
            )
            kwargs = mock_ro.call_args[1]
            self.assertIn(type(kwargs["units"]), (int, float))
            self.assertFalse(isinstance(kwargs["units"], Decimal))
            self.assertEqual(kwargs["units"], 20)
            self.assertIsInstance(kwargs["stop"], float)
            self.assertEqual(kwargs["stop"], 98.50)
            self.assertIsInstance(kwargs["price"], float)
            self.assertEqual(kwargs["price"], 125.00)

    def test_order_router_handles_broker_error_cleanly(self):
        """route_order records error_message on Trade, marks it REJECTED, and raises to the caller on broker failure."""
        router = OrderRouterService(portfolio=self.portfolio)
        fake_executor = MagicMock()
        fake_executor.place_advanced_order.side_effect = Exception("Alpaca 422: Insufficient Buying Power")

        with patch("trading.services.order_router._get_broker_executor", return_value=fake_executor):
            with self.assertRaises(Exception) as ctx:
                router.route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="LIMIT",
                    quantity=10,
                    price=Decimal("110.00"),
                )

            self.assertIn("Insufficient Buying Power", str(ctx.exception))

            trade = Trade.objects.filter(
                portfolio=self.portfolio, stock=self.stock
            ).latest("created_at")
            self.assertEqual(trade.status, "REJECTED")
            self.assertIn("Insufficient Buying Power", trade.error_message)
            # Ensure bracket tags were NOT appended to error_message on rejected order
            self.assertNotIn("ATTACH_BRACKET", trade.error_message)

            # Ensure only 1 Trade was created in the database for this attempt
            trades_count = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock).count()
            self.assertEqual(trades_count, 1)
