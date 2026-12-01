import asyncio
import json
import time
from datetime import date
from decimal import Decimal
from django.core.cache import cache
from django.test import Client
from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse
from django.utils import timezone

from trading.models import MomentumScore, Stock, SystemSettings
from portfolio.models import Portfolio, Position, Trade
from trading.consumers import notification_websocket_application
from trading.services.notification_service import (
    get_notification_publisher,
    CACHE_KEY_RECENT_NOTIFICATIONS,
    _resolve_clean_ticker_and_name,
    _format_time_ago,
)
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
        self.client.force_login(self.operator)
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

    def test_notification_publisher_portfolio_isolation_cursor(self):
        """
        Verifies that querying recent trades for a specific portfolio does not
        poison the cursor with higher trade IDs from other portfolios.
        """
        port_b = Portfolio.objects.create(
            name="Portfolio B",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        trade_a1 = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
            order_value=Decimal("1000.00"),
            status="FILLED",
        )
        trade_b1 = Trade.objects.create(
            portfolio=port_b,
            stock=self.stock,
            trade_type="BUY",
            quantity=5,
            price=Decimal("100.00"),
            order_value=Decimal("500.00"),
            status="FILLED",
        )
        trade_a2 = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            quantity=10,
            price=Decimal("105.00"),
            order_value=Decimal("1050.00"),
            status="FILLED",
        )

        publisher = get_notification_publisher()
        # Querying Portfolio B initial poll should give latest_id = trade_b1.id, not trade_a2.id
        res_b = publisher.get_recent_trades(since_id=0, portfolio_id=port_b.id)
        self.assertTrue(res_b["success"])
        self.assertEqual(res_b["latest_id"], trade_b1.id)
        self.assertEqual(len(res_b["trades"]), 1)
        self.assertEqual(res_b["trades"][0]["id"], trade_b1.id)


