from datetime import date
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock
from trading.services.alpaca_client import AlpacaExecutionService


class FakeAlpacaClient:
    def __init__(self):
        self.account = {
            "cash": "85000.50",
            "equity": "100000.00",
            "buying_power": "170000.00",
        }
        self.positions = [
            {
                "symbol": "AAPL",
                "qty": "50",
                "avg_entry_price": "150.00",
                "current_price": "155.00",
                "market_value": "7750.00",
                "unrealized_pl": "250.00",
            }
        ]

    def get_account(self):
        return self.account

    def list_positions(self):
        return self.positions


class AlpacaSyncTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Alpaca Sync Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stale = Stock.objects.create(ticker="MSFT", name="Microsoft")
        self.stale_pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stale,
            quantity=10,
            average_cost=Decimal("300.00"),
            current_price=Decimal("300.00"),
            current_value=Decimal("3000.00"),
        )
        self.service = AlpacaExecutionService(client=FakeAlpacaClient())

    def test_sync_updates_cash_equity_positions_and_closes_stale_rows(self):
        synced = self.service.sync_portfolio_positions(self.portfolio)
        self.assertEqual(len(synced), 1)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("85000.50"))
        self.assertEqual(self.portfolio.broker_total_equity, Decimal("100000.00"))
        self.assertEqual(self.portfolio.broker_buying_power, Decimal("85000.50"))
        self.assertEqual(self.portfolio.sync_status, "OK")

        aapl = Position.objects.get(portfolio=self.portfolio, stock__ticker="AAPL")
        self.assertEqual(aapl.quantity, 50)
        self.assertEqual(aapl.average_cost, Decimal("150.0000"))
        self.assertEqual(aapl.current_price, Decimal("155.0000"))
        self.assertEqual(aapl.current_value, Decimal("7750.00"))
        self.assertEqual(aapl.unrealized_pnl, Decimal("250.00"))

        self.stale_pos.refresh_from_db()
        self.assertEqual(self.stale_pos.quantity, 0)
        self.assertEqual(self.stale_pos.current_value, Decimal("0.00"))

