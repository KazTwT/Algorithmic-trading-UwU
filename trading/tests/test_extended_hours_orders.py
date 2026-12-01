"""#99: overnight/extended orders must carry extended_hours=true."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services.alpaca_client import AlpacaClient, AlpacaExecutionService
from trading.services.order_router import get_order_router


class _CapturingExecutor:
    def __init__(self):
        self.calls = []

    def place_advanced_order(self, **kwargs):
        self.calls.append(kwargs)
        from portfolio.models import Trade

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

    def update_trade_status(self, trade):
        return False


class RouterExtendedHoursFlagTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Extended Hours Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.save()

    def _route(self, executor, order_type="LIMIT", **overrides):
        params = {
            "quantity": 1,
            "price": Decimal("100.00"),
            "limit_price": Decimal("100.00"),
            "time_in_force": "GTC",
            "ask_price": Decimal("100.10"),
            "bid_price": Decimal("99.90"),
        }
        params.update(overrides)
        router = get_order_router(self.portfolio)
        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ), patch(
            "trading.services.market_calendar.is_market_open",
            return_value=False,
        ):
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type=order_type,
                **params,
            )

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_overnight_limit_sets_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(executor)
        self.assertTrue(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_overnight_stop_does_not_set_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(executor, order_type="STOP", stop_price=Decimal("100.00"))
        self.assertFalse(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_overnight_stop_limit_does_not_set_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(
            executor,
            order_type="STOP_LIMIT",
            stop_price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
        )
        self.assertFalse(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_overnight_trailing_stop_does_not_set_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(
            executor,
            order_type="TRAILING_STOP",
            trail_percent=Decimal("2.00"),
        )
        self.assertFalse(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_overnight_bracket_parent_does_not_set_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(
            executor,
            extra_params={
                "order_class": "bracket",
                "take_profit": {"limit_price": "110.00"},
                "stop_loss": {"stop_price": "90.00"},
            },
        )
        self.assertFalse(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="twenty_three_hour")
    def test_explicit_flag_cannot_extend_unsupported_stop(self):
        executor = _CapturingExecutor()
        self._route(
            executor,
            order_type="STOP",
            stop_price=Decimal("100.00"),
            extended_hours=True,
        )
        self.assertFalse(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="extended")
    def test_extended_session_limit_sets_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(executor)
        self.assertTrue(executor.calls[0]["extended_hours"])

    @override_settings(TRADING_SESSION_MODE="regular")
    def test_regular_limit_does_not_set_extended_hours(self):
        executor = _CapturingExecutor()
        self._route(executor)
        self.assertFalse(executor.calls[0]["extended_hours"])


class AlpacaExtendedHoursPayloadTests(TestCase):
    def test_service_forwards_the_flag_to_alpaca(self):
        captured = {}

        class _Client:
            def submit_order(self, **kwargs):
                captured.update(kwargs)
                return {"id": "ord-1", "status": "accepted"}

        portfolio = Portfolio.objects.create(
            name="Alpaca Extended",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        service = AlpacaExecutionService(client=_Client())
        service.place_advanced_order(
            portfolio=portfolio,
            stock=stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            time_in_force="GTC",
            extended_hours=True,
        )

        self.assertTrue(captured["extended_hours"])

    def test_client_serializes_the_flag_into_the_rest_payload(self):
        captured = {}

        def _transport(method, path, headers, payload):
            captured.update(payload)
            return 200, {"id": "ord-payload", "status": "accepted"}

        client = AlpacaClient(
            api_key="key",
            secret_key="secret",
            transport_override=_transport,
        )
        client.submit_order(
            symbol="QQQ",
            qty=1,
            side="buy",
            type="limit",
            time_in_force="gtc",
            limit_price=Decimal("100.00"),
            extended_hours=True,
        )

        self.assertIs(captured["extended_hours"], True)

    def test_service_reads_the_flag_from_extra_params(self):
        captured = {}

        class _Client:
            def submit_order(self, **kwargs):
                captured.update(kwargs)
                return {"id": "ord-2", "status": "accepted"}

        portfolio = Portfolio.objects.create(
            name="Alpaca Extended Params",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        service = AlpacaExecutionService(client=_Client())
        service.place_advanced_order(
            portfolio=portfolio,
            stock=stock,
            action="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            time_in_force="GTC",
            extra_params={"extended_hours": True},
        )

        self.assertTrue(captured["extended_hours"])
