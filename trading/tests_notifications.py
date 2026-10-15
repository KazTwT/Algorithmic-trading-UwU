import json
import time
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from trading.models import Stock, SystemSettings
from portfolio.models import Portfolio, Trade
from trading.services.notification_queue import (
    NotificationEvent,
    SubscriberQueue,
    NotificationBroadcastBus,
    get_notification_bus,
    broadcast_trade,
    format_trade_payload,
)


class NotificationQueueUnitTestCase(TestCase):
    """Unit tests for the NotificationBroadcastBus and SubscriberQueue."""

    def setUp(self):
        self.bus = NotificationBroadcastBus(max_history=50)

    def tearDown(self):
        self.bus.reset()

    def test_notification_event_sse_formatting(self):
        """Verifies wire protocol formatting for Server-Sent Events."""
        event = NotificationEvent(
            event_id=42,
            event_type="trade",
            data={"ticker": "NVDA", "quantity": 10, "price": 125.50},
        )
        sse_str = event.to_sse()
        self.assertIn("id: 42\n", sse_str)
        self.assertIn("event: trade\n", sse_str)
        self.assertIn('"ticker": "NVDA"', sse_str)
        self.assertTrue(sse_str.endswith("\n\n"))

    def test_subscriber_queue_bounded_drop_oldest(self):
        """
        Backpressure Verification:
        When subscriber queue reaches max capacity, oldest items are dropped,
        dropped_count increments, and consumer always receives freshest data.
        """
        queue = SubscriberQueue(maxsize=10, coalesce=False)

        # Push 25 events into maxsize=10 queue
        for i in range(1, 26):
            ev = NotificationEvent(event_id=i, event_type="trade", data={"seq": i})
            queue.put(ev)

        self.assertEqual(queue.qsize(), 10)
        self.assertEqual(queue.dropped_count, 15)

        # The first event retrieved should be event #16 (events 1-15 were evicted)
        first_retrieved = queue.get(timeout=0.1)
        self.assertIsNotNone(first_retrieved)
        self.assertEqual(first_retrieved.id, 16)
        self.assertEqual(first_retrieved.data["seq"], 16)

    def test_subscriber_queue_coalescing_rapid_fire(self):
        """
        Coalescence Verification:
        Consecutive identical rapid-fire trade alerts for the same ticker/type
        are aggregated into a single event, saving memory and UI rendering cycles.
        """
        queue = SubscriberQueue(maxsize=10, coalesce=True)

        # Push 3 trades for AAPL BUY
        for _ in range(3):
            ev = NotificationEvent(
                event_id=1,
                event_type="trade",
                data={
                    "ticker": "AAPL",
                    "trade_type": "BUY",
                    "portfolio_id": 1,
                    "quantity": 10,
                    "price": 150.0,
                    "order_value": 1500.0,
                },
            )
            queue.put(ev)

        self.assertEqual(queue.qsize(), 1)
        coalesced = queue.get(timeout=0.1)
        self.assertEqual(coalesced.data["quantity"], 30)
        self.assertEqual(coalesced.data["order_value"], 4500.0)
        self.assertEqual(coalesced.data["coalesced_count"], 3)

    def test_subscriber_queue_portfolio_filter(self):
        """Verifies subscribers only receive notifications for their designated portfolio."""
        queue_p1 = SubscriberQueue(maxsize=10, filter_portfolio_id=1)

        ev_p1 = NotificationEvent(event_id=1, event_type="trade", data={}, portfolio_id=1)
        ev_p2 = NotificationEvent(event_id=2, event_type="trade", data={}, portfolio_id=2)

        self.assertTrue(queue_p1.put(ev_p1))
        self.assertFalse(queue_p1.put(ev_p2))
        self.assertEqual(queue_p1.qsize(), 1)
        self.assertEqual(queue_p1.get(timeout=0.1).id, 1)

    def test_bus_broadcast_fan_out_and_prune(self):
        """Verifies multiple subscribers receive events and dead subscribers are purged."""
        sub1 = self.bus.subscribe(maxsize=10)
        sub2 = self.bus.subscribe(maxsize=10)

        ev = self.bus.publish("trade", {"symbol": "TSLA"})
        self.assertEqual(ev.id, 1)

        self.assertEqual(sub1.get(timeout=0.1).id, 1)
        self.assertEqual(sub2.get(timeout=0.1).id, 1)

        # Close sub1 and verify it gets pruned on next publish
        sub1.close()
        self.bus.publish("alert", {"msg": "Warning"})

        stats = self.bus.get_stats()
        self.assertEqual(stats["active_subscribers"], 1)

    def test_bus_history_ring_buffer(self):
        """Verifies in-memory ring buffer retrieval with since_id filtering."""
        for i in range(1, 15):
            self.bus.publish("trade", {"val": i})

        history = self.bus.get_history(since_id=10, limit=5)
        self.assertEqual(len(history), 4)
        self.assertEqual(history[0].id, 11)
        self.assertEqual(history[-1].id, 14)