class NotificationWebSocketTestCase(TestCase):
    """Verifies pure ASGI3 WebSocket streaming, zero-latency broadcasting, and backpressure.

    These cases run the async application through ``asyncio.run`` so the class
    remains a plain, picklable TestCase for Django's ``--parallel`` runner.
    """

    def setUp(self):
        self.bus = get_notification_bus()
        self.bus.reset()

    def tearDown(self):
        self.bus.reset()

    def test_websocket_application_handshake_and_broadcast(self):
        """Verifies WebSocket connection acceptance and sub-millisecond trade broadcast."""
        asyncio.run(self._websocket_application_handshake_and_broadcast())

    async def _websocket_application_handshake_and_broadcast(self):
        in_queue = asyncio.Queue()
        out_queue = asyncio.Queue()

        async def receive():
            return await in_queue.get()

        async def send(msg):
            await out_queue.put(msg)

        scope = {
            "type": "websocket",
            "query_string": b"since_id=0",
        }

        consumer_task = asyncio.create_task(
            notification_websocket_application(scope, receive, send)
        )

        # 1. Client connects
        await in_queue.put({"type": "websocket.connect"})
        accept_msg = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        self.assertEqual(accept_msg.get("type"), "websocket.accept")

        # 2. Server publishes trade to the bus
        trade_payload = {
            "id": 999,
            "trade_id": 999,
            "ticker": "NVDA",
            "quantity": 50,
            "price": 130.00,
            "order_value": 6500.00,
            "trade_type": "BUY",
            "portfolio_name": "Tech Momentum",
        }
        self.bus.publish("trade", trade_payload)

        # 3. Client receives broadcasted event instantly
        trade_msg = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        self.assertEqual(trade_msg.get("type"), "websocket.send")
        parsed = json.loads(trade_msg.get("text"))
        self.assertEqual(parsed.get("event"), "trade")
        self.assertEqual(parsed.get("data", {}).get("ticker"), "NVDA")
        self.assertEqual(parsed.get("data", {}).get("quantity"), 50)

        # 4. Client sends ping frame
        await in_queue.put({
            "type": "websocket.receive",
            "text": json.dumps({"action": "ping"}),
        })
        pong_msg = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        self.assertEqual(pong_msg.get("type"), "websocket.send")
        pong_payload = json.loads(pong_msg.get("text"))
        self.assertEqual(pong_payload.get("type"), "pong")

        # 5. Client disconnects cleanly
        await in_queue.put({"type": "websocket.disconnect"})
        await asyncio.wait_for(consumer_task, timeout=2.0)

        # Subscriber queue should be pruned cleanly
        stats = self.bus.get_stats()
        self.assertEqual(stats["active_subscribers"], 0)

    def test_websocket_application_history_replay(self):
        """Verifies reconnecting WebSocket client receives missed events from ring buffer."""
        asyncio.run(self._websocket_application_history_replay())

    async def _websocket_application_history_replay(self):
        in_queue = asyncio.Queue()
        out_queue = asyncio.Queue()

        async def receive():
            return await in_queue.get()

        async def send(msg):
            await out_queue.put(msg)

        # Pre-seed bus history with 3 events
        ev1 = self.bus.publish("trade", {"ticker": "AAPL", "id": 101})
        ev2 = self.bus.publish("trade", {"ticker": "MSFT", "id": 102})
        ev3 = self.bus.publish("trade", {"ticker": "GOOGL", "id": 103})

        # Client reconnects with since_id=1 (meaning it saw ev1, wants ev2 and ev3)
        scope = {
            "type": "websocket",
            "query_string": f"since_id={ev1.id}".encode("utf-8"),
        }

        consumer_task = asyncio.create_task(
            notification_websocket_application(scope, receive, send)
        )

        await in_queue.put({"type": "websocket.connect"})
        accept = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        self.assertEqual(accept.get("type"), "websocket.accept")

        # Must receive replayed ev2 and ev3
        replayed1 = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        p1 = json.loads(replayed1.get("text"))
        self.assertEqual(p1.get("id"), ev2.id)
        self.assertEqual(p1.get("data", {}).get("ticker"), "MSFT")

        replayed2 = await asyncio.wait_for(out_queue.get(), timeout=2.0)
        p2 = json.loads(replayed2.get("text"))
        self.assertEqual(p2.get("id"), ev3.id)
        self.assertEqual(p2.get("data", {}).get("ticker"), "GOOGL")

        # Clean disconnect
        await in_queue.put({"type": "websocket.disconnect"})
        await asyncio.wait_for(consumer_task, timeout=2.0)


class NotificationParallelSafetyTestCase(TestCase):
    def test_async_websocket_case_is_parallel_picklable(self):
        # #109: Django's --parallel runner pickles the test suite.  An
        # IsolatedAsyncioTestCase carries an unpicklable _contextvars.Context.
        import pickle

        case = NotificationWebSocketTestCase(
            "test_websocket_application_handshake_and_broadcast"
        )
        clone = pickle.loads(pickle.dumps(case))
        self.assertEqual(
            clone._testMethodName,
            "test_websocket_application_handshake_and_broadcast",
        )


class NotificationPublisherTestCase(TestCase):
    """Verifies NotificationPublisher ring buffer, idempotency, and cache synchronization."""

    def setUp(self):
        cache.clear()
        self.publisher = get_notification_publisher()
        self.publisher.reset()
        get_notification_bus().reset()

    def tearDown(self):
        self.publisher.reset()
        get_notification_bus().reset()
        cache.clear()

    def test_publisher_deduplication_and_cache(self):
        """Verifies duplicate trade publishes are deduplicated and cache is populated."""
        trade_dict = {
            "id": 555,
            "trade_id": 555,
            "ticker": "AMZN",
            "quantity": 10,
            "price": 180.0,
            "order_value": 1800.0,
            "trade_type": "BUY",
        }
        res1 = self.publisher.publish_trade(trade_dict)
        self.assertEqual(res1.get("id"), 555)

        # Cache must contain the trade
        cached = cache.get(CACHE_KEY_RECENT_NOTIFICATIONS)
        self.assertIsNotNone(cached)
        self.assertEqual(len(cached), 1)
        self.assertEqual(cached[0]["id"], 555)

        # Publish same trade again
        res2 = self.publisher.publish_trade(trade_dict)
        self.assertEqual(res2.get("id"), 555)

        # Ring buffer queue must not duplicate
        self.assertEqual(len(self.publisher._queue), 1)
        # Cache must still contain only 1 instance
        cached2 = cache.get(CACHE_KEY_RECENT_NOTIFICATIONS)
        self.assertEqual(len(cached2), 1)


