"""
Alpaca Trading & Market Data API Integration.
Provides direct REST and WebSocket connectivity to Alpaca Markets (Paper and Live),
supporting standard order types (Market, Limit, Stop, Stop Limit, Trailing Stop, Bracket OCO/OTO),
rate-limit resilience (HTTP 429 with exponential backoff), and pluggable exchange mock for offline replay.
"""

import json
import time
import math
import uuid
import logging
import urllib.request
import urllib.error
from decimal import Decimal
from typing import Dict, List, Optional, Any, Tuple, Callable

from decouple import config

try:
    from django.utils import timezone
except (ImportError, Exception):
    import datetime
    class _FallbackTimezone:
        @staticmethod
        def now():
            return datetime.datetime.now(datetime.timezone.utc)
    timezone = _FallbackTimezone()

try:
    from portfolio.models import Portfolio, Position, Trade
    from trading.models import Stock
except (ImportError, Exception):
    Portfolio = Any  # type: ignore
    Position = Any  # type: ignore
    Trade = Any  # type: ignore
    Stock = Any  # type: ignore

logger = logging.getLogger(__name__)

from trading.services.process_lock import portfolio_sync_lock  # noqa: E402
from trading.services.broker_errors import BrokerOrderStatusError  # noqa: E402

# Alpaca API Default Endpoints
ALPACA_PAPER_BASE_URL = "https://paper-api.alpaca.markets/v2"
ALPACA_LIVE_BASE_URL = "https://api.alpaca.markets/v2"
ALPACA_DATA_BASE_URL = "https://data.alpaca.markets/v2"


def _quantity_str(qty: Any) -> str:
    """Serialise a share count without dropping fractional units."""
    value = Decimal(str(qty)).normalize()
    return format(value, "f")