class NotificationIntegrationTestCase(TestCase):
    """Integration tests for endpoints, Trade signal dispatch, and SSE streaming."""

    def setUp(self):
        self.client = Client()
        self.portfolio = Portfolio.objects.create(
            name="Stream Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="GOOGL",
            name="Alphabet Inc.",
            sector="Technology",
        )
        get_notification_bus().reset()

    def tearDown(self):
        get_notification_bus().reset()

    def test_trade_post_save_signal_broadcast(self):
        """
        Verifies that saving a Trade model instance automatically dispatches
        to the notification queue without manual view calls.
        """
        bus = get_notification_bus()
        subscriber = bus.subscribe(maxsize=10)

        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=25,
            price=Decimal("180.00"),
            order_value=Decimal("4500.00"),
            filled_quantity=25,
            filled_price=Decimal("180.00"),
            status="FILLED",
        )

        event = subscriber.get(timeout=1.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, "trade")
        self.assertEqual(event.data["ticker"], "GOOGL")
        self.assertEqual(event.data["quantity"], 25)
        self.assertEqual(event.data["price"], 180.0)
        self.assertEqual(event.data["status"], "FILLED")

        # Verify idempotency: duplicate broadcast_trade for same trade ID is ignored
        dup = broadcast_trade(trade)
        self.assertIsNone(dup)

    def test_api_notification_stats_endpoint(self):
        """Verifies GET /api/notifications/stats/ returns structured telemetry."""
        url = reverse("trading:api_notification_stats")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertIn("stats", data)
        self.assertIn("history_buffer_capacity", data["stats"])
        self.assertIn("active_subscribers", data["stats"])

    def test_api_notification_stream_sse_endpoint(self):
        """Verifies GET /api/notifications/stream/ delivers text/event-stream."""
        url = reverse("trading:api_notification_stream")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("Content-Type"), "text/event-stream")
        self.assertIn("no-cache", response.headers.get("Cache-Control", ""))

        # Read the first chunk from the streaming iterator
        first_chunk = next(response.streaming_content).decode("utf-8")
        self.assertIn("event: connect\n", first_chunk)
        self.assertIn('"status": "connected"', first_chunk)

    def test_api_recent_trades_continuous_cursor(self):
        """
        Pagination and Zero-Drop Cursor Verification:
        Verifies that ?since_id= returns only trades > since_id and updates latest_id to batch cursor.
        """
        trade1 = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=5,
            price=Decimal("100.00"),
            order_value=Decimal("500.00"),
            status="FILLED",
        )
        trade2 = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            quantity=5,
            price=Decimal("110.00"),
            order_value=Decimal("550.00"),
            status="FILLED",
        )

        url = reverse("trading:api_recent_trades")
        res1 = self.client.get(f"{url}?since_id={trade1.id}")
        self.assertEqual(res1.status_code, 200)
        data1 = res1.json()
        self.assertTrue(data1.get("success"))
        self.assertEqual(data1.get("count"), 1)
        self.assertEqual(data1.get("trades")[0]["id"], trade2.id)
        self.assertEqual(data1.get("latest_id"), trade2.id)

        # When caught up to trade2, next request returns 0 trades with cursor unchanged
        res2 = self.client.get(f"{url}?since_id={trade2.id}")
        data2 = res2.json()
        self.assertEqual(data2.get("count"), 0)
        self.assertEqual(data2.get("latest_id"), trade2.id)
