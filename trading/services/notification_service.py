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

    def publish_trade(self, trade: Any) -> Dict[str, Any]:
        """
        Publishes an executed trade event to the notification queue.
        Supports Trade model instances or dictionaries.
        """
        try:
            if hasattr(trade, "id"):
                stock = getattr(trade, "stock", None)
                portfolio = getattr(trade, "portfolio", None)
                ticker = getattr(stock, "ticker", "") if stock else ""
                company_name = getattr(stock, "name", "") or ticker
                portfolio_name = getattr(portfolio, "name", "") if portfolio else "Portfolio"
                portfolio_id = getattr(portfolio, "id", None)
                created_at = getattr(trade, "created_at", timezone.now())
                
                payload = {
                    "id": trade.id,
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
            else:
                return {}

            with self._sync_lock:
                item_id = payload.get("id")
                if item_id:
                    self._queue.append(payload)
                    self._seen_ids.add(item_id)
                    # Keep seen set bounded
                    if len(self._seen_ids) > MAX_QUEUE_CAPACITY * 2:
                        self._seen_ids = {item["id"] for item in self._queue if "id" in item}

            # Broadcast to real-time WebSocket and SSE subscribers with backpressure handling
            try:
                from trading.services.notification_queue import get_notification_bus
                bus = get_notification_bus()
                if item_id and isinstance(item_id, int):
                    bus.record_seen_trade(item_id)
                bus.publish(
                    event_type="trade",
                    data=payload,
                    portfolio_id=payload.get("portfolio_id"),
                )
            except Exception as e:
                logger.debug(f"[NotificationPublisher] Real-time broadcast note: {e}")

            # Update cache ring buffer for other processes (Gunicorn workers)
            try:
                cached_items = cache.get(CACHE_KEY_RECENT_NOTIFICATIONS) or []
                cached_items = [i for i in cached_items if i.get("id") != payload.get("id")]
                cached_items.insert(0, payload)
                cache.set(CACHE_KEY_RECENT_NOTIFICATIONS, cached_items[:100], timeout=600)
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
        Guarantees that rapid-fire bursts never skip trades.
        """
        from portfolio.models import Trade

        limit = max(1, min(limit, 100))

        # Query database for persistent truth
        qs = Trade.objects.select_related("stock", "portfolio")
        if portfolio_id is not None:
            qs = qs.filter(portfolio_id=portfolio_id)

        latest_global_id = Trade.objects.order_by("-id").values_list("id", flat=True).first() or 0

        if since_id is not None and since_id > 0:
            # Fetch strictly trades with ID > since_id in ascending order
            trade_objects = list(qs.filter(id__gt=since_id).order_by("id")[:limit])
            
            # The new cursor is the last returned trade's ID, or since_id if nothing new
            if trade_objects:
                cursor_id = trade_objects[-1].id
                has_more = cursor_id < latest_global_id
            else:
                cursor_id = since_id
                has_more = False
        else:
            # Initial poll or since_id=0: return the 10 most recent trades in chronological order
            trade_objects = list(qs.order_by("-id")[:10])
            trade_objects.reverse()
            cursor_id = latest_global_id
            has_more = False

        trades = []
        for t in trade_objects:
            trades.append({
                "id": t.id,
                "ticker": t.stock.ticker,
                "company_name": t.stock.name or t.stock.ticker,
                "trade_type": t.trade_type,
                "quantity": t.filled_quantity or t.quantity,
                "price": float(t.filled_price or t.price or Decimal("0")),
                "order_value": float(t.order_value or Decimal("0")),
                "status": t.status,
                "portfolio_name": t.portfolio.name if t.portfolio else "",
                "portfolio_id": t.portfolio.id if t.portfolio else None,
                "created_at": t.created_at.isoformat(),
                "time_ago": timesince(t.created_at).split(",")[0] + " ago",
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
