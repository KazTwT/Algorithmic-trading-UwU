"""
Regression Test Suite for SnapTrade Serialization, Order Sanitization, and Notification Cleanliness.

Verifies:
1. snaptrade_client.request_after_hook.compute_request_signature handles Decimal, float, int,
   datetime, and date objects without raising "TypeError: Object of type Decimal is not JSON serializable".
2. TradingExecutor order submission functions (place_advanced_order, execute_buy_orders,
   execute_sell_orders, replace_broker_order) accept Decimal quantities and sanitize them properly to
   float/int for the broker API.
3. notification_service.py outputs clean strings ("$229.44 • 9m ago"), resolves UUID tickers to clean
   symbols, ensures order_value is never 0.00 for valid trades, and includes error_message.
"""

from decimal import Decimal
from datetime import datetime, date, timedelta
import json
import re
from unittest.mock import patch, MagicMock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.services.snaptrade_client import (
    TradingExecutor,
    get_trading_executor,
    _UNIVERSAL_SYMBOL_CACHE,
)
from trading.services.notification_service import (
    get_notification_publisher,
    _resolve_clean_ticker_and_name,
)
import trading.tests.support  # noqa: F401  (installs the suite-wide isolation hook)
import snaptrade_client.request_after_hook as rah
from snaptrade_client import schemas


class SnapTradeRequestSignatureSerializationTests(TestCase):
    """Verifies that compute_request_signature serializes Decimals, datetimes, dates, and nested types."""

    def test_compute_request_signature_handles_decimal(self):
        """Decimal values in request body must be serialized without TypeError."""
        body = {
            "account_id": "test-account-id",
            "symbol": "AAPL",
            "units": Decimal("10.5"),
            "price": Decimal("229.44"),
            "stop": Decimal("220.00"),
            "notional_value": Decimal("1500.50"),
        }
        # Must execute cleanly without raising TypeError: Object of type Decimal is not JSON serializable
        sig = rah.compute_request_signature(
            path="/accounts/test-acc/orders?user_id=usr_123",
            consumer_key="test_consumer_key",
            body=body,
        )
        self.assertIsInstance(sig, str)
        self.assertGreater(len(sig), 0)

    def test_compute_request_signature_handles_datetime_and_date(self):
        """datetime and date objects in request body must be serialized cleanly."""
        body = {
            "timestamp": datetime(2026, 11, 13, 12, 30, 0),
            "date": date(2026, 11, 13),
            "units": Decimal("5"),
            "name": "ORDER_EXECUTION",
        }
        sig = rah.compute_request_signature(
            path="/orders/status?user_id=usr_123",
            consumer_key="test_consumer_key",
            body=body,
        )
        self.assertIsInstance(sig, str)
        self.assertGreater(len(sig), 0)

    def test_compute_request_signature_handles_nested_structures(self):
        """Nested dictionaries and lists containing Decimals and datetimes must serialize."""
        body = {
            "order_legs": [
                {"leg_id": 1, "units": Decimal("25"), "price": Decimal("135.50")},
                {"leg_id": 2, "units": Decimal("12.5"), "price": Decimal("140.00")},
            ],
            "metadata": {
                "stop_loss": {"price": Decimal("125.00"), "active": True},
                "submitted_at": datetime(2026, 11, 13, 10, 0, 0),
            },
            "ratio": Decimal("0.75"),
            "integers": [1, 2, 3],
            "floats": [1.1, 2.2, 3.3],
        }
        sig = rah.compute_request_signature(
            path="/orders/bracket?user_id=usr_123",
            consumer_key="test_consumer_key",
            body=body,
        )
        self.assertIsInstance(sig, str)
        self.assertGreater(len(sig), 0)

    def test_compute_request_signature_empty_or_unset(self):
        """Unset or empty bodies must compute signatures matching original SDK behavior."""
        sig_empty = rah.compute_request_signature(
            path="/accounts?user_id=usr_123",
            consumer_key="test_consumer_key",
            body={},
        )
        self.assertIsInstance(sig_empty, str)
        self.assertGreater(len(sig_empty), 0)

        sig_unset = rah.compute_request_signature(
            path="/accounts?user_id=usr_123",
            consumer_key="test_consumer_key",
            body=schemas.unset,
        )
        self.assertIsInstance(sig_unset, str)
        self.assertGreater(len(sig_unset), 0)
        self.assertEqual(sig_empty, sig_unset)


