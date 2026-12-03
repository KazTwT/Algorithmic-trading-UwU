"""#211/#212/#213: manual order inputs are validated and errors are sanitized."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio, Trade
from trading.models import PriceData, Stock, SystemSettings, TradingSignal
from trading.services.numeric import (
    parse_finite_decimal,
    parse_positive_finite_decimal,
)
from trading.tests.support import AuthenticatedTestCase


class ManualOrderInputTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = False
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Manual Validation",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        self.stock.latest_close_price = Decimal("100.00")
        PriceData.objects.create(
            stock=self.stock,
            date=date.today(),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date.today(),
            signal_type="BUY",
            target_quantity=1,
            target_value=Decimal("100.00"),
        )

    def _trade(self, **overrides):
        payload = {
            "ticker": "QQQ",
            "trade_type": "BUY",
            "order_type": "MARKET",
            "quantity": "1",
        }
        payload.update(overrides)
        return self.client.post(
            reverse("trading:execute_trade", args=[self.portfolio.id]), payload
        )

    def _signal_trade(self, **overrides):
        payload = {"portfolio_id": self.portfolio.id}
        payload.update(overrides)
        return self.client.post(
            reverse("trading:execute_signal_trade", args=[self.signal.id]),
            payload,
        )


class MalformedDecimalTests(ManualOrderInputTests):
    def test_signal_trade_rejects_garbage_nan_and_infinity_without_500(self):
        for value in ("not-a-number", "NaN", "Infinity", "-Infinity", "-5"):
            with self.subTest(value=value):
                response = self._signal_trade(trade_value=value)

                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()["success"])
                self.assertIn("trade_value", response.json()["error"])
                self.assertEqual(Trade.objects.count(), 0)
                self.assertTrue(
                    TradingSignal.objects.filter(pk=self.signal.pk).exists()
                )

    def test_manual_trade_rejects_non_finite_prices_without_500(self):
        for field, value in (
            ("limit_price", "NaN"),
            ("limit_price", "Infinity"),
            ("stop_price", "garbage"),
            ("trail_percent", "-Infinity"),
            ("trail_percent", "-2"),
        ):
            with self.subTest(field=field, value=value):
                response = self._trade(**{field: value})

                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()["success"])
                self.assertIn(field, response.json()["error"])
                self.assertEqual(Trade.objects.count(), 0)


class OrderErrorSanitizationTests(ManualOrderInputTests):
    def test_manual_trade_does_not_echo_raw_broker_or_db_error(self):
        class _ExplodingRouter:
            def route_order(self, **kwargs):
                raise RuntimeError(
                    "psycopg2.OperationalError: password authentication failed "
                    "for user prod_admin at db-host-secret"
                )

        with patch(
            "trading.services.order_router.get_order_router",
            return_value=_ExplodingRouter(),
        ):
            response = self._trade()

        body = response.content.decode("utf-8")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        for secret in ("prod_admin", "db-host-secret", "psycopg2", "password"):
            self.assertNotIn(secret, body)
        self.assertIn("server log", body)

    def test_signal_trade_does_not_echo_raw_broker_or_db_error(self):
        class _ExplodingRouter:
            def route_order(self, **kwargs):
                raise RuntimeError("db-host-secret user=admin password=hidden")

        with patch(
            "trading.services.order_router.get_order_router",
            return_value=_ExplodingRouter(),
        ):
            response = self._signal_trade()

        body = response.content.decode("utf-8")
        self.assertFalse(response.json()["success"])
        for secret in ("db-host-secret", "user=admin", "password=hidden"):
            self.assertNotIn(secret, body)
        self.assertIn("server log", body)

    def test_known_market_closed_error_keeps_a_safe_useful_message(self):
        class _ClosedRouter:
            def route_order(self, **kwargs):
                raise RuntimeError("market is closed")

        with patch(
            "trading.services.order_router.get_order_router",
            return_value=_ClosedRouter(),
        ):
            response = self._trade()

        self.assertEqual(response.status_code, 400)
        self.assertIn("Market is currently closed", response.json()["error"])


class FiniteDecimalHelperTests(ManualOrderInputTests):
    def test_helper_rejects_garbage_nan_and_infinity(self):
        for value in (None, "", "  ", "abc", "NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value):
                self.assertIsNone(parse_finite_decimal(value))

        self.assertEqual(parse_finite_decimal(" 12.50 "), Decimal("12.50"))
        self.assertIsNone(parse_positive_finite_decimal("0"))
        self.assertIsNone(parse_positive_finite_decimal("-1"))
        self.assertEqual(parse_positive_finite_decimal("1.25"), Decimal("1.25"))

    def test_settings_ignore_non_finite_numbers(self):
        before = SystemSettings.objects.get(pk=self.settings.pk)

        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "format": "json",
                "stop_loss_pct": "NaN",
                "profit_target_pct": "Infinity",
                "trailing_stop_pct": "garbage",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        after = SystemSettings.objects.get(pk=self.settings.pk)
        self.assertEqual(after.stop_loss_pct, before.stop_loss_pct)
        self.assertEqual(after.profit_target_pct, before.profit_target_pct)
        self.assertEqual(after.trailing_stop_pct, before.trailing_stop_pct)

    def test_portfolio_creation_never_stores_non_finite_cash(self):
        for value in ("Infinity", "NaN", "garbage"):
            with self.subTest(value=value):
                response = self.client.post(
                    reverse("trading:create_portfolio"),
                    {
                        "name": f"Bad Cash {value}",
                        "account_type": "simulated",
                        "initial_cash": value,
                    },
                )
                self.assertIn(response.status_code, (200, 302))

        for portfolio in Portfolio.objects.filter(name__startswith="Bad Cash"):
            self.assertTrue(portfolio.initial_cash.is_finite())
            self.assertEqual(portfolio.initial_cash, Decimal("100000.00"))
