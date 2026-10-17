import asyncio
import json
import logging
from typing import Dict, Any, Optional

from trading.services.notification_queue import (
    get_notification_bus,
    SubscriberQueue,
    NotificationEvent,
)

logger = logging.getLogger(__name__)


async def notification_websocket_application(scope: Dict[str, Any], receive, send):
    """
    Pure ASGI3 WebSocket Application for real-time trade notifications.
    Operates without third-party channel layer dependencies (e.g. Redis).
    Features:
    - Bounded subscriber queue with backpressure handling (drop oldest on slow client).
    - Periodic WebSocket ping / keepalive frame.
    - Graceful connection termination on disconnect or client unmount.
    - Zero event loop blocking: bridges sync bus publishing to async WebSocket send loop.
    """
    if scope["type"] != "websocket":
        return

    # Parse query parameters (e.g. portfolio_id or since_id)
    query_string = scope.get("query_string", b"").decode("utf-8")
    query_params = {}
    if query_string:
        for param in query_string.split("&"):
            if "=" in param:
                k, v = param.split("=", 1)
                query_params[k] = v

    portfolio_id = None
    if "portfolio_id" in query_params and query_params["portfolio_id"].isdigit():
        portfolio_id = int(query_params["portfolio_id"])

    since_id = 0
    if "since_id" in query_params and query_params["since_id"].isdigit():
        since_id = int(query_params["since_id"])

    bus = get_notification_bus()
    subscriber: SubscriberQueue = bus.subscribe(
        maxsize=100,
        filter_portfolio_id=portfolio_id,
        coalesce=True,
    )

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    async def receive_loop():
        """Handles incoming WebSocket frames (pings, subscriptions, disconnects)."""
        try:
            while not stop_event.is_set():
                message = await receive()
                msg_type = message.get("type")
                if msg_type == "websocket.disconnect":
                    stop_event.set()
                    break
                elif msg_type == "websocket.receive":
                    text_data = message.get("text")
                    if text_data:
                        try:
                            parsed = json.loads(text_data)
                            action = parsed.get("action")
                            if action == "ping":
                                await send({"type": "websocket.send", "text": json.dumps({"type": "pong"})})
                        except Exception:
                            pass
        except Exception:
            stop_event.set()

    async def send_loop():
        """Streams events from the subscriber queue to the client WebSocket."""
        try:
            # First send initial replay of missed events from in-memory history if requested
            if since_id > 0:
                missed = bus.get_history(since_id=since_id, filter_portfolio_id=portfolio_id, limit=25)
                for ev in missed:
                    await send({
                        "type": "websocket.send",
                        "text": json.dumps({
                            "event": ev.event_type,
                            "id": ev.id,
                            "data": ev.data,
                        }),
                    })

            while not stop_event.is_set():
                # Read from subscriber queue without blocking the asyncio loop
                event = await loop.run_in_executor(None, subscriber.get, 1.0)
                if event is not None:
                    await send({
                        "type": "websocket.send",
                        "text": json.dumps({
                            "event": event.event_type,
                            "id": event.id,
                            "data": event.data,
                            "dropped_count": subscriber.dropped_count,
                        }),
                    })
                elif not stop_event.is_set():
                    # Heartbeat ping every interval if idle: run db sync in executor to avoid SynchronousOnlyOperation
                    await loop.run_in_executor(None, bus.sync_unbroadcasted_trades, 10)
                    try:
                        await send({
                            "type": "websocket.send",
                            "text": json.dumps({"event": "ping", "type": "ping"}),
                        })
                    except Exception:
                        break
        except Exception as e:
            logger.debug(f"[WebSocketConsumer] Send loop terminated: {e}")
            stop_event.set()

    try:
        # Await initial connect event
        initial_msg = await receive()
        if initial_msg.get("type") != "websocket.connect":
            return

        # Accept the WebSocket handshake
        await send({"type": "websocket.accept"})

        # Run concurrent receive and send loops
        consumer_task = asyncio.create_task(receive_loop())
        sender_task = asyncio.create_task(send_loop())

        done, pending = await asyncio.wait(
            [consumer_task, sender_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
    except Exception as e:
        logger.debug(f"[WebSocketConsumer] Connection error: {e}")
    finally:
        stop_event.set()
        bus.unsubscribe(subscriber)
        try:
            await send({"type": "websocket.close", "code": 1000})
        except Exception:
            pass
