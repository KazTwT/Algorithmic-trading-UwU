import json
import logging
import threading
import time
from collections import deque
from decimal import Decimal
from typing import Dict, List, Optional, Any, Set

from django.utils import timezone
from django.utils.timesince import timesince
from trading.services.notification_service import _resolve_clean_ticker_and_name

logger = logging.getLogger(__name__)


class NotificationEvent:
    """Represents an atomic, immutable notification event in the broadcast bus."""

    __slots__ = ("id", "event_type", "data", "timestamp", "portfolio_id")

    def __init__(
        self,
        event_id: int,
        event_type: str,
        data: Dict[str, Any],
        timestamp: Optional[float] = None,
        portfolio_id: Optional[int] = None,
    ):
        self.id = event_id
        self.event_type = event_type
        self.data = data
        self.timestamp = timestamp or time.time()
        self.portfolio_id = portfolio_id

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "event_type": self.event_type,
            "data": self.data,
            "timestamp": self.timestamp,
            "portfolio_id": self.portfolio_id,
        }

    def to_sse(self) -> str:
        """Serializes to Server-Sent Events (SSE) wire protocol format."""
        payload = json.dumps(self.data, default=str)
        return f"id: {self.id}\nevent: {self.event_type}\ndata: {payload}\n\n"

    def __repr__(self) -> str:
        return f"<NotificationEvent id={self.id} type={self.event_type} portfolio={self.portfolio_id}>"


