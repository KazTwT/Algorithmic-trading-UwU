"""Transport guards for extended-hours orders.

The exchange venues and Alpaca both accept only plain limit orders overnight.
These tests pin the local interlock so a caller cannot attach a bracket/OCO or
send a market order even before the broker returns a 422.
"""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import Stock
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.order_router import OrderRouterService
from trading.services.risk_manager import RiskViolationError


class FakeAlpacaClient:
    is_paper = True

    def __init__(self):
        self.calls = []

    def submit_order(self, **kwargs):
        self.calls.append(kwargs)
        return {"id": "alpaca-test-id", "status": "accepted"}


class ExtendedHoursTransportTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Transport",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")

    def test_alpaca_executor_marks_extended_hours_and_limit_order(self):
        client = FakeAlpacaClient()
        service = AlpacaExecutionService(client=client)
        trade = service.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("500.00"),
            time_in_force="DAY",
            extended_hours=True,
            night_book=True,
        )
        self.assertTrue(trade.is_overnight)
        self.assertTrue(client.calls)
        payload = client.calls[0]
        self.assertTrue(payload["extended_hours"])
        self.assertEqual(payload["type"], "limit")
        self.assertEqual(payload["limit_price"], Decimal("500.00"))

    def test_alpaca_executor_refuses_market_order_overnight(self):
        client = FakeAlpacaClient()
        service = AlpacaExecutionService(client=client)
        with self.assertRaises(ValueError):
            service.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=10,
                price=Decimal("500.00"),
                extended_hours=True,
            )
        self.assertEqual(client.calls, [])

    def test_alpaca_executor_refuses_bracket_overnight(self):
        client = FakeAlpacaClient()
        service = AlpacaExecutionService(client=client)
        with self.assertRaises(ValueError):
            service.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=10,
                price=Decimal("500.00"),
                extended_hours=True,
                extra_params={"order_class": "bracket"},
            )
        self.assertEqual(client.calls, [])

    def test_router_interlock_rejects_market_order(self):
        router = OrderRouterService(portfolio=self.portfolio)
        with self.assertRaises(RiskViolationError) as ctx:
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=10,
                price=Decimal("500.00"),
                extended_hours=True,
            )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_LIMIT_ONLY")

    def test_router_interlock_rejects_bracket_attachment(self):
        router = OrderRouterService(portfolio=self.portfolio)
        with self.assertRaises(RiskViolationError) as ctx:
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=10,
                price=Decimal("500.00"),
                limit_price=Decimal("500.00"),
                take_profit_price=Decimal("550.00"),
                extended_hours=True,
            )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_BRACKET_PROHIBITED")

    def test_router_refuses_the_paper_ledger_for_night_orders(self):
        from trading.models import SystemSettings

        settings = SystemSettings.get_settings()
        settings.execution_mode = "paper"
        settings.save(update_fields=["execution_mode"])
        router = OrderRouterService(portfolio=self.portfolio)
        with self.assertRaises(RiskViolationError) as ctx:
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="LIMIT",
                quantity=10,
                price=Decimal("500.00"),
                limit_price=Decimal("500.00"),
                time_in_force="DAY",
                extended_hours=True,
            )
        self.assertEqual(ctx.exception.risk_code, "OVERNIGHT_REQUIRES_BROKER")
