from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio
from trading.services.alpaca_client import AlpacaExecutionService


class _FlatAlpacaClient:
    is_paper = True

    def get_account(self):
        return {"cash": "1000.00", "equity": "1000.00", "buying_power": "1000.00"}

    def list_positions(self):
        return []


class BrokerEnvironmentTests(TestCase):
    def test_explicit_flag_overrides_legacy_name_guessing(self):
        live = Portfolio(
            name="Alpaca Paper Legacy Name",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_account_id="acct-1",
            broker_is_paper=False,
        )
        self.assertFalse(live.is_paper_broker)

        paper = Portfolio(
            name="Alpaca Live Legacy Name",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_account_id="acct-2",
            broker_is_paper=True,
        )
        self.assertTrue(paper.is_paper_broker)

    def test_alpaca_sync_records_paper_environment(self):
        portfolio = Portfolio.objects.create(
            name="Alpaca Env Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("0.00"),
            is_active=True,
        )
        service = AlpacaExecutionService(client=_FlatAlpacaClient())
        service.sync_portfolio_positions(portfolio)
        portfolio.refresh_from_db()
        self.assertTrue(portfolio.broker_is_paper)