class AlpacaAPIError(Exception):
    """Base exception for Alpaca API errors."""
    def __init__(self, message: str, status_code: Optional[int] = None, error_code: Optional[int] = None, response_body: Optional[Any] = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.response_body = response_body


class AlpacaRateLimitError(AlpacaAPIError):
    """Raised when Alpaca returns HTTP 429 Too Many Requests."""
    def __init__(self, message: str, retry_after: float = 1.0, **kwargs):
        super().__init__(message, status_code=429, **kwargs)
        self.retry_after = retry_after


class AlpacaUnprocessableError(AlpacaAPIError):
    """Raised on HTTP 422 (e.g. buying power, PDT violation, lot size, market closed)."""
    def __init__(self, message: str, **kwargs):
        super().__init__(message, status_code=422, **kwargs)


class AlpacaClient:
    """
    Direct Alpaca REST Client using zero external dependencies (urllib.request).
    Includes automatic rate-limit backoff, request signing, and pluggable mock support.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        is_paper: bool = True,
        base_url: Optional[str] = None,
        transport_override: Optional[Callable[[str, str, Dict[str, str], Optional[Dict[str, Any]]], Tuple[int, Dict[str, Any]]]] = None,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
    ):
        self.api_key = (
            api_key
            or config("APCA_API_KEY_ID", default="").strip()
            or config("ALPACA_API_KEY", default="").strip()
            or ""
        )
        self.secret_key = (
            secret_key
            or config("APCA_API_SECRET_KEY", default="").strip()
            or config("ALPACA_SECRET_KEY", default="").strip()
            or ""
        )
        self.is_paper = is_paper
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = ALPACA_PAPER_BASE_URL if is_paper else ALPACA_LIVE_BASE_URL
        self.transport_override = transport_override
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor

    def _get_headers(self) -> Dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.secret_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Executes an HTTP request to Alpaca API with exponential backoff on HTTP 429.
        """
        url = f"{self.base_url}/{path.lstrip('/')}"
        if params:
            query_str = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
            if query_str:
                url = f"{url}?{query_str}"

        # A POST that times out or 5xx's may already have reached the broker.
        # Retrying it duplicates the order (or trips a duplicate
        # client_order_id 422 that used to be recorded as REJECTED while the
        # first copy stayed live).  Only idempotent verbs get a retry.
        idempotent = method.upper() in ("GET", "HEAD", "PUT", "DELETE", "PATCH")

        # If offline transport mock is injected, delegate directly
        if self.transport_override:
            for attempt in range(self.max_retries + 1):
                try:
                    status_code, resp_data = self.transport_override(method.upper(), path, self._get_headers(), payload)
                    if status_code == 429:
                        retry_after = float(resp_data.get("retry_after", self.backoff_factor * (2 ** attempt)))
                        if attempt < self.max_retries:
                            time.sleep(retry_after)
                            continue
                        raise AlpacaRateLimitError("Rate limit exceeded on Alpaca API", retry_after=retry_after, response_body=resp_data)
                    elif status_code == 422:
                        msg = resp_data.get("message", "Unprocessable entity")
                        raise AlpacaUnprocessableError(f"Alpaca 422: {msg}", error_code=resp_data.get("code"), response_body=resp_data)
                    elif status_code >= 400:
                        msg = resp_data.get("message", f"HTTP {status_code} error")
                        raise AlpacaAPIError(f"Alpaca API error ({status_code}): {msg}", status_code=status_code, response_body=resp_data)
                    return resp_data
                except (AlpacaRateLimitError, AlpacaUnprocessableError, AlpacaAPIError):
                    raise
                except Exception as ex:
                    if attempt >= self.max_retries or not idempotent:
                        raise AlpacaAPIError(f"Transport error communicating with Alpaca: {ex}")
                    time.sleep(self.backoff_factor * (2 ** attempt))

        # Real HTTP network request via urllib
        headers = self._get_headers()
        body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else None

        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    resp_bytes = resp.read()
                    if not resp_bytes:
                        return {}
                    return json.loads(resp_bytes.decode("utf-8"))
            except urllib.error.HTTPError as http_err:
                status_code = http_err.code
                error_body = {}
                try:
                    raw_err = http_err.read().decode("utf-8")
                    error_body = json.loads(raw_err)
                except Exception:
                    raw_err = str(http_err)

                if status_code == 429:
                    retry_hdr = http_err.headers.get("Retry-After")
                    retry_after = float(retry_hdr) if retry_hdr else (self.backoff_factor * (2 ** attempt))
                    if attempt < self.max_retries:
                        logger.warning(f"[AlpacaClient] Rate limit 429 hit. Backing off for {retry_after:.2f}s (attempt {attempt+1}/{self.max_retries}).")
                        time.sleep(retry_after)
                        continue
                    raise AlpacaRateLimitError("Rate limit exceeded on Alpaca API", retry_after=retry_after, response_body=error_body)
                elif status_code == 422:
                    msg = error_body.get("message", raw_err)
                    code_val = error_body.get("code")
                    raise AlpacaUnprocessableError(f"Alpaca 422: {msg}", error_code=code_val, response_body=error_body)
                elif status_code in (500, 502, 503, 504) and attempt < self.max_retries and idempotent:
                    sleep_time = self.backoff_factor * (2 ** attempt)
                    logger.warning(f"[AlpacaClient] Transient {status_code} error. Retrying in {sleep_time:.2f}s...")
                    time.sleep(sleep_time)
                    continue
                else:
                    msg = error_body.get("message", raw_err)
                    raise AlpacaAPIError(f"Alpaca API HTTP {status_code}: {msg}", status_code=status_code, response_body=error_body)
            except urllib.error.URLError as url_err:
                if attempt < self.max_retries and idempotent:
                    sleep_time = self.backoff_factor * (2 ** attempt)
                    time.sleep(sleep_time)
                    continue
                raise AlpacaAPIError(f"Network error reaching Alpaca API: {url_err}")

        return {}

    # -------------------------------------------------------------------------
    # Core Alpaca API Methods
    # -------------------------------------------------------------------------

    def get_clock(self) -> Dict[str, Any]:
        """Returns the market clock: timestamp, is_open, next_open, next_close."""
        return self.request("GET", "clock")

    def get_calendar(self, start: Optional[str] = None, end: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns market calendar days."""
        params = {}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        return self.request("GET", "calendar", params=params)  # type: ignore

    def _data_request(
        self, path: str, params: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """GET against the market-data host (the trading host cannot serve quotes)."""

        url = f"{ALPACA_DATA_BASE_URL}/{path.lstrip('/')}"
        if params:
            query = "&".join(
                f"{key}={value}" for key, value in params.items() if value is not None
            )
            if query:
                url = f"{url}?{query}"
        req = urllib.request.Request(url, headers=self._get_headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as http_err:
            body = ""
            try:
                body = http_err.read().decode("utf-8")
            except Exception:
                pass
            raise AlpacaAPIError(
                f"Alpaca market-data HTTP {http_err.code}: {body or http_err}",
                status_code=http_err.code,
            )
        except urllib.error.URLError as url_err:
            raise AlpacaAPIError(f"Network error reaching Alpaca market data: {url_err}")

    def get_latest_quote(
        self, symbol: str, feed: Optional[str] = None
    ) -> Dict[str, Any]:
        """Latest two-sided top-of-book quote, including the overnight feed.

        Overnight quotes are served from Alpaca's ``overnight`` (real-time
        indicative) or ``boats`` feed depending on the data plan.  The feed is
        configurable because the correct value differs per subscription.
        """

        quote_feed = (
            feed
            or config("ALPACA_OVERNIGHT_QUOTE_FEED", default="").strip()
            or "overnight"
        )
        payload = self._data_request(
            f"stocks/{str(symbol).upper().strip()}/quotes/latest",
            {"feed": quote_feed},
        )
        quote = payload.get("quote") if isinstance(payload, dict) else None
        if not isinstance(quote, dict):
            quote = payload if isinstance(payload, dict) else {}

        def _pick(*names):
            for name in names:
                if quote.get(name) is not None:
                    return quote.get(name)
            return None

        return {
            "symbol": _pick("S", "symbol") or str(symbol).upper().strip(),
            "bid": _pick("bp", "bid_price", "bid"),
            "ask": _pick("ap", "ask_price", "ask"),
            "bid_size": _pick("bs", "bid_size", "bidSize"),
            "ask_size": _pick("as", "ask_size", "askSize"),
            "timestamp": _pick("t", "timestamp"),
            "feed": quote_feed,
        }

    def get_account(self) -> Dict[str, Any]:
        """Returns account details, equity, buying power, and PDT status."""
        return self.request("GET", "account")

    def submit_order(
        self,
        symbol: str,
        qty: Optional[int] = None,
        notional: Optional[Decimal] = None,
        side: str = "buy",
        type: str = "market",
        time_in_force: str = "day",
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        extended_hours: bool = False,
        client_order_id: Optional[str] = None,
        order_class: Optional[str] = None,
        take_profit: Optional[Dict[str, Any]] = None,
        stop_loss: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Submits an order to Alpaca matching engine.
        Supports market, limit, stop, stop_limit, trailing_stop, and bracket/oco/oto.
        """
        payload: Dict[str, Any] = {
            "symbol": str(symbol).upper().strip(),
            "side": str(side).lower().strip(),
            "type": str(type).lower().strip(),
            "time_in_force": str(time_in_force).lower().strip(),
            "extended_hours": extended_hours,
        }

        if qty is not None and qty > 0:
            payload["qty"] = _quantity_str(qty)
        elif notional is not None and notional > Decimal("0"):
            payload["notional"] = str(round(float(notional), 2))
        else:
            payload["qty"] = "1"

        if limit_price is not None:
            payload["limit_price"] = str(round(float(limit_price), 2))
        if stop_price is not None:
            payload["stop_price"] = str(round(float(stop_price), 2))
        if trail_price is not None:
            payload["trail_price"] = str(round(float(trail_price), 2))
        if trail_percent is not None:
            payload["trail_percent"] = str(round(float(trail_percent), 2))

        if client_order_id:
            payload["client_order_id"] = str(client_order_id)
        if order_class:
            payload["order_class"] = str(order_class).lower().strip()
        if take_profit:
            payload["take_profit"] = take_profit
        if stop_loss:
            payload["stop_loss"] = stop_loss

        return self.request("POST", "orders", payload=payload)

    def get_order(self, order_id: str) -> Dict[str, Any]:
        """Retrieves order by Alpaca order ID."""
        return self.request("GET", f"orders/{order_id}")

    def get_order_by_client_order_id(self, client_order_id: str) -> Dict[str, Any]:
        """Retrieves order by user client_order_id."""
        return self.request("GET", "orders:by_client_order_id", params={"client_order_id": client_order_id})

    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        """Cancels an open order by ID."""
        return self.request("DELETE", f"orders/{order_id}")

    def cancel_all_orders(self) -> List[Dict[str, Any]]:
        """Cancels all open orders."""
        return self.request("DELETE", "orders")  # type: ignore

    def replace_order(
        self,
        order_id: str,
        qty: Optional[int] = None,
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail: Optional[Decimal] = None,
        client_order_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Replaces/modifies an existing open order (PATCH /v2/orders/{order_id})."""
        payload: Dict[str, Any] = {}
        if qty is not None:
            payload["qty"] = _quantity_str(qty)
        if limit_price is not None:
            payload["limit_price"] = str(round(float(limit_price), 2))
        if stop_price is not None:
            payload["stop_price"] = str(round(float(stop_price), 2))
        if trail is not None:
            payload["trail"] = str(round(float(trail), 2))
        if client_order_id:
            payload["client_order_id"] = str(client_order_id)

        return self.request("PATCH", f"orders/{order_id}", payload=payload)

    def list_orders(self, status: str = "open", limit: int = 50) -> List[Dict[str, Any]]:
        """Lists orders with status ('open', 'closed', 'all')."""
        return self.request("GET", "orders", params={"status": status, "limit": limit})  # type: ignore

    def list_positions(self) -> List[Dict[str, Any]]:
        """Lists all open positions."""
        return self.request("GET", "positions")  # type: ignore

    def get_position(self, symbol: str) -> Dict[str, Any]:
        """Retrieves open position for a symbol."""
        return self.request("GET", f"positions/{symbol.upper().strip()}")


class AlpacaExecutionService:
    """
    Adapter adhering to the OrderRouter executor protocol:
    - place_advanced_order
    - cancel_order
    - update_trade_status
    - replace_broker_order
    - get_order_by_id
    - get_order_by_client_order_id
    """

    def __init__(self, client: Optional[AlpacaClient] = None):
        self.client = client or AlpacaClient()

    # The order router checks this before sending an extended-hours order.
    supports_extended_hours = True

    @staticmethod
    def _decimal(value: Any) -> Optional[Decimal]:
        if value is None or value == "":
            return None
        try:
            return Decimal(str(value))
        except (TypeError, ValueError):
            return None

    @portfolio_sync_lock
    def sync_portfolio_positions(
        self, portfolio: Portfolio, user_secret: Optional[str] = None
    ) -> List[Position]:
        """Reconcile Alpaca account cash/equity/positions into the local ledger.

        This is the Alpaca-direct counterpart to
        ``TradingExecutor.sync_portfolio_positions``.  It is called by the
        autotrader before every broker-mode decision so rebalance sizing never
        runs against a stale local book.
        """

        from trading.services.db_concurrency import atomic_transaction
        from trading.services.snaptrade_client import _record_sync_attempt

        _record_sync_attempt(portfolio, None)
        try:
            account = self.client.get_account() or {}
            broker_positions = self.client.list_positions() or []
        except Exception as sync_exc:
            _record_sync_attempt(portfolio, False, str(sync_exc))
            raise

        with atomic_transaction():
            port = Portfolio.objects.select_for_update().get(pk=portfolio.pk)
            active_symbols = set()
            synced = []

            for item in broker_positions:
                symbol = str(item.get("symbol") or "").upper().strip()
                if not symbol:
                    continue
                qty_raw = self._decimal(item.get("qty") or item.get("quantity"))
                if qty_raw is None:
                    continue
                qty = Decimal(str(qty_raw)).quantize(Decimal("0.000001"))
                if qty == 0:
                    continue
                active_symbols.add(symbol)
                stock, _ = Stock.objects.get_or_create(
                    ticker=symbol, defaults={"name": symbol, "is_active": True}
                )
                avg = self._decimal(item.get("avg_entry_price")) or Decimal("0.00")
                last = (
                    self._decimal(item.get("current_price"))
                    or self._decimal(item.get("price"))
                    or avg
                )
                market_value = self._decimal(item.get("market_value"))
                if market_value is None:
                    market_value = Decimal(str(qty)) * last
                if qty < 0:
                    market_value = -abs(market_value)
                pnl = self._decimal(item.get("unrealized_pl"))
                if pnl is None:
                    pnl = market_value - (Decimal(str(qty)) * avg)
                cost_basis = abs(Decimal(str(qty)) * avg)
                pnl_pct = (
                    (pnl / cost_basis * Decimal("100"))
                    if cost_basis > 0
                    else Decimal("0.00")
                )
                position, _ = Position.objects.update_or_create(
                    portfolio=port,
                    stock=stock,
                    defaults={
                        "quantity": qty,
                        "average_cost": avg.quantize(Decimal("0.0001")),
                        "current_price": last.quantize(Decimal("0.0001")),
                        "current_value": market_value.quantize(Decimal("0.01")),
                        "unrealized_pnl": pnl.quantize(Decimal("0.01")),
                        "unrealized_pnl_percent": pnl_pct.quantize(
                            Decimal("0.0001")
                        ),
                    },
                )
                synced.append(position)

            cash = self._decimal(account.get("cash"))
            equity = self._decimal(account.get("equity"))

            # A successful HTTP call can still return a truncated positions
            # list.  If the account's holdings value (equity - cash) is not
            # reflected by the returned positions, the book is incomplete:
            # preserve the local rows and refuse to mark the sync complete.
            book_confirmed = True
            book_error = None
            if cash is not None and equity is not None and equity > 0:
                expected_holdings = equity - cash
                synced_value = sum(
                    (abs(p.current_value) for p in synced), Decimal("0.00")
                )
                tolerance = max(Decimal("1.00"), abs(equity) * Decimal("0.01"))
                # An empty list with real holdings is certainly truncated; a
                # non-empty list explaining less than half the account is too.
                if expected_holdings > tolerance and (
                    not broker_positions
                    or synced_value < expected_holdings * Decimal("0.5")
                ):
                    book_confirmed = False
                    book_error = (
                        "positions list is incomplete relative to account equity"
                    )

            if book_confirmed:
                for old_pos in port.positions.select_for_update().exclude(
                    stock__ticker__in=active_symbols
                ):
                    if old_pos.quantity != 0:
                        old_pos.quantity = 0
                        old_pos.current_value = Decimal("0.00")
                        old_pos.unrealized_pnl = Decimal("0.00")
                        old_pos.unrealized_pnl_percent = Decimal("0.0000")
                        old_pos.save(
                            update_fields=[
                                "quantity",
                                "current_value",
                                "unrealized_pnl",
                                "unrealized_pnl_percent",
                            ]
                        )
            else:
                logger.warning(
                    "[Alpaca] Preserving local positions: %s (broker holdings "
                    "value %s, synced %s).",
                    book_error,
                    expected_holdings,
                    synced_value,
                )

            # A sync is only complete when the account payload carried cash and
            # equity *and* the positions list explains the account's holdings.
            sync_complete = (
                cash is not None
                and equity is not None
                and equity > 0
                and book_confirmed
            )
            if sync_complete:
                # Broker positions already reflect any filled slice.  Mark
                # terminal local partials settled so the evaluator cannot
                # apply the same shares again.
                for terminal in (
                    port.trades.filter(
                        status__in=["CANCELLED", "EXPIRED", "REJECTED"],
                        is_settled=False,
                    )
                    .exclude(filled_quantity=0)
                ):
                    terminal.is_settled = True
                    terminal.save(update_fields=["is_settled"])
            portfolio._broker_sync_ok = sync_complete
            portfolio._broker_sync_error = (
                None
                if sync_complete
                else (
                    book_error
                    or "account endpoint did not confirm cash/equity"
                )
            )
            if cash is not None:
                port.current_cash = cash.quantize(Decimal("0.01"))
                # Alpaca's ``buying_power`` is the Reg T margin figure (often
                # ~2x equity).  Strategy V10.1 is cash-only, so persist the
                # settled cash as the spending limit instead of advertising
                # borrowed capacity.
                port.broker_buying_power = max(
                    Decimal("0.00"), cash
                ).quantize(Decimal("0.01"))
            if equity is not None and equity > 0:
                port.broker_total_equity = equity.quantize(Decimal("0.01"))
            if sync_complete:
                port.last_synced_at = timezone.now()
                port.sync_status = "OK"
                port.broker_sync_error = ""
            else:
                # Keep the last fully confirmed timestamp; a partial account
                # response is not a successful sync.  Persist the reason.
                port.sync_status = "PARTIAL"
                port.broker_sync_error = (
                    book_error or "account endpoint did not confirm cash/equity"
                )
            port.broker_is_paper = bool(getattr(self.client, "is_paper", True))
            port.calculate_total_value()
            port.save(
                update_fields=[
                    "current_cash",
                    "total_value",
                    "broker_total_equity",
                    "broker_buying_power",
                    "broker_is_paper",
                    "last_synced_at",
                    "sync_status",
                    "broker_sync_error",
                    "updated_at",
                ]
            )
            portfolio.current_cash = port.current_cash
            portfolio.total_value = port.total_value
            portfolio.broker_total_equity = port.broker_total_equity
            portfolio.broker_buying_power = port.broker_buying_power
            portfolio.broker_is_paper = port.broker_is_paper
            portfolio.last_synced_at = port.last_synced_at
            portfolio.sync_status = port.sync_status
            portfolio.broker_sync_error = port.broker_sync_error
            _record_sync_attempt(
                portfolio,
                bool(sync_complete),
                "" if sync_complete else port.broker_sync_error,
            )
            return synced

    def place_advanced_order(
        self,
        portfolio: Portfolio,
        stock: Any,
        action: str,
        order_type: str = "MARKET",
        quantity: Optional[int] = None,
        price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        notional_value: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        is_short_authorized: bool = False,
        parent_trade: Optional[Trade] = None,
        client_order_id: Optional[str] = None,
        extra_params: Optional[Dict[str, Any]] = None,
        extended_hours: Optional[bool] = None,
        night_book: bool = False,
        **kwargs,
    ) -> Trade:
        """
        Dispatches payload to Alpaca Trading API and creates/updates Trade model instance.
        """
        action = str(action).upper().strip()
        order_type = str(order_type).upper().strip()
        side = "buy" if action == "BUY" else "sell"

        if extended_hours:
            # Alpaca rejects anything except a plain limit order overnight and
            # rejects bracket/OCO classes with extended_hours=True.  Catch it
            # locally instead of learning from a 422 after the trade row exists.
            if order_type != "LIMIT":
                raise ValueError(
                    f"Alpaca extended-hours order for {stock.ticker} must be a "
                    f"LIMIT (got {order_type})."
                )
            if extra_params:
                raise ValueError(
                    f"Alpaca extended-hours order for {stock.ticker} cannot "
                    "carry bracket/OCO/stop parameters."
                )

        if quantity is not None and quantity <= 0:
            raise ValueError(
                f"Alpaca order rejected for {stock.ticker}: quantity must be >= 1 (got {quantity})."
            )

        ot_map = {
            "MARKET": "market",
            "LIMIT": "limit",
            "STOP": "stop",
            "STOP_LIMIT": "stop_limit",
            "TRAILING_STOP": "trailing_stop",
        }
        alpaca_ot = ot_map.get(order_type, "market")

        # GTC default for stops
        tif = str(time_in_force).lower().strip() or "day"
        if alpaca_ot in ("stop", "stop_limit", "trailing_stop") or stop_price is not None:
            if tif == "day" and not kwargs.get("force_day_stop", False):
                tif = "gtc"

        cid = client_order_id or f"alp_{portfolio.id}_{stock.ticker}_{uuid.uuid4().hex[:12]}"

        # Create Trade record in PENDING state first
        nominal_p = price or stop_price or getattr(stock, "latest_close_price", None)
        if nominal_p is None or nominal_p <= Decimal("0"):
            raise ValueError(
                f"Alpaca order rejected for {stock.ticker}: no usable market price."
            )
        qty = quantity if (quantity and quantity > 0) else 1
        if extended_hours is None:
            extended_hours = bool((extra_params or {}).get("extended_hours"))
        else:
            extended_hours = bool(extended_hours)

        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type=action,
            order_type=order_type,
            quantity=qty,
            price=nominal_p,
            limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
            stop_price=stop_price,
            trail_percent=trail_percent,
            trail_amount=trail_amount,
            peak_price=nominal_p,
            time_in_force=tif.upper(),
            parent_trade=parent_trade,
            order_value=Decimal(str(qty)) * Decimal(str(nominal_p)),
            status="PENDING",
            external_order_id=cid,
        )
        if night_book:
            # Only a guarded 23/5 night-book order belongs to the 20:30 cutoff.
            # An ordinary extended-hours LIMIT is not cancelled by maintenance.
            trade.is_overnight = True
            trade.save(update_fields=["is_overnight"])
        if is_short_authorized:
            trade.is_short_authorized = True

        try:
            # Build payload options
            order_class = None
            take_profit = None
            stop_loss = None
            if extra_params:
                order_class = extra_params.get("order_class")
                take_profit = extra_params.get("take_profit")
                stop_loss = extra_params.get("stop_loss")

            alpaca_resp = self.client.submit_order(
                symbol=stock.ticker,
                qty=qty,
                notional=notional_value if order_type == "MARKET" and not quantity else None,
                side=side,
                type=alpaca_ot,
                time_in_force=tif,
                limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
                stop_price=stop_price if order_type in ("STOP", "STOP_LIMIT") else None,
                trail_percent=trail_percent if order_type == "TRAILING_STOP" else None,
                trail_price=trail_amount if order_type == "TRAILING_STOP" else None,
                client_order_id=cid,
                order_class=order_class,
                take_profit=take_profit,
                stop_loss=stop_loss,
                extended_hours=extended_hours,
            )

            return self._apply_order_response(trade, alpaca_resp, qty, nominal_p, cid)

        except Exception as exc:
            adopted = self._adopt_duplicate_order(trade, exc, cid, qty, nominal_p)
            if adopted is not None:
                return adopted
            logger.error(f"[AlpacaExecutionService] Order dispatch failed for {stock.ticker}: {exc}")
            trade.status = "REJECTED"
            trade.error_message = str(exc)
            trade.save(update_fields=["status", "error_message"])
            raise

    def _apply_order_response(
        self,
        trade: Trade,
        alpaca_resp: Dict[str, Any],
        qty: Any,
        nominal_p: Any,
        cid: str,
    ) -> Trade:
        """Map an Alpaca order payload onto the local Trade row."""
        alpaca_id = alpaca_resp.get("id") or cid
        trade.external_order_id = alpaca_id
        trade.snaptrade_order_id = alpaca_id

        raw_status = str(alpaca_resp.get("status", "")).lower()
        if raw_status in ("filled", "executed"):
            trade.status = "FILLED"
            trade.filled_at = timezone.now()
            trade.filled_quantity = Decimal(
                str(alpaca_resp.get("filled_qty", qty))
            ).quantize(Decimal("0.000001"))
            fill_p = alpaca_resp.get("filled_avg_price") or nominal_p
            trade.filled_price = Decimal(str(fill_p))
            trade.order_value = Decimal(str(trade.filled_quantity)) * trade.filled_price
        elif raw_status in ("partially_filled", "partial_fill"):
            trade.status = "PARTIALLY_FILLED"
            trade.filled_at = timezone.now()
            trade.filled_quantity = Decimal(
                str(alpaca_resp.get("filled_qty", qty))
            ).quantize(Decimal("0.000001"))
            fill_p = alpaca_resp.get("filled_avg_price") or nominal_p
            trade.filled_price = Decimal(str(fill_p))
            trade.order_value = Decimal(str(trade.filled_quantity)) * trade.filled_price
        elif raw_status in ("rejected", "canceled", "cancelled", "expired"):
            # Alpaca spells the terminal state "canceled" (one L) but the
            # ledger status vocabulary is "CANCELLED". Persisting the raw
            # spelling produced rows that no CANCELLED filter or OCO
            # cleanup could ever find.
            trade.status = {
                "canceled": "CANCELLED",
                "cancelled": "CANCELLED",
                "expired": "EXPIRED",
                "rejected": "REJECTED",
            }[raw_status]
            trade.error_message = f"Alpaca order {raw_status}: {alpaca_resp.get('failed_at', '')}"
        else:
            trade.status = "SUBMITTED"

        trade.save()
        if trade.status == "FILLED":
            trade.ensure_fill_record(
                external_fill_id=trade.external_order_id or cid,
            )
        return trade

    def _adopt_duplicate_order(
        self,
        trade: Trade,
        exc: Exception,
        cid: str,
        qty: Any,
        nominal_p: Any,
    ) -> Optional[Trade]:
        """Adopt the broker's copy of an order we already submitted.

        A retried POST (or a replay after a timeout) comes back as 422
        "client_order_id must be unique".  Marking the trade REJECTED there
        loses the live order and lets the next cycle submit a second one.
        """
        text = str(exc).lower()
        if "client_order_id" not in text or ("unique" not in text and "already" not in text):
            return None
        try:
            existing = self.get_order_by_client_order_id(cid)
        except Exception as lookup_exc:
            logger.warning(
                f"[AlpacaExecutionService] Duplicate client_order_id {cid} but lookup failed: {lookup_exc}"
            )
            return None
        if not existing:
            return None
        logger.warning(
            f"[AlpacaExecutionService] Adopting existing Alpaca order {existing.get('id')} for client_order_id={cid}"
        )
        return self._apply_order_response(trade, existing, qty, nominal_p, cid)

    def cancel_order(self, order_id: str, portfolio: Optional[Portfolio] = None) -> bool:
        try:
            self.client.cancel_order(order_id)
            return True
        except Exception as ex:
            logger.warning(f"[AlpacaExecutionService] Cancel order {order_id} failed: {ex}")
            return False

    def update_trade_status(self, trade: Trade) -> bool:
        oid = trade.external_order_id or trade.snaptrade_order_id
        if not oid:
            return False
        try:
            resp = self.client.get_order(oid)
            raw_status = str(resp.get("status", "")).lower()
            if raw_status in ("filled", "executed"):
                trade.status = "FILLED"
                trade.filled_at = timezone.now()
                trade.filled_quantity = Decimal(
                    str(resp.get("filled_qty", trade.quantity))
                ).quantize(Decimal("0.000001"))
                fill_p = resp.get("filled_avg_price") or trade.price
                trade.filled_price = Decimal(str(fill_p))
                trade.order_value = Decimal(str(trade.filled_quantity)) * trade.filled_price
                trade.save(update_fields=["status", "filled_at", "filled_quantity", "filled_price", "order_value"])
                if trade.status == "FILLED":
                    trade.ensure_fill_record(
                        external_fill_id=trade.external_order_id or oid,
                    )
                # A broker fill must reach the local ledger: persist cash and
                # position changes before any caller sizes the next order.
                if not trade.is_settled:
                    trade.update_position()
                    trade.refresh_from_db()
                return True
            elif raw_status in ("partially_filled", "partial_fill"):
                trade.status = "PARTIALLY_FILLED"
                trade.filled_at = timezone.now()
                trade.filled_quantity = Decimal(
                    str(resp.get("filled_qty", trade.quantity))
                ).quantize(Decimal("0.000001"))
                fill_p = resp.get("filled_avg_price") or trade.price
                trade.filled_price = Decimal(str(fill_p))
                trade.order_value = Decimal(str(trade.filled_quantity)) * trade.filled_price
                # Partial fills are only applied once the remainder fills;
                # settling now would mark the row settled and lose the rest.
                trade.save(update_fields=["status", "filled_at", "filled_quantity", "filled_price", "order_value"])
                return True
            elif raw_status in ("canceled", "cancelled", "rejected", "expired"):
                trade.status = (
                    "CANCELLED"
                    if raw_status in ("canceled", "cancelled")
                    else raw_status.upper()
                )
                update_fields = ["status"]
                # A terminal status can still carry an executed slice (a
                # partial fill followed by a cancel/expiry).  Record that
                # slice before settling so the ledger and audit chain keep the
                # real fill instead of a zero-share CANCELLED row (#289).
                raw_qty = resp.get("filled_qty")
                if raw_qty is not None:
                    filled_qty = Decimal(str(raw_qty)).quantize(
                        Decimal("0.000001")
                    )
                    if filled_qty > 0:
                        trade.filled_quantity = filled_qty
                        update_fields.append("filled_quantity")
                        fill_p = resp.get("filled_avg_price") or trade.price
                        if fill_p is not None:
                            trade.filled_price = Decimal(str(fill_p))
                            update_fields.append("filled_price")
                        if trade.filled_price is not None:
                            trade.order_value = (
                                trade.filled_quantity * trade.filled_price
                            )
                            update_fields.append("order_value")
                trade.save(update_fields=update_fields)
                if trade.filled_quantity and trade.filled_quantity > 0:
                    # Apply the terminal slice exactly once.  update_position
                    # sets is_settled inside its locked transaction, so a
                    # repeated poll (or the autotrader's own terminal-partial
                    # settle) cannot add the shares twice.
                    trade.update_position()
                return True
            return False
        except Exception as ex:
            logger.warning(f"[AlpacaExecutionService] Failed to update trade status for {oid}: {ex}")
            raise BrokerOrderStatusError(
                f"Alpaca order status unavailable for {oid}: {ex}"
            ) from ex

    def replace_broker_order(
        self,
        order_id: str,
        new_quantity: Optional[int] = None,
        new_stop_price: Optional[Decimal] = None,
        new_limit_price: Optional[Decimal] = None,
    ) -> Dict[str, Any]:
        return self.client.replace_order(
            order_id=order_id,
            qty=new_quantity,
            stop_price=new_stop_price,
            limit_price=new_limit_price,
        )

    def get_order_by_id(self, order_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self.client.get_order(order_id)
        except Exception:
            return None

    def get_order_by_client_order_id(self, client_order_id: str) -> Optional[Dict[str, Any]]:
        """Return the order, or ``None`` only when Alpaca definitively says 404.

        A transport error/429 must propagate: treating an outage as "order not
        found" would expire a live ambiguous submission and release the symbol.
        """
        try:
            return self.client.get_order_by_client_order_id(client_order_id)
        except AlpacaAPIError as exc:
            if getattr(exc, "status_code", None) == 404:
                return None
            raise


_alpaca_singleton: Optional[AlpacaClient] = None
_alpaca_service_singleton: Optional[AlpacaExecutionService] = None


def get_alpaca_client(is_paper: bool = True) -> AlpacaClient:
    global _alpaca_singleton
    if _alpaca_singleton is None:
        _alpaca_singleton = AlpacaClient(is_paper=is_paper)
    return _alpaca_singleton


def get_alpaca_execution_service() -> AlpacaExecutionService:
    global _alpaca_service_singleton
    if _alpaca_service_singleton is None:
        _alpaca_service_singleton = AlpacaExecutionService(client=get_alpaca_client())
    return _alpaca_service_singleton
