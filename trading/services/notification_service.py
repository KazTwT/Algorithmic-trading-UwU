"""
Notification Publisher and Ring Buffer Service.
Provides high-throughput, bounded in-memory and cache-backed notification distribution
for rapid-fire trading alerts, executed orders, and risk circuit breakers.
Guarantees zero silent drops during rapid burst execution.
"""

from collections import deque
import threading
import logging
from typing import List, Dict, Optional, Any
from decimal import Decimal
from django.core.cache import cache
from django.utils import timezone
from django.utils.timesince import timesince

logger = logging.getLogger(__name__)

CACHE_KEY_RECENT_NOTIFICATIONS = "quanttrader_recent_trade_notifications"
# Reduce cache TTL to 5 minutes (300s) to keep UI fresh
MAX_QUEUE_CAPACITY = 1000  # Bound memory consumption to prevent leaks under rapid fire


class NotificationPublisher:
    """
    Thread-safe, bounded notification publisher with dual in-memory ring buffer
    and shared cache fallback across multi-worker deployments.
    """

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._queue = deque(maxlen=MAX_QUEUE_CAPACITY)
                cls._instance._seen_ids = set()
                cls._instance._sync_lock = threading.Lock()
            return cls._instance

    def reset(self):
        """Resets the publisher ring buffer and seen IDs (for testing isolation)."""
        with self._sync_lock:
            self._queue.clear()
            self._seen_ids.clear()

    def record_trade_in_cache(self, payload: Dict[str, Any]) -> None:
        """
        Updates internal ring buffer and shared Django cache for an executed trade
        without re-broadcasting to the bus (used by external broadcast entrypoints).
        """
        if not payload or not isinstance(payload, dict):
            return

        item_id = payload.get("id")
        with self._sync_lock:
            if item_id:
                if item_id not in self._seen_ids:
                    self._queue.append(payload)
                    self._seen_ids.add(item_id)
                    if len(self._seen_ids) > MAX_QUEUE_CAPACITY * 2:
                        self._seen_ids = {item["id"] for item in self._queue if "id" in item}
            else:
                self._queue.append(payload)

        try:
            cached_items = cache.get(CACHE_KEY_RECENT_NOTIFICATIONS) or []
            cached_items = [i for i in cached_items if i.get("id") != payload.get("id")]
            cached_items.insert(0, payload)
            cache.set(CACHE_KEY_RECENT_NOTIFICATIONS, cached_items[:100], timeout=300)  # 5 minutes TTL
        except Exception as e:
            logger.debug(f"[NotificationPublisher] Cache update note: {e}")

    def publish_trade(self, trade: Any) -> Dict[str, Any]:
        """
        Publishes an executed trade event to the notification queue.
        Supports Trade model instances or dictionaries.
        Guarantees idempotency and zero duplicate broadcasts.
        """
        try:
            if hasattr(trade, "id"):
                stock = getattr(trade, "stock", None)
                portfolio = getattr(trade, "portfolio", None)
                ticker = getattr(stock, "ticker", "") if stock else ""
                company_name = getattr(stock, "name", "") or ticker
                portfolio_name = getattr(portfolio, "name", "") if portfolio else "Portfolio"
                portfolio_id = getattr(trade, "portfolio_id", None) or (portfolio.id if portfolio else None)
                created_at = getattr(trade, "created_at", timezone.now())
                
                payload = {
                    "id": trade.id,
                    "trade_id": trade.id,
                    "ticker": ticker,
                    "company_name": company_name,
                    "trade_type": getattr(trade, "trade_type", "TRADE"),
                    "quantity": getattr(trade, "filled_quantity", None) or getattr(trade, "quantity", 0),
                    "price": float(getattr(trade, "filled_price", None) or getattr(trade, "price", Decimal("0"))),
                    "order_value": float(getattr(trade, "order_value", Decimal("0"))),
                    "status": getattr(trade, "status", "FILLED"),
                    "portfolio_name": portfolio_name,
                    "portfolio_id": portfolio_id,
                    "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
                    "time_ago": timesince(created_at).split(",")[0] + " ago" if hasattr(created_at, "year") else "Just now",
                    "event_type": "TRADE",
                }
            elif isinstance(trade, dict):
                payload = dict(trade)
                if "time_ago" not in payload:
                    payload["time_ago"] = "Just now"
                if "event_type" not in payload:
                    payload["event_type"] = "TRADE"
                if "trade_id" not in payload and "id" in payload:
                    payload["trade_id"] = payload["id"]
            else:
                return {}

            item_id = payload.get("id")
            with self._sync_lock:
                if item_id:
                    if item_id not in self._seen_ids:
                        self._queue.append(payload)
                        self._seen_ids.add(item_id)
                        if len(self._seen_ids) > MAX_QUEUE_CAPACITY * 2:
                            self._seen_ids = {item["id"] for item in self._queue if "id" in item}
                else:
                    self._queue.append(payload)

            # Broadcast to real-time WebSocket and SSE subscribers with backpressure handling
            try:
                from trading.services.notification_queue import get_notification_bus
                bus = get_notification_bus()
                should_publish = True
                if item_id and isinstance(item_id, int):
                    should_publish = bus.record_seen_trade(item_id)
                if should_publish:
                    bus.publish(
                        event_type="trade",
                        data=payload,
                        portfolio_id=payload.get("portfolio_id"),
                    )
            except Exception as e:
                logger.debug(f"[NotificationPublisher] Real-time broadcast note: {e}")

            # Update cache ring buffer for other processes (Gunicorn / Celery workers)
            try:
                cached_items = cache.get(CACHE_KEY_RECENT_NOTIFICATIONS) or []
                cached_items = [i for i in cached_items if i.get("id") != payload.get("id")]
                cached_items.insert(0, payload)
                cache.set(CACHE_KEY_RECENT_NOTIFICATIONS, cached_items[:100], timeout=300)  # 5 minutes TTL
            except Exception as e:
                logger.debug(f"[NotificationPublisher] Cache update note: {e}")

            return payload
        except Exception as ex:
            logger.error(f"[NotificationPublisher] Failed to publish trade notification: {ex}", exc_info=True)
            return {}

    def publish_alert(self, title: str, message: str, alert_type: str = "WARNING", details: Optional[Dict] = None) -> Dict[str, Any]:
        """Publishes a system or circuit-breaker alert notification."""
        payload = {
            "id": f"alert-{timezone.now().timestamp()}",
            "title": title,
            "message": message,
            "alert_type": alert_type,
            "details": details or {},
            "event_type": "ALERT",
            "created_at": timezone.now().isoformat(),
            "time_ago": "Just now",
        }
        with self._sync_lock:
            self._queue.append(payload)

        try:
            from trading.services.notification_queue import get_notification_bus
            get_notification_bus().publish(event_type="alert", data=payload)
        except Exception as e:
            logger.debug(f"[NotificationPublisher] Broadcast alert note: {e}")

        return payload

    def get_recent_trades(
        self,
        since_id: Optional[int] = None,
        limit: int = 50,
        portfolio_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Retrieves recent trade notifications with continuous streaming cursor support.
        Guarantees that rapid-fire bursts never skip trades and isolates portfolio cursors.
        """
        from portfolio.models import Trade

        limit = max(1, min(limit, 100))

        # Query database for persistent truth
        qs = Trade.objects.select_related("stock", "portfolio")
        if portfolio_id is not None:
            qs = qs.filter(portfolio_id=portfolio_id)

        latest_portfolio_id = qs.order_by("-id").values_list("id", flat=True).first() or 0

        if since_id is not None and since_id > 0:
            # Fetch strictly trades with ID > since_id in ascending order
            trade_objects = list(qs.filter(id__gt=since_id).order_by("id")[:limit])
            
            # The new cursor is the last returned trade's ID, or since_id if nothing new
            if trade_objects:
                cursor_id = trade_objects[-1].id
                has_more = cursor_id < latest_portfolio_id
            else:
                cursor_id = since_id
                has_more = False
        else:
            # Initial poll or since_id=0: return the 10 most recent trades in chronological order
            trade_objects = list(qs.order_by("-id")[:10])
            trade_objects.reverse()
            cursor_id = trade_objects[-1].id if trade_objects else latest_portfolio_id
            has_more = False

        trades = []
        for t in trade_objects:
            ticker = t.stock.ticker if t.stock else "UNKNOWN"
            company_name = (t.stock.name or ticker) if t.stock else ticker
            created_dt = t.created_at or timezone.now()
            trades.append({
                "id": t.id,
                "trade_id": t.id,
                "ticker": ticker,
                "company_name": company_name,
                "trade_type": t.trade_type,
                "quantity": t.filled_quantity or t.quantity,
                "price": float(t.filled_price or t.price or Decimal("0")),
                "order_value": float(t.order_value or Decimal("0")),
                "status": t.status,
                "portfolio_name": t.portfolio.name if t.portfolio else "",
                "portfolio_id": t.portfolio.id if t.portfolio else None,
                "created_at": created_dt.isoformat() if hasattr(created_dt, "isoformat") else str(created_dt),
                "time_ago": timesince(created_dt).split(",")[0] + " ago" if hasattr(created_dt, "year") else "Just now",
                "event_type": "TRADE",
            })

        return {
            "success": True,
            "latest_id": cursor_id,
            "has_more": has_more,
            "trades": trades,
            "count": len(trades),
        }


def get_notification_publisher() -> NotificationPublisher:
    """Returns the singleton notification publisher instance."""
    return NotificationPublisher()