@override_settings(
    SNAPTRADE_CLIENT_ID="test-client",
    SNAPTRADE_CLIENT_SECRET="test-secret",
)
class TradingExecutorOrderSanitizationTests(TestCase):
    """Verifies that TradingExecutor order submission functions sanitize Decimals to int/float."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Broker Execution Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            snaptrade_user_id="snap_usr_test",
            snaptrade_account_id="snap_acc_test",
            snaptrade_user_secret="snap_sec_test",
            is_active=True,
        )
        self.stock_aapl = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("229.44"),
            is_active=True,
        )
        self.stock_nvda = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("130.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.short_selling_enabled = True
        self.settings.save()

        self.executor = TradingExecutor.__new__(TradingExecutor)
        self.executor.snaptrade = MagicMock()

    def tearDown(self):
        cache.delete("system_settings_singleton")

    def test_place_advanced_order_sanitizes_decimal_quantities_and_prices(self):
        """place_advanced_order must convert Decimal units, prices, stops to float/int."""
        mock_response = MagicMock()
        mock_response.body = {
            "id": "SNAP-ORD-101",
            "brokerage_order_id": "ALPACA-ORD-101",
            "status": "ACCEPTED",
            "units": 10,
            "price": 229.44,
        }
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        # Mock reference_data symbol lookup
        sym_match = MagicMock()
        sym_match.id = "univ-uuid-aapl"
        sym_match.symbol = "AAPL"
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.return_value = [sym_match]

        trade = self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            order_type="LIMIT",
            quantity=Decimal("10"),
            price=Decimal("229.44"),
            stop_price=Decimal("220.00"),
            notional_value=Decimal("2294.40"),
            extra_params={"stop_loss": {"units": Decimal("10"), "stop": Decimal("220.00")}},
        )

        self.assertIsNotNone(trade)
        self.executor.snaptrade.trading.place_force_order.assert_called_once()
        call_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)

        # Units must be int or float, NEVER Decimal
        self.assertFalse(isinstance(body.get("units"), Decimal), "units in body must not be Decimal")
        self.assertIn(type(body.get("units")), (int, float))
        self.assertEqual(body.get("units"), 10)

        # Price and stop must be float, NEVER Decimal
        if "price" in body:
            self.assertFalse(isinstance(body.get("price"), Decimal), "price in body must not be Decimal")
            self.assertIsInstance(body.get("price"), float)
            self.assertAlmostEqual(body.get("price"), 229.44)

        if "stop" in body:
            self.assertFalse(isinstance(body.get("stop"), Decimal), "stop in body must not be Decimal")
            self.assertIsInstance(body.get("stop"), float)

        # Nested extra_params (stop_loss) units must be sanitized
        if "stop_loss" in body and isinstance(body["stop_loss"], dict):
            sl_units = body["stop_loss"].get("units")
            self.assertFalse(isinstance(sl_units, Decimal), "stop_loss units must not be Decimal")

        # Must verify that request signature can be computed without error on this body
        sig = rah.compute_request_signature(
            path="/trade/place?user_id=snap_usr_test",
            consumer_key="test_key",
            body=body,
        )
        self.assertIsInstance(sig, str)

    def test_place_advanced_order_prefers_symbol_and_caches_universal_symbol_fallback(self):
        """Orders send the brokerage symbol first; the universal_symbol_id fallback is resolved once and cached."""
        mock_response = MagicMock()
        mock_response.body = {"id": "SNAP-ORD-102", "status": "ACCEPTED"}
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        # Setup mock reference_data
        sym_match = MagicMock()
        sym_match.id = "univ-uuid-nvda"
        sym_match.symbol = "NVDA"
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.return_value = [sym_match]

        # Happy path: brokerage symbol, no reference-data lookup.
        self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=Decimal("5"),
        )
        call_kwargs1 = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body1 = call_kwargs1.get("body", call_kwargs1)
        self.assertEqual(body1.get("symbol"), "NVDA")
        self.assertIsNone(body1.get("universal_symbol_id"))
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.assert_not_called()

        # Symbol rejected with 404 code 1011: retry with the resolved universal_symbol_id.
        not_found = Exception(
            "(404) - Not Found - body: {'detail': 'Trading instrument for NVDA not found', "
            "'status_code': 404, 'code': '1011'}"
        )
        self.executor.snaptrade.trading.place_force_order.side_effect = [not_found, mock_response]
        self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=Decimal("3"),
        )
        retry_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        retry_body = retry_kwargs.get("body", retry_kwargs)
        self.assertEqual(retry_body.get("universal_symbol_id"), "univ-uuid-nvda")
        self.assertIsNone(retry_body.get("symbol"))
        self.assertEqual(self.executor.snaptrade.reference_data.get_symbols_by_ticker.call_count, 1)

        # The resolved id is cached: a second lookup does not hit reference_data again.
        self.assertEqual(self.executor.get_universal_symbol_id("NVDA"), "univ-uuid-nvda")
        self.assertEqual(self.executor.snaptrade.reference_data.get_symbols_by_ticker.call_count, 1)

    def test_execute_buy_orders_sanitizes_decimal_quantities(self):
        """execute_buy_orders must sanitize computed values (notional/units) to int/float for SnapTrade payload."""
        mock_response = MagicMock()
        mock_response.body = {
            "id": "SNAP-ORD-103",
            "brokerage_order_id": "ALPACA-ORD-103",
            "status": "ACCEPTED",
            "units": 10,
        }
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        trades = self.executor.execute_buy_orders(
            portfolio=self.portfolio,
            buy_list=[self.stock_aapl],
            total_value=Decimal("2294.40"),
            user_secret="test_secret",
        )
        self.assertEqual(len(trades), 1)
        call_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)

        if "notional_value" in body and body["notional_value"] is not None:
            self.assertFalse(isinstance(body["notional_value"], Decimal), "notional_value must not be Decimal")
            self.assertIn(type(body["notional_value"]), (int, float))
        if "units" in body and body["units"] is not None:
            self.assertFalse(isinstance(body["units"], Decimal), "units must not be Decimal in buy payload")
            self.assertIn(type(body["units"]), (int, float))

    def test_execute_sell_orders_sanitizes_decimal_quantities_and_sends_symbol(self):
        """execute_sell_orders must pass float/int units and the brokerage symbol."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=Decimal("15"),
            average_cost=Decimal("120.00"),
            current_price=Decimal("130.00"),
        )

        mock_response = MagicMock()
        mock_response.body = {
            "id": "SNAP-ORD-104",
            "brokerage_order_id": "ALPACA-ORD-104",
            "status": "ACCEPTED",
            "units": 15,
        }
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        sym_match = MagicMock()
        sym_match.id = "univ-uuid-nvda"
        sym_match.symbol = "NVDA"
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.return_value = [sym_match]

        trades = self.executor.execute_sell_orders(
            portfolio=self.portfolio,
            sell_list=[self.stock_nvda],
            user_secret="test_secret",
        )
        self.assertEqual(len(trades), 1)
        call_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)

        units_val = body.get("units") if "units" in body else call_kwargs.get("units")
        self.assertIsNotNone(units_val)
        self.assertFalse(isinstance(units_val, Decimal), "units must not be Decimal in sell payload")
        self.assertIn(type(units_val), (int, float))
        self.assertEqual(units_val, 15)

        self.assertEqual(body.get("symbol"), "NVDA")
        self.assertIsNone(body.get("universal_symbol_id"))

    def test_replace_broker_order_sanitizes_decimals(self):
        """replace_broker_order must convert Decimal units, price, and stop to int/float."""
        mock_response = MagicMock()
        mock_response.body = {"id": "SNAP-ORD-REP", "status": "REPLACED"}
        self.executor.snaptrade.trading.replace_order.return_value = mock_response
        self.executor.snaptrade.trading.replace_brokerage_order.return_value = mock_response

        res = self.executor.replace_broker_order(
            order_id="ALPACA-ORD-105",
            new_quantity=Decimal("12"),
            new_limit_price=Decimal("132.50"),
            new_stop_price=Decimal("128.00"),
            portfolio=self.portfolio,
        )
        self.assertIsNotNone(res)
        called_mock = (
            self.executor.snaptrade.trading.replace_order
            if self.executor.snaptrade.trading.replace_order.called
            else self.executor.snaptrade.trading.replace_brokerage_order
        )
        call_kwargs = called_mock.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)

        if "units" in body:
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertIn(type(body["units"]), (int, float))
            self.assertEqual(body["units"], 12)
        if "price" in body:
            self.assertFalse(isinstance(body["price"], Decimal))
            self.assertIsInstance(body["price"], float)
        if "stop" in body:
            self.assertFalse(isinstance(body["stop"], Decimal))
            self.assertIsInstance(body["stop"], float)

    def test_place_advanced_order_units_float_and_uuid_client_order_id(self):
        """place_advanced_order must enforce float units and valid UUID client_order_id for SnapTrade SDK schema."""
        import uuid
        from snaptrade_client.model.manual_trade_form_with_options import ManualTradeFormWithOptions

        mock_response = MagicMock()
        mock_response.body = {
            "id": "SNAP-ORD-UUID",
            "brokerage_order_id": "ALPACA-ORD-UUID",
            "status": "ACCEPTED",
            "units": 37.0,
        }
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        # Pass non-UUID tracking string as client_order_id and integer 37 as quantity
        raw_tracking_id = "sor_2_ABBV_77be017282e0"
        trade = self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="SELL",
            order_type="MARKET",
            quantity=37,
            client_order_id=raw_tracking_id,
        )
        self.assertIsNotNone(trade)
        call_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)

        # 1. Units MUST be float (SnapTrade rejects int(37) with SchemaValidationError)
        self.assertIsInstance(body["units"], float)
        self.assertEqual(body["units"], 37.0)

        # 2. client_order_id MUST be a valid RFC 4122 UUID string
        parsed_uuid = uuid.UUID(body["client_order_id"])
        self.assertEqual(str(parsed_uuid), body["client_order_id"])

        # 3. Must satisfy ManualTradeFormWithOptions schema validation without raising SchemaValidationError
        validated_form = ManualTradeFormWithOptions(
            account_id=str(uuid.uuid4()),
            action="SELL",
            order_type="Market",
            time_in_force="Day",
            universal_symbol_id=str(uuid.uuid4()),
            units=body["units"],
            client_order_id=body["client_order_id"],
        )
        self.assertIsNotNone(validated_form)

    def test_symbol_and_universal_symbol_id_mutual_exclusivity(self):
        """SnapTrade API mandates that symbol and universal_symbol_id are mutually exclusive (one non-null, one null)."""
        mock_response = MagicMock()
        mock_response.body = {"id": "SNAP-ORD-EXCL", "status": "ACCEPTED"}
        self.executor.snaptrade.trading.place_force_order.return_value = mock_response

        # Setup mock reference_data resolving NVDA
        sym_match = MagicMock()
        sym_match.id = "univ-uuid-nvda"
        sym_match.symbol = "NVDA"
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.return_value = [sym_match]

        # 1. Symbol-first: symbol is set, universal_symbol_id is None
        self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=2,
        )
        call_kwargs = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body = call_kwargs.get("body", call_kwargs)
        self.assertEqual(body.get("symbol"), "NVDA")
        self.assertIsNone(body.get("universal_symbol_id"), "When symbol is set, universal_symbol_id must be null")

        # 2. Symbol rejected (404 code 1011): the retry sets universal_symbol_id and drops symbol
        not_found = Exception(
            "(404) - Not Found - body: {'detail': 'Trading instrument for NVDA not found', "
            "'status_code': 404, 'code': '1011'}"
        )
        self.executor.snaptrade.trading.place_force_order.side_effect = [not_found, mock_response]
        self.executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=2,
        )
        call_kwargs2 = self.executor.snaptrade.trading.place_force_order.call_args.kwargs
        body2 = call_kwargs2.get("body", call_kwargs2)
        self.assertEqual(body2.get("universal_symbol_id"), "univ-uuid-nvda")
        self.assertIsNone(body2.get("symbol"), "When universal_symbol_id is set, symbol must be null")

        # 3. Unknown ticker with no universal_symbol_id fallback: the rejection surfaces
        stock_unknown = Stock.objects.create(ticker="UNKNOWN_TICKER", name="Unknown Inc.", latest_close_price=Decimal("50.00"), is_active=True)
        self.executor.snaptrade.reference_data.get_symbols_by_ticker.return_value = []
        self.executor.snaptrade.trading.place_force_order.side_effect = [not_found]
        with self.assertRaises(Exception):
            self.executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=stock_unknown,
                action="BUY",
                order_type="MARKET",
                quantity=2,
            )