class SubscriberQueue:
    """
    Thread-safe bounded FIFO queue for an individual subscriber.
    Implements active backpressure handling:
    1. Maximum bounded capacity (`maxsize`) to guarantee strict memory limits.
    2. 'Drop Oldest' policy: If slow consumer causes queue saturation, oldest event is
       evicted and dropped count is incremented, ensuring consumer receives newest updates.
    3. Coalescing: Optionally merges rapid-fire trade bursts into summary updates if flooded.
    4. Automatic portfolio filtering.
    """

    def __init__(
        self,
        maxsize: int = 100,
        filter_portfolio_id: Optional[int] = None,
        coalesce: bool = True,
    ):
        self.maxsize = max(10, maxsize)
        self.filter_portfolio_id = filter_portfolio_id
        self.coalesce = coalesce
        self._queue: deque = deque(maxlen=self.maxsize)
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._closed = False
        self.dropped_count = 0
        self.created_at = time.time()
        self.last_active_at = time.time()

    @property
    def is_closed(self) -> bool:
        return self._closed

    def qsize(self) -> int:
        with self._lock:
            return len(self._queue)

    def put(self, event: NotificationEvent) -> bool:
        """
        Enqueues an event non-blockingly.
        Applies portfolio filtering and backpressure eviction if queue is full.
        Returns True if event was enqueued or coalesced, False if filtered or queue closed.
        """
        if self._closed:
            return False

        # Filter by portfolio if subscriber requested specific portfolio stream
        if self.filter_portfolio_id is not None:
            if event.portfolio_id is not None and event.portfolio_id != self.filter_portfolio_id:
                return False

        with self._condition:
            if self._closed:
                return False

            self.last_active_at = time.time()

            # Coalesce identical consecutive updates (e.g. rapid-fire updates for same ticker)
            if self.coalesce and self._try_coalesce(event):
                self._condition.notify()
                return True

            # Backpressure handling: if saturated, evict oldest event
            if len(self._queue) >= self.maxsize:
                self._queue.popleft()
                self.dropped_count += 1

            self._queue.append(event)
            self._condition.notify()
            return True

    def _try_coalesce(self, event: NotificationEvent) -> bool:
        """
        Coalesce consecutive events if flooded.
        If last event is a batch or rapid-fire trade for same ticker, update it safely.
        Uses an isolated copy of data to avoid mutating shared history or other subscribers.
        """
        if not self._queue:
            return False

        last_event: NotificationEvent = self._queue[-1]
        if last_event.event_type == "trade" and event.event_type == "trade":
            last_data = last_event.data
            new_data = event.data
            # Coalesce identical ticker rapid updates
            if (
                isinstance(last_data, dict)
                and isinstance(new_data, dict)
                and last_data.get("ticker") == new_data.get("ticker")
                and last_data.get("trade_type") == new_data.get("trade_type")
                and last_data.get("portfolio_id") == new_data.get("portfolio_id")
            ):
                coalesced_data = dict(last_data)
                combined_qty = float(
                    coalesced_data.get("quantity", 0)
                ) + float(new_data.get("quantity", 0))
                combined_val = float(coalesced_data.get("order_value", 0.0)) + float(new_data.get("order_value", 0.0))
                coalesced_data["quantity"] = combined_qty
                coalesced_data["order_value"] = round(combined_val, 2)
                coalesced_data["price"] = new_data.get("price", coalesced_data.get("price"))
                coalesced_data["coalesced_count"] = coalesced_data.get("coalesced_count", 1) + 1
                
                self._queue[-1] = NotificationEvent(
                    event_id=last_event.id,
                    event_type=last_event.event_type,
                    data=coalesced_data,
                    timestamp=time.time(),
                    portfolio_id=last_event.portfolio_id,
                )
                return True

        return False

    def get(self, timeout: Optional[float] = None) -> Optional[NotificationEvent]:
        """
        Retrieves the next event from the queue, blocking up to `timeout` seconds.
        Returns None if timeout expires or queue is closed.
        """
        with self._condition:
            end_time = time.time() + timeout if timeout is not None else None

            while not self._queue and not self._closed:
                if timeout is not None:
                    remaining = end_time - time.time()
                    if remaining <= 0:
                        return None
                    self._condition.wait(remaining)
                else:
                    self._condition.wait()

            if self._closed and not self._queue:
                return None

            if self._queue:
                self.last_active_at = time.time()
                return self._queue.popleft()

            return None

    def get_nowait(self) -> Optional[NotificationEvent]:
        """Non-blocking retrieval of next event."""
        return self.get(timeout=0.0)

    def close(self):
        """Closes the subscriber queue and unblocks all waiting threads."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()


class NotificationBroadcastBus:
    """
    High-performance in-memory pub-sub broadcast bus.
    - Non-blocking O(1) event publication.
    - Bounded history ring buffer for fast client catch-up (reconnects) without hitting database.
    - Multi-subscriber fan-out with per-subscriber backpressure queues.
    - Automatic garbage collection of dead/closed subscribers.
    - Database trade synchronization bridge for multi-process environments (Gunicorn + CLI worker).
    """

    def __init__(self, max_history: int = 500):
        self.max_history = max_history
        self._history: deque = deque(maxlen=max_history)
        self._subscribers: Set[SubscriberQueue] = set()
        self._lock = threading.RLock()
        self._event_counter = 0
        self._last_polled_trade_id = 0
        self._seen_trade_ids: deque = deque(maxlen=2000)
        self._seen_trade_set: Set[int] = set()

        # Telemetry
        self._total_published = 0
        self._total_dropped = 0
        self._peak_subscribers = 0

    def publish(
        self,
        event_type: str,
        data: Dict[str, Any],
        portfolio_id: Optional[int] = None,
    ) -> NotificationEvent:
        """
        Publishes an event to all active subscribers and in-memory history.
        O(1) non-blocking dispatch. Prunes dead subscribers automatically.
        """
        with self._lock:
            self._event_counter += 1
            event = NotificationEvent(
                event_id=self._event_counter,
                event_type=event_type,
                data=data,
                timestamp=time.time(),
                portfolio_id=portfolio_id,
            )
            # Ensure data contains the event id for client correlation
            if isinstance(data, dict) and "event_id" not in data:
                data["event_id"] = self._event_counter

            self._history.append(event)
            self._total_published += 1

            dead_subs = []
            for sub in self._subscribers:
                if sub.is_closed:
                    dead_subs.append(sub)
                else:
                    try:
                        sub.put(event)
                    except Exception as e:
                        logger.debug(f"Error publishing to subscriber: {e}")
                        dead_subs.append(sub)

            # Prune dead subscribers
            for dead in dead_subs:
                self._subscribers.discard(dead)
                try:
                    dead.close()
                except Exception:
                    pass

            return event

    def subscribe(
        self,
        maxsize: int = 100,
        filter_portfolio_id: Optional[int] = None,
        coalesce: bool = True,
    ) -> SubscriberQueue:
        """Registers a new subscriber and returns its bounded queue."""
        sub = SubscriberQueue(
            maxsize=maxsize,
            filter_portfolio_id=filter_portfolio_id,
            coalesce=coalesce,
        )
        with self._lock:
            self._subscribers.add(sub)
            if len(self._subscribers) > self._peak_subscribers:
                self._peak_subscribers = len(self._subscribers)
        return sub

    def unsubscribe(self, sub: SubscriberQueue):
        """Safely unregisters and closes a subscriber."""
        with self._lock:
            self._subscribers.discard(sub)
        try:
            sub.close()
        except Exception:
            pass

    def get_history(
        self,
        since_id: int = 0,
        filter_portfolio_id: Optional[int] = None,
        limit: int = 50,
    ) -> List[NotificationEvent]:
        """
        Retrieves recent events from in-memory history without querying database.
        Sub-millisecond latency.
        """
        with self._lock:
            results = []
            for event in self._history:
                if event.id > since_id:
                    if filter_portfolio_id is None or event.portfolio_id == filter_portfolio_id:
                        results.append(event)
                        if len(results) >= limit:
                            break
            return results

    def record_seen_trade(self, trade_id: int) -> bool:
        """
        Tracks trade ID to prevent duplicate broadcasts.
        Returns True if newly seen, False if already seen.
        """
        with self._lock:
            if trade_id in self._seen_trade_set:
                return False
            self._seen_trade_set.add(trade_id)
            if len(self._seen_trade_ids) >= self._seen_trade_ids.maxlen:
                oldest = self._seen_trade_ids.popleft()
                self._seen_trade_set.discard(oldest)
            self._seen_trade_ids.append(trade_id)
            if trade_id > self._last_polled_trade_id:
                self._last_polled_trade_id = trade_id
            return True

    def sync_unbroadcasted_trades(self, limit: int = 50) -> int:
        """
        Scans SQLite/Postgres for trades executed by external processes (e.g. run_autotrader daemon),
        and publishes them to the in-memory bus so connected SSE/WebSocket clients receive them immediately.
        """
        try:
            from portfolio.models import Trade

            if self._last_polled_trade_id == 0:
                # Initialize to current max ID so we don't spam history on first boot
                max_id = Trade.objects.order_by("-id").values_list("id", flat=True).first() or 0
                self._last_polled_trade_id = max_id
                return 0

            new_trades = list(
                Trade.objects.filter(id__gt=self._last_polled_trade_id)
                .select_related("stock", "portfolio")
                .order_by("id")[:limit]
            )

            broadcast_count = 0
            for trade in new_trades:
                if trade.id > self._last_polled_trade_id:
                    self._last_polled_trade_id = trade.id
                if self.record_seen_trade(trade.id):
                    self.publish(
                        event_type="trade",
                        data=format_trade_payload(trade),
                        portfolio_id=trade.portfolio_id,
                    )
                    broadcast_count += 1

            return broadcast_count
        except Exception as e:
            logger.debug(f"[NotificationBus] Error syncing external trades: {e}")
            return 0

    def get_stats(self) -> Dict[str, Any]:
        """Returns real-time telemetry on subscriber count, buffer depth, and dropped events."""
        with self._lock:
            active_subs = len(self._subscribers)
            total_dropped = sum(s.dropped_count for s in self._subscribers)
            return {
                "active_subscribers": active_subs,
                "peak_subscribers": self._peak_subscribers,
                "history_buffer_size": len(self._history),
                "history_buffer_capacity": self.max_history,
                "total_published": self._total_published,
                "total_dropped_events": total_dropped,
                "last_event_id": self._event_counter,
                "last_polled_trade_id": self._last_polled_trade_id,
            }

    def reset(self):
        """Resets bus state (primarily for isolated test cases)."""
        with self._lock:
            for sub in list(self._subscribers):
                try:
                    sub.close()
                except Exception:
                    pass
            self._subscribers.clear()
            self._history.clear()
            self._seen_trade_ids.clear()
            self._seen_trade_set.clear()
            self._event_counter = 0
            self._last_polled_trade_id = 0
            self._total_published = 0
            self._total_dropped = 0
            self._peak_subscribers = 0


# Singleton global broadcast bus
_global_bus = NotificationBroadcastBus()


def get_notification_bus() -> NotificationBroadcastBus:
    """Returns the singleton instance of the NotificationBroadcastBus."""
    return _global_bus


def format_trade_payload(trade: Any) -> Dict[str, Any]:
    """Serializes a Trade model instance into a JSON-serializable dictionary."""
    if isinstance(trade, dict):
        payload = dict(trade)
        raw_ticker = payload.get("ticker", "UNKNOWN")
        raw_name = payload.get("company_name", "")
        t_clean, c_clean = _resolve_clean_ticker_and_name(raw_ticker=raw_ticker, raw_name=raw_name)
        payload["ticker"] = t_clean
        payload["company_name"] = c_clean
        ov = payload.get("order_value")
        if not ov or float(ov) <= 0:
            q = payload.get("quantity") or 0
            p = payload.get("price") or 0.0
            payload["order_value"] = float(Decimal(str(q or 0)) * Decimal(str(p or 0)))
        return payload

    stock = getattr(trade, "stock", None)
    portfolio = getattr(trade, "portfolio", None)
    ticker, company_name = _resolve_clean_ticker_and_name(
        stock=stock, raw_ticker=getattr(trade, "ticker", "UNKNOWN")
    )
    portfolio_name = getattr(portfolio, "name", "Portfolio") if portfolio else "Portfolio"
    portfolio_id = getattr(trade, "portfolio_id", None) or (portfolio.id if portfolio else None)

    qty = getattr(trade, "filled_quantity", None) or getattr(trade, "quantity", 0) or 0
    price_val = getattr(trade, "filled_price", None) or getattr(trade, "price", Decimal("0.00")) or Decimal("0.00")
    t_ord_val = getattr(trade, "order_value", None)
    order_val = (
        float(t_ord_val)
        if (t_ord_val and t_ord_val > Decimal("0"))
        else float(
            Decimal(str(getattr(trade, "quantity", 0) or 0))
            * Decimal(str(getattr(trade, "filled_price", None) or getattr(trade, "price", None) or Decimal("0")))
        )
    )

    created_dt = getattr(trade, "created_at", None) or timezone.now()
    try:
        time_ago_str = timesince(created_dt).split(",")[0] + " ago"
    except Exception:
        time_ago_str = "Just now"

    return {
        "id": trade.id,
        "trade_id": trade.id,
        "ticker": ticker,
        "company_name": company_name,
        "trade_type": getattr(trade, "trade_type", "TRADE"),
        "quantity": float(qty),
        "price": float(price_val),
        "order_value": float(order_val),
        "status": getattr(trade, "status", "FILLED"),
        "portfolio_id": portfolio_id,
        "portfolio_name": portfolio_name,
        "created_at": created_dt.isoformat() if hasattr(created_dt, "isoformat") else str(created_dt),
        "time_ago": time_ago_str,
        "event_type": "TRADE",
    }


def broadcast_trade(trade: Any, event_type: str = "trade") -> Optional[NotificationEvent]:
    """
    Standard entrypoint for broadcasting trade events across the platform.
    Ensures idempotency (no duplicate broadcasts for the same trade ID).
    Keeps NotificationPublisher cache ring buffer in sync.
    """
    if not trade or not getattr(trade, "id", None):
        return None

    bus = get_notification_bus()
    if not bus.record_seen_trade(trade.id):
        # Already broadcasted to bus
        return None

    payload = format_trade_payload(trade)
    event = bus.publish(
        event_type=event_type,
        data=payload,
        portfolio_id=getattr(trade, "portfolio_id", None),
    )

    # Sync cache ring buffer without re-broadcasting
    try:
        from trading.services.notification_service import get_notification_publisher
        publisher = get_notification_publisher()
        publisher.record_trade_in_cache(payload)
    except Exception as e:
        logger.debug(f"[broadcast_trade] Publisher cache sync note: {e}")

    return event
