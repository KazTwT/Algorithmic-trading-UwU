from decimal import Decimal
from datetime import datetime, timezone
from trading.tests.support import AuthenticatedTestCase as TestCase
from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.services.alpaca_client import (
    AlpacaClient,
    AlpacaExecutionService,
    AlpacaRateLimitError,
    AlpacaUnprocessableError,
)
from trading.services.offline_replay_harness import OfflineMarketReplayHarness


class OfflineMarketReplayHarnessTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Alpaca Replay Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.harness = OfflineMarketReplayHarness(
            initial_equity=Decimal("100000.00"),
            is_market_open=True,
        )
        self.client = AlpacaClient(
            api_key="mock_key",
            secret_key="mock_secret",
            is_paper=True,
            transport_override=self.harness.create_transport_override(),
            max_retries=2,
            backoff_factor=0.01,
        )
        self.service = AlpacaExecutionService(client=self.client)

    def test_mock_clock_and_market_state(self):
        """Verifies mock clock advancement and market open/close toggle."""
        clock_data = self.client.get_clock()
        self.assertTrue(clock_data["is_open"])

        self.harness.set_market_open(False)
        clock_data_closed = self.client.get_clock()
        self.assertFalse(clock_data_closed["is_open"])

        t0 = self.harness.current_time
        t1 = self.harness.advance_clock(seconds=60)
        self.assertEqual((t1 - t0).total_seconds(), 60)

    def test_market_order_fill_simulation(self):
        """Market order fills immediately during regular trading hours."""
        self.harness.emit_mock_tick(ticker="NVDA", price=122.50, bid=122.40, ask=122.60)
        resp = self.client.submit_order(symbol="NVDA", qty=10, side="buy", type="market")
        self.assertEqual(resp["status"], "filled")
        self.assertEqual(resp["filled_qty"], "10")
        self.assertEqual(resp["filled_avg_price"], "122.6")

    def test_extended_hours_bracket_order_rejection_422(self):
        """Alpaca rejects bracket orders with extended_hours=True or during market_closed (HTTP 422)."""
        self.harness.set_market_open(False)
        with self.assertRaises(AlpacaUnprocessableError) as cm:
            self.client.submit_order(
                symbol="NVDA",
                qty=10,
                side="buy",
                type="limit",
                limit_price=Decimal("120.00"),
                order_class="bracket",
                extended_hours=True,
                take_profit={"limit_price": "130.00"},
                stop_loss={"stop_price": "110.00"},
            )
        self.assertIn("extended_hours not supported with bracket orders", str(cm.exception))

    def test_fractional_shares_bracket_rejection_422(self):
        """Alpaca rejects fractional shares on bracket and stop orders."""
        code, err_body = self.harness.route_mock_order({
            "symbol": "NVDA",
            "qty": "2.5",
            "side": "buy",
            "type": "limit",
            "order_class": "bracket",
        })
        self.assertEqual(code, 422)
        self.assertIn("fractional shares not supported", err_body["message"])

    def test_injected_rate_limit_429_exponential_backoff(self):
        """Verifies AlpacaClient backs off and retries upon receiving HTTP 429."""
        # Inject one 429 error, followed by successful order fill
        self.harness.inject_error(status_code=429, count=1, error_body={"message": "Too Many Requests", "retry_after": 0.01})
        self.harness.emit_mock_tick(ticker="NVDA", price=120.00)

        # Should auto-retry and succeed
        resp = self.client.submit_order(symbol="NVDA", qty=5, side="buy", type="market")
        self.assertEqual(resp["status"], "filled")

    def test_partial_fill_simulation(self):
        """Verifies partial fill execution and trade model updating."""
        self.harness.set_partial_fill_ratio(0.4)
        self.harness.emit_mock_tick(ticker="NVDA", price=120.00)

        trade = self.service.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("120.00"),
        )
        self.assertEqual(trade.status, "PARTIALLY_FILLED")
        self.assertEqual(trade.filled_quantity, 4)
        self.assertEqual(trade.filled_price, Decimal("120.06"))

    def test_cancel_order_via_service(self):
        """Verifies cancel_order flow through AlpacaExecutionService."""
        # Limit order away from market price rests as submitted
        self.harness.emit_mock_tick(ticker="NVDA", price=120.00, bid=119.90, ask=120.10)
        code, ord_rec = self.harness.route_mock_order({
            "symbol": "NVDA",
            "qty": "5",
            "side": "buy",
            "type": "limit",
            "limit_price": "110.00",
        })
        oid = ord_rec["id"]
        self.assertEqual(ord_rec["status"], "submitted")

        # Cancel order
        canceled = self.service.cancel_order(oid)
        self.assertTrue(canceled)
        lookup = self.client.get_order(oid)
        self.assertEqual(lookup["status"], "canceled")
