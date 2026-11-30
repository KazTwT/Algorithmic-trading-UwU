from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.v10_history import ensure_v10_history, history_diagnostics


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
        self.assertEqual(self.portfolio.broker_buying_power, Decimal("170000.00"))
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


class V10HistoryBackfillTests(TestCase):
    def _bars(self, ticker):
        return [
            (date(2024, 1, 2), 100, 101, 99, 100.5, 1000, 100.0),
            (date(2024, 1, 3), 101, 102, 100, 101.5, 1100, 101.0),
        ]

    def test_ensure_history_uses_injected_fetcher_and_reports_rows(self):
        result = ensure_v10_history(
            min_rows=2,
            fetcher=lambda ticker, start, end: self._bars(ticker),
        )
        self.assertTrue(result["attempted"])
        self.assertEqual(sorted(result["missing"]), ["BIL", "QLD", "QQQ", "TQQQ"])
        diag = history_diagnostics()
        self.assertEqual(diag["QQQ"]["rows"], 2)
        self.assertEqual(diag["QQQ"]["missing_adjusted"], 0)

    def test_ensure_history_noop_when_rows_are_sufficient_and_fresh(self):
        # The fixture's last session is 2024-01-03, so that is the completed
        # session the live host would expect to act on.
        with patch(
            "trading.services.v10_history.expected_decision_session",
            return_value=date(2024, 1, 3),
        ):
            ensure_v10_history(
                min_rows=2,
                end=date(2024, 1, 10),
                fetcher=lambda ticker, start, end: self._bars(ticker),
            )
            second = ensure_v10_history(
                min_rows=2,
                end=date(2024, 1, 10),
                fetcher=lambda ticker, start, end: self._bars(ticker),
            )
        self.assertFalse(second["attempted"])