class NotificationServiceCleanFormattingTests(TestCase):
    """Verifies notification_service string formatting, UUID cleanup, and error visibility."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Notification Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.publisher = get_notification_publisher()
        self.publisher.reset()

    def test_get_recent_trades_includes_error_message(self):
        """Trade payloads must include error_message field for full operator visibility."""
        stock = Stock.objects.create(
            ticker="MSFT",
            name="Microsoft Corp",
            latest_close_price=Decimal("415.00"),
            is_active=True,
        )
        # 1. Trade with error message
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("415.00"),
            status="FAILED",
            error_message="422 Client Error: insufficient buying power",
        )
        # 2. Trade without error message
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=5,
            price=Decimal("415.00"),
            status="FILLED",
            error_message="",
        )

        resp = self.publisher.get_recent_trades(limit=10)
        self.assertTrue(resp.get("success"))
        trades = resp.get("trades", [])
        self.assertGreaterEqual(len(trades), 2)

        failed_trade = next((t for t in trades if t["status"] == "FAILED"), None)
        filled_trade = next((t for t in trades if t["status"] == "FILLED"), None)

        self.assertIsNotNone(failed_trade)
        self.assertIn("error_message", failed_trade)
        self.assertEqual(failed_trade["error_message"], "422 Client Error: insufficient buying power")

        self.assertIsNotNone(filled_trade)
        self.assertIn("error_message", filled_trade)
        self.assertEqual(filled_trade["error_message"], "")

    def test_get_recent_trades_clean_time_ago_formatting(self):
        """time_ago should be cleanly formatted (e.g. '9m ago', '2m ago', 'just now') without string mashing."""
        stock = Stock.objects.create(
            ticker="GOOGL",
            name="Alphabet Inc.",
            latest_close_price=Decimal("175.00"),
            is_active=True,
        )
        t_recent = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("175.00"),
            status="FILLED",
        )
        # Manually adjust created_at to 9 minutes ago
        Trade.objects.filter(id=t_recent.id).update(created_at=timezone.now() - timedelta(minutes=9))

        resp = self.publisher.get_recent_trades(limit=5)
        trades = resp.get("trades", [])
        self.assertTrue(trades)
        item = trades[-1]

        # Verify time_ago is a clean string with "ago" or "just now"
        self.assertIn("time_ago", item)
        time_ago_str = item["time_ago"]
        self.assertTrue(
            "ago" in time_ago_str or "now" in time_ago_str.lower(),
            f"Unexpected time_ago value: {time_ago_str}",
        )
        # Verify rendered string cleanly matches '$229.44 • 9m ago' pattern
        rendered_str = f"${item['price']:.2f} • {time_ago_str}"
        self.assertRegex(rendered_str, r"^\$\d+\.\d{2} • (\d+[smhd]\s+ago|just now)$")

    def test_order_value_never_zero_for_valid_trades(self):
        """When order_value is 0 or None, it must be computed as quantity * price."""
        stock = Stock.objects.create(
            ticker="AMZN",
            name="Amazon.com Inc.",
            latest_close_price=Decimal("185.00"),
            is_active=True,
        )
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("185.00"),
            order_value=Decimal("0.00"),
            status="FILLED",
        )

        resp = self.publisher.get_recent_trades(limit=5)
        trades = resp.get("trades", [])
        self.assertTrue(trades)
        item = trades[-1]

        self.assertGreater(item.get("order_value", 0), 0)
        self.assertAlmostEqual(item["order_value"], 1850.00)

    def test_resolve_clean_ticker_and_name_uuid_cleaning(self):
        """_resolve_clean_ticker_and_name must sanitize UUID tickers to real stock symbols."""
        uuid_ticker = "12345678-1234-1234-1234-123456789abc"
        _UNIVERSAL_SYMBOL_CACHE[uuid_ticker.lower()] = ("TSLA", "Tesla Inc.")

        # From cache
        sym, name = _resolve_clean_ticker_and_name(raw_ticker=uuid_ticker)
        self.assertEqual(sym, "TSLA")
        self.assertEqual(name, "Tesla Inc.")

        # Stock object with UUID ticker but real stock name
        uuid_stock = Stock.objects.create(
            ticker="87654321-4321-4321-4321-cba987654321",
            name="SPY",
            latest_close_price=Decimal("580.00"),
            is_active=True,
        )
        sym2, name2 = _resolve_clean_ticker_and_name(stock=uuid_stock)
        self.assertEqual(sym2, "SPY")

        # Fallback when ticker is genuine
        clean_stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("490.00"),
            is_active=True,
        )
        sym3, name3 = _resolve_clean_ticker_and_name(stock=clean_stock)
        self.assertEqual(sym3, "QQQ")
        self.assertEqual(name3, "Invesco QQQ Trust")
