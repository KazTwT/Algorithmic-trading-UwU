from decimal import Decimal
from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from django.template.loader import render_to_string


class TradeStatusHtmlSafetyTest(TestCase):
    """
    Exercises whether a broker-influenced trade.status value is rendered
    safely in portfolio_detail.html.
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Safety_test_port",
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

        ctx = {
            "portfolio": self.portfolio,
            "recent_trades": [trade],
            "positions": [],
            "open_slots": [],
            "total_positions_value": 0,
            "total_unrealized_pnl": 0,
            "per_stock_cap": 5000,
        }
        rendered = render_to_string("trading/portfolio_detail.html", ctx)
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

        ctx = {
            "portfolio": self.portfolio,
            "recent_trades": [trade],
            "positions": [],
            "open_slots": [],
            "total_positions_value": 0,
            "total_unrealized_pnl": 0,
            "per_stock_cap": 5000,
        }
        rendered = render_to_string("trading/portfolio_detail.html", ctx)
        self.assertIn("FILLED", rendered)
        self.assertIn("pill-green-badge", rendered)
