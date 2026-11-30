from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.services.snaptrade_client import TradingExecutor


def _render_portfolio_detail_for_status_test(trade):
    ctx = {
        "portfolio": trade.portfolio,
        "recent_trades": [trade],
        "positions": [],
        "open_slots": [],
        "total_positions_value": 0,
        "total_unrealized_pnl": 0,
        "per_stock_cap": 5000,
    }
    return render_to_string("trading/portfolio_detail.html", ctx)


class SnaptradeStatusUpdateSafetyTest(TestCase):
    """
    Verifies that TradingExecutor.update_trade_status:
    - is idempotent across repeated calls under mocked broker lookups
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="UpdateStatus_test",
            initial_cash=Decimal("150000.00"),
            current_cash=Decimal("150000.00"),
            total_value=Decimal("150000.00"),
            snaptrade_user_id="u1",
            snaptrade_account_id="acc1",
            snaptrade_user_secret="secret",
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="MSFT_TEST", name="Microsoft Test", is_active=True
        )
        self.trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("300.00"),
            external_order_id="ORD-123",
        )

    def test_executor_is_idempotent_across_multiple_calls(self):
        mock_resp = MagicMock()
        mock_resp.body = {
            "order_record": {
                "state": "FILLED",
                "filled_units": 10,
                "executed_price": 300.0,
            }
        }
        # Do not require live SnapTrade credentials for this ledger test: the
        # config suite separately pins the fail-fast behaviour when keys are
        # absent.  Build the executor around a mocked SDK instead.
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = MagicMock()
        with patch.object(
            executor.snaptrade.account_information,
            "get_user_account_order_detail_v2",
            return_value=mock_resp,
        ):
            first = executor.update_trade_status(self.trade)
            second = executor.update_trade_status(self.trade)
        self.assertTrue(first)
        self.assertTrue(second)
        self.trade.refresh_from_db()
        self.assertEqual(self.trade.status, "FILLED")


class TradeStatusHtmlSafetyTest(TestCase):
    """
    Exercises whether a broker-influenced Trade.status value is rendered
    safely when the portfolio summary comes from portfolio_detail.html.
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="HtmlSafety_port",
            initial_cash=Decimal("200000.00"),
            current_cash=Decimal("200000.00"),
            total_value=Decimal("200000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="TSLA_TEST", name="Tesla Test Motors Inc.", is_active=True
        )

    def test_trading_status_html_is_escaped_in_portfolio_detail(self):
        bad_status = '<img src=x onerror="console.log(1)" />'
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("500.00"),
            filled_quantity=10,
            filled_price=Decimal("500.00"),
            order_value=Decimal("5000.00"),
            status=bad_status,
            filled_at=None,
            created_at=None,
        )
        rendered = _render_portfolio_detail_for_status_test(trade)
        self.assertIn("&lt;", rendered, "Expected HTML-escaped status in portfolio_detail")
        self.assertNotIn("<img", rendered, "Status should not render as HTML in portfolio_detail")
        self.assertNotIn('onerror="console.log(1)"', rendered)

    def test_trading_status_plain_text_rendering_unchanged(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            order_type="MARKET",
            quantity=5,
            price=Decimal("520.00"),
            filled_quantity=5,
            filled_price=Decimal("520.00"),
            order_value=Decimal("2600.00"),
            status="FILLED",
            filled_at=None,
            created_at=None,
        )
        rendered = _render_portfolio_detail_for_status_test(trade)
        self.assertIn("FILLED", rendered)
        self.assertIn("pill-green-badge", rendered)
