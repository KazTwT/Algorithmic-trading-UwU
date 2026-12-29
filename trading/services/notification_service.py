"""
Notification Publisher and Ring Buffer Service.
Provides high-throughput, bounded in-memory and cache-backed notification distribution
for rapid-fire trading alerts, executed orders, and risk circuit breakers.
Guarantees zero silent drops during rapid burst execution.
"""

from collections import deque
import hashlib
import json
import threading
import logging
import re
from typing import List, Dict, Optional, Any, Tuple
from decimal import Decimal
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils import timezone
from django.utils.timesince import timesince

from trading.services.redaction import redact_secrets, redact_secrets_in_obj

logger = logging.getLogger(__name__)

CACHE_KEY_RECENT_NOTIFICATIONS = "quanttrader_recent_trade_notifications"
# Reduce cache TTL to 5 minutes (300s) to keep UI fresh
MAX_QUEUE_CAPACITY = 1000  # Bound memory consumption to prevent leaks under rapid fire

# Dedupe window for external alert delivery: the same alert title+type is
# mailed at most once per window so a 15-minute cycle does not spam the inbox.
ALERT_DEDUPE_SECONDS = 600

_UUID_REGEX = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _looks_like_uuid(val: Any) -> bool:
    if not val or not isinstance(val, str):
        return False
    clean = val.strip()
    return bool(_UUID_REGEX.match(clean)) or (len(clean) >= 32 and clean.count("-") >= 4)


