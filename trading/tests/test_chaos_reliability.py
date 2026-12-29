"""Chaos/reliability swarm: injected broker faults, bad quotes, duplicate orders.

Every test injects a failure the production path can actually see and asserts
the safety property: fail closed, never retry a non-idempotent POST, never
place a duplicate order, never price an order off an unverified quote.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Trade
from trading.models import PriceData, Stock, SystemSettings
from trading.services.alpaca_client import (
    AlpacaAPIError,
    AlpacaClient,
    AlpacaRateLimitError,
    AlpacaUnprocessableError,
)
from trading.services.order_router import _latest_verified_close, get_order_router
from trading.services.risk_manager import RiskViolationError, get_risk_manager


def _client(transport, max_retries=2):
    """An AlpacaClient wired to an offline transport with no backoff sleep."""
    return AlpacaClient(
        api_key="k",
        secret_key="s",
        transport_override=transport,
        max_retries=max_retries,
        backoff_factor=0.0,
    )


class AlpacaTransportChaosTests(TestCase):
    """Injected timeouts, 429s, 5xxs and disconnects through transport_override.

    A POST that times out or 5xx's may already have reached the broker, so it
    must never be retried; idempotent GETs may retry.  A 422 is terminal.
    """

    def test_post_timeout_is_not_retried(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            raise TimeoutError("read timed out")

        with self.assertRaises(AlpacaAPIError):
            _client(transport).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(calls, ["POST"])

    def test_get_timeout_is_retried_then_succeeds(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            if len(calls) == 1:
                raise TimeoutError("read timed out")
            return 200, {"id": "ord-1", "status": "new"}

        result = _client(transport).get_order("ord-1")
        self.assertEqual(result["id"], "ord-1")
        self.assertEqual(calls, ["GET", "GET"])

    def test_post_429_is_retried_then_succeeds(self):
        # A 429 means the request was rejected before processing, so retrying
        # a POST is safe; the retry count stays bounded.
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            if len(calls) == 1:
                return 429, {"message": "rate limited", "retry_after": 0}
            return 200, {"id": "ord-1", "status": "accepted"}

        result = _client(transport).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(result["id"], "ord-1")
        self.assertEqual(calls, ["POST", "POST"])

    def test_post_429_exhausted_raises_rate_limit_error(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            return 429, {"message": "rate limited", "retry_after": 0}

        with self.assertRaises(AlpacaRateLimitError):
            _client(transport, max_retries=2).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(len(calls), 3)

    def test_get_429_is_retried_then_succeeds(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            if len(calls) == 1:
                return 429, {"message": "rate limited", "retry_after": 0}
            return 200, {"id": "ord-1", "status": "new"}

        result = _client(transport).get_order("ord-1")
        self.assertEqual(result["id"], "ord-1")
        self.assertEqual(calls, ["GET", "GET"])

    def test_get_429_exhausted_raises_rate_limit_error(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            return 429, {"message": "rate limited", "retry_after": 0}

        with self.assertRaises(AlpacaRateLimitError):
            _client(transport, max_retries=2).get_order("ord-1")
        self.assertEqual(len(calls), 3)

    def test_get_5xx_is_retried_then_succeeds(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            if len(calls) == 1:
                return 503, {"message": "service unavailable"}
            return 200, {"id": "ord-1", "status": "new"}

        result = _client(transport).get_order("ord-1")
        self.assertEqual(result["id"], "ord-1")
        self.assertEqual(calls, ["GET", "GET"])

    def test_post_5xx_is_not_retried(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            return 503, {"message": "service unavailable"}

        with self.assertRaises(AlpacaAPIError):
            _client(transport).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(calls, ["POST"])

    def test_post_disconnect_is_not_retried(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            raise ConnectionResetError("connection reset by peer")

        with self.assertRaises(AlpacaAPIError):
            _client(transport).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(calls, ["POST"])

    def test_get_disconnect_is_retried_then_succeeds(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            if len(calls) == 1:
                raise ConnectionResetError("connection reset by peer")
            return 200, {"id": "ord-1", "status": "new"}

        result = _client(transport).get_order("ord-1")
        self.assertEqual(result["id"], "ord-1")
        self.assertEqual(calls, ["GET", "GET"])

    def test_422_is_terminal_and_not_retried(self):
        calls = []

        def transport(method, path, headers, payload):
            calls.append(method)
            return 422, {"message": "insufficient buying power", "code": 40310000}

        with self.assertRaises(AlpacaUnprocessableError):
            _client(transport).submit_order("AAPL", qty=1, side="buy")
        self.assertEqual(calls, ["POST"])


class QuoteProvenanceChaosTests(TestCase):
    """Stale, missing and outlier quotes must never price an order."""

    def setUp(self):
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )

    def _bar(self, day, close, *, kind="unknown", minute=None):
        return PriceData.objects.create(
            stock=self.stock,
            date=day,
            open_price=close,
            high=close,
            low=close,
            close=close,
            volume=1000,
            session_kind=kind,
            close_minute_et=minute,
        )

    def test_verified_close_skips_a_night_print(self):
        # 2026-12-04 is a Friday before the 23/5 provenance era; 2026-12-07 is
        # the Monday after it, where an overnight bar is not a daily close.
        self._bar(date(2026, 12, 4), Decimal("100.00"))
        self._bar(
            date(2026, 12, 7),
            Decimal("999.00"),
            kind="overnight",
            minute=960,
        )

        self.assertEqual(_latest_verified_close(self.stock), Decimal("100.00"))

    def test_verified_close_returns_none_when_only_unverified_rows(self):
        self._bar(
            date(2026, 12, 7),
            Decimal("100.00"),
            kind="overnight",
            minute=960,
        )

        self.assertIsNone(_latest_verified_close(self.stock))

    def test_verified_close_skips_zero_and_negative_closes(self):
        self._bar(date(2026, 12, 3), Decimal("0"))
        self._bar(date(2026, 12, 4), Decimal("-5.00"))

        self.assertIsNone(_latest_verified_close(self.stock))

    def test_verified_close_skips_an_off_session_close_minute(self):
        # A bar stamped 15:00 ET is not the 16:00 regular close.
        self._bar(
            date(2026, 12, 7),
            Decimal("100.00"),
            kind="rth",
            minute=900,
        )

        self.assertIsNone(_latest_verified_close(self.stock))

    def test_verified_close_accepts_a_proven_rth_bar(self):
        self._bar(
            date(2026, 12, 7),
            Decimal("101.25"),
            kind="rth",
            minute=960,
        )

        self.assertEqual(_latest_verified_close(self.stock), Decimal("101.25"))


class DuplicateOrderChaosTests(TestCase):
    """A second BUY inside the 60-second window must be blocked, not routed."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Chaos Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.short_selling_enabled = False
        self.settings.kill_switch_active = False
        self.settings.circuit_breaker_triggered = False
        self.settings.save()
        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_setup")
        risk_mgr.reset_circuit_breaker()

    def tearDown(self):
        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_teardown")
        risk_mgr.reset_circuit_breaker()

    def _route(self, **kwargs):
        return get_order_router(self.portfolio).route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("100.00"),
            **kwargs,
        )

    def test_duplicate_buy_within_60s_is_blocked(self):
        self._route()
        with self.assertRaises(RiskViolationError) as ctx:
            self._route()
        self.assertEqual(ctx.exception.risk_code, "DUPLICATE_ORDER")
        self.assertEqual(
            Trade.objects.filter(portfolio=self.portfolio, stock=self.stock).count(),
            1,
        )

    def test_duplicate_buy_after_60s_is_allowed(self):
        first = self._route()
        Trade.objects.filter(pk=first.pk).update(
            created_at=timezone.now() - timedelta(seconds=61)
        )
        second = self._route()
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(
            Trade.objects.filter(portfolio=self.portfolio, stock=self.stock).count(),
            2,
        )


class RebalanceMissingPriceChaosTests(TestCase):
    """A target with no price history is skipped, not priced at zero."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Rebalance Chaos",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NOPRICE",
            name="No Price Corp",
            latest_close_price=None,
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.kill_switch_active = False
        self.settings.circuit_breaker_triggered = False
        self.settings.save()
        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_setup")
        risk_mgr.reset_circuit_breaker()

    def tearDown(self):
        risk_mgr = get_risk_manager()
        risk_mgr.reset_kill_switch(cleared_by="test_teardown")
        risk_mgr.reset_circuit_breaker()

    def test_rebalance_skips_a_ticker_with_no_price_history(self):
        result = get_order_router(self.portfolio).rebalance(
            {self.stock: 10}, portfolio=self.portfolio
        )
        self.assertEqual(result["buys"], [])
        self.assertEqual(result["sells"], [])
        self.assertEqual(
            Trade.objects.filter(portfolio=self.portfolio, stock=self.stock).count(),
            0,
        )