class TradeUUIDAndOrderValueTestCase(TestCase):
    """
    Verifies that UUIDs are never displayed as tickers in notifications or position sync,
    and that order_values are always computed and never $0.00.
    """

    def setUp(self):
        cache.clear()
        self.publisher = get_notification_publisher()
        self.publisher.reset()
        get_notification_bus().reset()
        self.portfolio = Portfolio.objects.create(
            name="UUID Test Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
        )
        self.stock_apple = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            sector="Technology",
        )

    def tearDown(self):
        self.publisher.reset()
        get_notification_bus().reset()
        cache.clear()

    def test_trade_save_auto_computes_order_value(self):
        """Trade.save() automatically computes order_value when null or 0."""
        trade = Trade(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=15,
            price=Decimal("150.25"),
            status="FILLED",
        )
        trade.save()
        self.assertIsNotNone(trade.order_value)
        self.assertEqual(trade.order_value, Decimal("2253.75"))

    def test_notification_order_val_fallback_computation(self):
        """Notification payloads compute order_val from quantity and price when order_value is 0 or null."""
        trade = Trade(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=20,
            price=Decimal("100.00"),
            order_value=Decimal("0.00"),
            status="FILLED",
        )
        # Directly bypass Trade.save auto-compute to test notification resilience
        Trade.objects.filter(id=trade.id).update(order_value=Decimal("0.00"))
        trade.order_value = Decimal("0.00")

        payload = format_trade_payload(trade)
        self.assertEqual(payload["order_value"], 2000.0)

        pub_payload = self.publisher.publish_trade(trade)
        self.assertEqual(pub_payload["order_value"], 2000.0)

    def test_uuid_ticker_sanitization_in_notifications(self):
        """UUID tickers in notifications are resolved or sanitized and never displayed as raw UUIDs."""
        uuid_str = "24c6cb70-221f-494b-a9fa-91b5c00e1234"
        uuid_stock = Stock.objects.create(
            ticker=uuid_str,
            name="Apple Inc.",
        )
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=uuid_stock,
            trade_type="BUY",
            quantity=5,
            price=Decimal("200.00"),
            status="FILLED",
        )

        payload = format_trade_payload(trade)
        self.assertNotEqual(payload["ticker"], uuid_str)
        self.assertEqual(payload["ticker"], "AAPL")

        pub_payload = self.publisher.publish_trade(trade)
        self.assertNotEqual(pub_payload["ticker"], uuid_str)
        self.assertEqual(pub_payload["ticker"], "AAPL")

        recent = self.publisher.get_recent_trades(portfolio_id=self.portfolio.id)
        self.assertTrue(len(recent["trades"]) > 0)
        self.assertNotEqual(recent["trades"][0]["ticker"], uuid_str)
        self.assertEqual(recent["trades"][0]["ticker"], "AAPL")

    def test_snaptrade_extract_ticker_rejects_uuid_and_uses_cache(self):
        """SnapTrade _extract_ticker_and_name rejects UUIDs and caches universal symbol mappings."""
        from trading.services.snaptrade_client import (
            _extract_ticker_and_name,
            _UNIVERSAL_SYMBOL_CACHE,
            _is_uuid,
        )

        uuid_key = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
        self.assertTrue(_is_uuid(uuid_key))

        # Payload with UUID in 'symbol' and real symbol in 'universal_symbol'
        pos_data = {
            "symbol": uuid_key,
            "universal_symbol": {
                "id": uuid_key,
                "symbol": "MSFT",
                "raw_symbol": "MSFT",
                "description": "Microsoft Corp",
            },
        }
        ticker, name = _extract_ticker_and_name(pos_data)
        self.assertEqual(ticker, "MSFT")
        self.assertEqual(name, "Microsoft Corp")
        self.assertIn(uuid_key.lower(), _UNIVERSAL_SYMBOL_CACHE)
        self.assertEqual(_UNIVERSAL_SYMBOL_CACHE[uuid_key.lower()], ("MSFT", "Microsoft Corp"))

        # Subsequent payload only having the UUID resolves via cache
        order_data = {"symbol": uuid_key}
        ord_ticker, ord_name = _extract_ticker_and_name(order_data)
        self.assertEqual(ord_ticker, "MSFT")
        self.assertEqual(ord_name, "Microsoft Corp")

    def test_snaptrade_merge_uuid_stock(self):
        """TradingExecutor._merge_uuid_stock merges an existing UUID stock and its trades/positions."""
        from trading.services.snaptrade_client import TradingExecutor

        uuid_sym = "f1e2d3c4-b5a6-9788-1234-56789abcdef0"
        bad_stock = Stock.objects.create(
            ticker=uuid_sym,
            name="Apple Inc.",
        )
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=bad_stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("160.00"),
            current_value=Decimal("1600.00"),
        )
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=bad_stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
            status="FILLED",
        )

        # #116: both a conflicting and a unique score must survive the merge
        # without dereferencing the nonexistent ``MomentumScore.date``.
        conflict_date = date(2026, 11, 25)
        unique_date = date(2026, 11, 26)
        real_stock = self.stock_apple
        conflicting = MomentumScore.objects.create(
            stock=real_stock,
            calculation_date=conflict_date,
            momentum_score=Decimal("1.000000"),
            period_start=date(2026, 1, 1),
            period_end=conflict_date,
        )
        MomentumScore.objects.create(
            stock=bad_stock,
            calculation_date=conflict_date,
            momentum_score=Decimal("2.000000"),
            period_start=date(2026, 1, 1),
            period_end=conflict_date,
        )
        MomentumScore.objects.create(
            stock=bad_stock,
            calculation_date=unique_date,
            momentum_score=Decimal("3.000000"),
            period_start=date(2026, 1, 1),
            period_end=unique_date,
        )

        TradingExecutor._merge_uuid_stock(bad_stock, "AAPL", "Apple Inc.")

        # Bad stock must be deleted
        self.assertFalse(Stock.objects.filter(ticker=uuid_sym).exists())

        # Real stock must exist and have the trade and position
        trade.refresh_from_db()
        self.assertEqual(trade.stock, real_stock)

        pos.refresh_from_db()
        self.assertEqual(pos.stock, real_stock)

        self.assertFalse(
            MomentumScore.objects.filter(stock__ticker=uuid_sym).exists()
        )
        self.assertEqual(
            MomentumScore.objects.get(
                stock=real_stock, calculation_date=conflict_date
            ).pk,
            conflicting.pk,
        )
        self.assertTrue(
            MomentumScore.objects.filter(
                stock=real_stock, calculation_date=unique_date
            ).exists()
        )

    def test_get_recent_trades_error_message_visibility(self):
        """Verifies get_recent_trades includes error_message (or empty string) on each trade record."""
        trade_ok = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
            status="FILLED",
            error_message="",
        )
        trade_err = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
            status="REJECTED",
            error_message="422 Client Error: insufficient buying power",
        )

        res = self.publisher.get_recent_trades(portfolio_id=self.portfolio.id)
        trades_by_id = {t["id"]: t for t in res["trades"]}

        self.assertIn(trade_ok.id, trades_by_id)
        self.assertEqual(trades_by_id[trade_ok.id]["error_message"], "")

        self.assertIn(trade_err.id, trades_by_id)
        self.assertEqual(
            trades_by_id[trade_err.id]["error_message"],
            "422 Client Error: insufficient buying power",
        )

    def test_get_recent_trades_clean_time_ago_formatting(self):
        """Verifies time_ago is formatted cleanly (e.g. '9m ago', '2m ago', 'just now')."""
        import datetime

        now = timezone.now()
        self.assertEqual(_format_time_ago(now), "just now")
        self.assertEqual(_format_time_ago(now - datetime.timedelta(seconds=30)), "just now")
        self.assertEqual(_format_time_ago(now - datetime.timedelta(minutes=2, seconds=5)), "2m ago")
        self.assertEqual(_format_time_ago(now - datetime.timedelta(minutes=9, seconds=10)), "9m ago")
        self.assertEqual(_format_time_ago(now - datetime.timedelta(hours=2)), "2h ago")
        self.assertEqual(_format_time_ago(now - datetime.timedelta(days=1)), "1d ago")

        # Test frontend rendering contract: '$229.44 • 9m ago'
        price_formatted = "229.44"
        time_ago = _format_time_ago(now - datetime.timedelta(minutes=9))
        rendered = f"${price_formatted} • {time_ago}"
        self.assertEqual(rendered, "$229.44 • 9m ago")

        # In get_recent_trades
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=1,
            price=Decimal("229.44"),
            status="FILLED",
        )
        # Manually backdate trade created_at
        Trade.objects.filter(id=trade.id).update(created_at=now - datetime.timedelta(minutes=9))

        res = self.publisher.get_recent_trades(portfolio_id=self.portfolio.id)
        matching = [t for t in res["trades"] if t["id"] == trade.id]
        self.assertTrue(len(matching) > 0)
        self.assertEqual(matching[0]["time_ago"], "9m ago")

    def test_get_recent_trades_order_value_never_zero_for_valid_trades(self):
        """Verifies order_value is computed from quantity * (filled_price or price) when order_value is 0 or None."""
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_apple,
            trade_type="BUY",
            quantity=10,
            price=Decimal("22.94"),
            filled_price=Decimal("22.944"),
            status="FILLED",
        )
        # Force order_value to 0 in DB to simulate edge case
        Trade.objects.filter(id=trade.id).update(order_value=Decimal("0.00"))

        res = self.publisher.get_recent_trades(portfolio_id=self.portfolio.id)
        matching = [t for t in res["trades"] if t["id"] == trade.id]
        self.assertTrue(len(matching) > 0)
        self.assertGreater(matching[0]["order_value"], 0.0)
        self.assertAlmostEqual(matching[0]["order_value"], 229.44, places=2)

    def test_resolve_clean_ticker_and_name_clean_and_uuid(self):
        """Verifies _resolve_clean_ticker_and_name cleans UUID tickers and respects clean stock.ticker."""
        # 1. Clean stock.ticker
        clean_stock = Stock.objects.create(ticker="NVDA", name="NVIDIA Corporation")
        sym, name = _resolve_clean_ticker_and_name(stock=clean_stock)
        self.assertEqual(sym, "NVDA")
        self.assertEqual(name, "NVIDIA Corporation")

        # 2. UUID ticker with genuine company name in Stock table
        uuid_sym = "11223344-5566-7788-99aa-bbccddeeff00"
        uuid_stock = Stock.objects.create(ticker=uuid_sym, name="Apple Inc.")
        sym2, name2 = _resolve_clean_ticker_and_name(stock=uuid_stock)
        self.assertEqual(sym2, "AAPL")
        self.assertEqual(name2, "Apple Inc.")

        # 3. UUID ticker with universal symbol cache
        from trading.services.snaptrade_client import _UNIVERSAL_SYMBOL_CACHE
        uuid_sym3 = "99887766-5544-3322-1100-ffeeddccbbaa"
        _UNIVERSAL_SYMBOL_CACHE[uuid_sym3.lower()] = ("MSFT", "Microsoft Corporation")
        uuid_stock3 = Stock.objects.create(ticker=uuid_sym3, name="")
        sym3, name3 = _resolve_clean_ticker_and_name(stock=uuid_stock3)
        self.assertEqual(sym3, "MSFT")
        self.assertEqual(name3, "Microsoft Corporation")