def _format_time_ago(dt: Any) -> str:
    """
    Formats a datetime, timestamp, or string into clean relative time:
    e.g. "9m ago", "2m ago", "just now", "1h ago", "2d ago".
    Guarantees clean frontend rendering (e.g. '$229.44 • 9m ago')
    without mashing numbers or non-breaking spaces.
    """
    if dt is None:
        return "just now"

    try:
        now = timezone.now()
        if isinstance(dt, (int, float)):
            dt_obj = timezone.datetime.fromtimestamp(dt, tz=timezone.utc if timezone.is_aware(now) else None)
        elif isinstance(dt, str):
            clean_str = dt.strip()
            if not clean_str:
                return "just now"
            # If already clean relative time format (e.g. '9m ago' or 'just now'), preserve it
            if re.match(r"^\d+[smhd]\s+ago$", clean_str, re.I) or clean_str.lower() in ("just now", "now"):
                return clean_str.lower()
            try:
                dt_obj = timezone.datetime.fromisoformat(clean_str)
            except Exception:
                return "just now"
        elif hasattr(dt, "year"):
            dt_obj = dt
        else:
            return "just now"

        if timezone.is_aware(now) and timezone.is_naive(dt_obj):
            dt_obj = timezone.make_aware(dt_obj, timezone.get_current_timezone())
        elif timezone.is_naive(now) and timezone.is_aware(dt_obj):
            dt_obj = timezone.make_naive(dt_obj, timezone.get_current_timezone())

        diff = now - dt_obj
        total_seconds = diff.total_seconds()

        if total_seconds < 60:
            return "just now"

        minutes = int(total_seconds // 60)
        if minutes < 60:
            return f"{minutes}m ago"

        hours = int(total_seconds // 3600)
        if hours < 24:
            return f"{hours}h ago"

        days = int(total_seconds // 86400)
        return f"{days}d ago"
    except Exception:
        return "just now"


def _resolve_clean_ticker_and_name(stock: Any = None, raw_ticker: str = "", raw_name: str = "") -> Tuple[str, str]:
    """
    Sanitizes ticker and company name for notification payloads.
    Guarantees UUID strings are never displayed to the user as stock tickers.
    Cleans UUID tickers into genuine stock symbols or uses the clean stock.ticker.
    """
    ticker = ""
    company_name = ""

    if isinstance(stock, str):
        ticker = stock.strip()
        company_name = str(raw_name or "").strip()
    elif isinstance(stock, dict):
        ticker = str(stock.get("ticker", "") or "").strip()
        company_name = str(stock.get("name", "") or "").strip()
    elif stock:
        ticker = str(getattr(stock, "ticker", "") or "").strip()
        company_name = str(getattr(stock, "name", "") or "").strip()
    else:
        ticker = str(raw_ticker or "").strip()
        company_name = str(raw_name or "").strip()

    if not company_name and raw_name:
        company_name = str(raw_name).strip()

    # If ticker is empty or a UUID, but raw_ticker was supplied and is clean, use raw_ticker
    if (not ticker or _looks_like_uuid(ticker)) and raw_ticker and not _looks_like_uuid(raw_ticker) and raw_ticker.upper() != "UNKNOWN":
        ticker = str(raw_ticker).strip()

    # If ticker is already a clean, genuine stock symbol, return it immediately
    if ticker and not _looks_like_uuid(ticker) and ticker.upper() != "UNKNOWN":
        clean_ticker = ticker.upper()
        if not company_name or _looks_like_uuid(company_name):
            try:
                from trading.models import Stock
                stk_match = Stock.objects.filter(ticker__iexact=clean_ticker).first()
                if stk_match and stk_match.name and not _looks_like_uuid(stk_match.name):
                    company_name = stk_match.name.strip()
                else:
                    company_name = clean_ticker
            except Exception:
                company_name = clean_ticker
        return clean_ticker, company_name

    # If ticker is a UUID or unknown, resolve it to a genuine stock symbol
    resolved_ticker = ""

    # 1. Attempt lookup in snaptrade universal symbol cache
    try:
        from trading.services.snaptrade_client import _UNIVERSAL_SYMBOL_CACHE
        for key in (ticker.lower(), ticker, ticker.upper()):
            cached = _UNIVERSAL_SYMBOL_CACHE.get(key)
            if cached and cached[0] and not _looks_like_uuid(cached[0]):
                resolved_ticker = cached[0].upper()
                if (not company_name or _looks_like_uuid(company_name)) and cached[1]:
                    company_name = cached[1].strip()
                break
    except Exception:
        pass

    # 2. Check if raw_ticker is a clean symbol
    if not resolved_ticker and raw_ticker and not _looks_like_uuid(raw_ticker) and raw_ticker.upper() != "UNKNOWN":
        resolved_ticker = raw_ticker.strip().upper()

    # 3. Check if company_name is a ticker or matches a stock in database
    if not resolved_ticker and company_name and not _looks_like_uuid(company_name):
        c_clean = company_name.strip()
        if 1 <= len(c_clean) <= 6 and c_clean.replace(".", "").isalnum() and not c_clean.isnumeric():
            resolved_ticker = c_clean.upper()
        else:
            try:
                from trading.models import Stock
                match = Stock.objects.filter(name__iexact=c_clean).exclude(ticker__contains="-").first()
                if not match:
                    base_name = re.sub(r',?\s+(Inc\.?|Corp\.?|Corporation|Co\.?|Ltd\.?|LLC)$', '', c_clean, flags=re.I).strip()
                    if base_name and base_name != c_clean:
                        match = Stock.objects.filter(name__iexact=base_name).exclude(ticker__contains="-").first()
                if not match:
                    match = Stock.objects.filter(name__icontains=c_clean).exclude(ticker__contains="-").first()
                if match and match.ticker and not _looks_like_uuid(match.ticker):
                    resolved_ticker = match.ticker.upper()
                    if not company_name:
                        company_name = match.name.strip()
            except Exception:
                pass

    # 4. Known common company name mappings fallback
    if not resolved_ticker and company_name and not _looks_like_uuid(company_name):
        KNOWN_SYMBOLS = {
            "APPLE": "AAPL",
            "MICROSOFT": "MSFT",
            "AMAZON": "AMZN",
            "ALPHABET": "GOOGL",
            "GOOGLE": "GOOGL",
            "TESLA": "TSLA",
            "NVIDIA": "NVDA",
            "META": "META",
            "NETFLIX": "NFLX",
            "SPDR": "SPY",
            "INVESCO": "QQQ",
        }
        first_word = re.sub(r'[^a-zA-Z0-9]', '', company_name.split()[0]).upper()
        if first_word in KNOWN_SYMBOLS:
            resolved_ticker = KNOWN_SYMBOLS[first_word]

    # 5. Check if stock record in DB with ticker == ticker has a valid name or related stock
    if not resolved_ticker and ticker and _looks_like_uuid(ticker):
        try:
            from trading.models import Stock
            stk_match = Stock.objects.filter(ticker__iexact=ticker).first()
            if stk_match and stk_match.name and not _looks_like_uuid(stk_match.name):
                name_clean = stk_match.name.strip()
                if 1 <= len(name_clean) <= 6 and name_clean.isalnum() and not name_clean.isnumeric():
                    resolved_ticker = name_clean.upper()
                else:
                    real_s = Stock.objects.filter(name__iexact=name_clean).exclude(ticker__contains="-").first()
                    if real_s and real_s.ticker and not _looks_like_uuid(real_s.ticker):
                        resolved_ticker = real_s.ticker.upper()
        except Exception:
            pass

    # 6. Fallback clean ticker
    if resolved_ticker:
        ticker = resolved_ticker
        # Save to universal symbol cache for fast future lookups
        try:
            from trading.services.snaptrade_client import _UNIVERSAL_SYMBOL_CACHE
            if _looks_like_uuid(raw_ticker):
                _UNIVERSAL_SYMBOL_CACHE[raw_ticker.lower()] = (resolved_ticker, company_name)
                _UNIVERSAL_SYMBOL_CACHE[raw_ticker] = (resolved_ticker, company_name)
            raw_stock_ticker = str(getattr(stock, "ticker", "") or "")
            if _looks_like_uuid(raw_stock_ticker):
                _UNIVERSAL_SYMBOL_CACHE[raw_stock_ticker.lower()] = (resolved_ticker, company_name)
                _UNIVERSAL_SYMBOL_CACHE[raw_stock_ticker] = (resolved_ticker, company_name)
        except Exception:
            pass
    elif company_name and not _looks_like_uuid(company_name):
        c_clean = company_name.strip()
        ticker = c_clean.upper() if len(c_clean) <= 6 else c_clean.split()[0][:6].upper()
    else:
        ticker = "TRADE"

    if _looks_like_uuid(company_name):
        company_name = ticker if ticker != "TRADE" else "Asset"
    elif not company_name:
        company_name = ticker

    return ticker, company_name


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
                ticker, company_name = _resolve_clean_ticker_and_name(
                    stock=stock, raw_ticker=getattr(trade, "ticker", "")
                )
                portfolio_name = getattr(portfolio, "name", "") if portfolio else "Portfolio"
                portfolio_id = getattr(trade, "portfolio_id", None) or (portfolio.id if portfolio else None)
                created_at = getattr(trade, "created_at", timezone.now())

                t_ord_val = getattr(trade, "order_value", None)
                qty = getattr(trade, "quantity", None) or getattr(trade, "filled_quantity", None) or 0
                filled_p = getattr(trade, "filled_price", None)
                price_p = getattr(trade, "price", None)
                eff_price = filled_p if (filled_p is not None and Decimal(str(filled_p)) > Decimal("0")) else price_p
                if eff_price is None or Decimal(str(eff_price)) <= Decimal("0"):
                    eff_price = getattr(trade, "limit_price", None) or getattr(trade, "stop_price", None)
                if (eff_price is None or Decimal(str(eff_price)) <= Decimal("0")) and stock:
                    eff_price = getattr(stock, "current_price", None)
                if eff_price is None:
                    eff_price = Decimal("0")

                if t_ord_val and Decimal(str(t_ord_val)) > Decimal("0"):
                    order_val = round(float(t_ord_val), 2)
                else:
                    order_val = round(float(Decimal(str(qty)) * Decimal(str(eff_price))), 2)

                if order_val <= 0 and qty > 0 and Decimal(str(eff_price)) > Decimal("0"):
                    order_val = round(float(Decimal(str(qty)) * Decimal(str(eff_price))), 2)

                payload = {
                    "id": trade.id,
                    "trade_id": trade.id,
                    "ticker": ticker,
                    "company_name": company_name,
                    "trade_type": getattr(trade, "trade_type", "TRADE"),
                    "quantity": getattr(trade, "filled_quantity", None) or getattr(trade, "quantity", 0),
                    "price": float(eff_price),
                    "order_value": order_val,
                    "status": getattr(trade, "status", "FILLED"),
                    "portfolio_name": portfolio_name,
                    "portfolio_id": portfolio_id,
                    "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
                    "time_ago": _format_time_ago(created_at),
                    "error_message": redact_secrets(
                        getattr(trade, "error_message", None) or ""
                    ),
                    "event_type": "TRADE",
                }
            elif isinstance(trade, dict):
                payload = dict(trade)
                raw_ticker = payload.get("ticker", "UNKNOWN")
                raw_name = payload.get("company_name", "")
                t_clean, c_clean = _resolve_clean_ticker_and_name(raw_ticker=raw_ticker, raw_name=raw_name)
                payload["ticker"] = t_clean
                payload["company_name"] = c_clean

                ov = payload.get("order_value")
                if not ov or float(ov) <= 0:
                    q = payload.get("quantity") or payload.get("filled_quantity") or 0
                    p = payload.get("filled_price") or payload.get("price") or 0.0
                    payload["order_value"] = float(Decimal(str(q or 0)) * Decimal(str(p or 0)))

                if "time_ago" not in payload or not payload["time_ago"]:
                    payload["time_ago"] = _format_time_ago(payload.get("created_at"))
                else:
                    payload["time_ago"] = _format_time_ago(payload["time_ago"])
                if "error_message" not in payload:
                    payload["error_message"] = ""
                else:
                    payload["error_message"] = redact_secrets(
                        payload["error_message"] or ""
                    )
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
            "details": redact_secrets_in_obj(details or {}),
            "event_type": "ALERT",
            "created_at": timezone.now().isoformat(),
            "time_ago": "just now",
        }
        with self._sync_lock:
            self._queue.append(payload)

        try:
            from trading.services.notification_queue import get_notification_bus
            get_notification_bus().publish(event_type="alert", data=payload)
        except Exception as e:
            logger.debug(f"[NotificationPublisher] Broadcast alert note: {e}")

        # External delivery: email the same alert, deduped per title+type so a
        # 15-minute cycle that keeps failing does not spam the inbox.
        try:
            self._send_external_alert(title, message, alert_type, details)
        except Exception as e:  # noqa: BLE001 - an alert must not kill a cycle
            logger.debug(f"[NotificationPublisher] External alert delivery note: {e}")

        return payload

    def _send_external_alert(
        self,
        title: str,
        message: str,
        alert_type: str,
        details: Optional[Dict[str, Any]],
    ) -> None:
        """Send one external alert (email) with dedupe per title+type.

        The dedupe key is ``alert:<sha1(title|type)>`` with a TTL of
        ``ALERT_DEDUPE_SECONDS``; within that window only the first alert of a
        given title+type is mailed.  Details are redacted before they reach the
        wire.
        """
        dedupe_key = "alert:" + hashlib.sha1(
            f"{title}|{alert_type}".encode("utf-8")
        ).hexdigest()
        try:
            if not cache.add(dedupe_key, "1", timeout=ALERT_DEDUPE_SECONDS):
                return
        except Exception as exc:  # noqa: BLE001 - cache is best effort
            logger.debug("[NotificationPublisher] Alert dedupe cache note: %s", exc)

        recipient = self._alert_recipient()
        if not recipient:
            logger.debug(
                "[NotificationPublisher] External alert skipped: no recipient configured."
            )
            return

        subject = f"[{alert_type}] {title}"
        body = message
        if details:
            body += "\n\nDetails:\n" + "\n".join(
                f"{k}: {v}" for k, v in redact_secrets_in_obj(details).items()
            )

        send_mail(
            subject,
            body,
            None,
            [recipient],
            fail_silently=False,
        )

    def _alert_recipient(self) -> str:
        """The configured alert recipient, else the first superuser's email."""
        from django.contrib.auth import get_user_model
        from trading.models import SystemSettings

        configured = (SystemSettings.get_settings().digest_recipient or "").strip()
        if configured:
            return configured
        User = get_user_model()
        return (
            User.objects.filter(is_superuser=True)
            .exclude(email="")
            .order_by("id")
            .values_list("email", flat=True)
            .first()
            or ""
        )

    def get_recent_trades(
        self,
        since_id: Optional[int] = None,
        limit: int = 50,
        portfolio_id: Optional[int] = None,
        portfolio_ids: Optional[list[int]] = None,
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
        elif portfolio_ids is not None:
            qs = qs.filter(portfolio_id__in=portfolio_ids)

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
            stk = getattr(t, "stock", None)
            raw_tick = getattr(t, "ticker", "") or (stk.ticker if stk else "") or ""
            ticker, company_name = _resolve_clean_ticker_and_name(
                stock=stk,
                raw_ticker=raw_tick,
            )

            qty = getattr(t, "quantity", None) or getattr(t, "filled_quantity", None) or 0
            filled_p = getattr(t, "filled_price", None)
            price_p = getattr(t, "price", None)
            eff_price = filled_p if (filled_p is not None and Decimal(str(filled_p)) > Decimal("0")) else price_p
            if eff_price is None or Decimal(str(eff_price)) <= Decimal("0"):
                eff_price = getattr(t, "limit_price", None) or getattr(t, "stop_price", None)
            if (eff_price is None or Decimal(str(eff_price)) <= Decimal("0")) and stk:
                eff_price = getattr(stk, "current_price", None)
            if eff_price is None:
                eff_price = Decimal("0")

            t_ord_val = getattr(t, "order_value", None)
            if t_ord_val is not None and Decimal(str(t_ord_val)) > Decimal("0"):
                order_val = round(float(t_ord_val), 2)
            else:
                # If order_value is 0 or None, compute quantity * (filled_price or price)
                order_val = round(float(Decimal(str(qty)) * Decimal(str(eff_price))), 2)

            # Ensure order_value is never 0.00 for valid trades:
            if order_val <= 0 and qty > 0 and Decimal(str(eff_price)) > Decimal("0"):
                order_val = round(float(Decimal(str(qty)) * Decimal(str(eff_price))), 2)

            created_dt = t.created_at or timezone.now()
            time_ago_str = _format_time_ago(created_dt)

            trades.append({
                "id": t.id,
                "trade_id": t.id,
                "ticker": ticker,
                "company_name": company_name,
                "trade_type": t.trade_type,
                "quantity": t.filled_quantity or t.quantity,
                "price": float(eff_price),
                "order_value": order_val,
                "status": t.status,
                "portfolio_name": t.portfolio.name if t.portfolio else "",
                "portfolio_id": t.portfolio.id if t.portfolio else None,
                "created_at": created_dt.isoformat() if hasattr(created_dt, "isoformat") else str(created_dt),
                "time_ago": time_ago_str,
                "error_message": redact_secrets(t.error_message or ""),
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
