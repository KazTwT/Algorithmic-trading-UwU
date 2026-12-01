"""
Offline Market Replay & Mock-Clock Exchange Harness.
Enables offline deterministic testing and simulation of Alpaca order routing,
market-open vs market-closed states, extended-hours bracket order rejections,
rate limit backoffs (HTTP 429), partial fills, and streaming tick simulation.
"""

import time
import uuid
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple, Union


class OfflineMarketReplayHarness:
    """
    Deterministic simulated exchange matching engine and mock clock for Alpaca API.
    Plugs directly into AlpacaClient via transport_override.
    """

    def __init__(
        self,
        initial_equity: Decimal = Decimal("100000.00"),
        mock_clock_start: Optional[datetime] = None,
        is_market_open: bool = True,
    ):
        self.initial_equity = initial_equity
        self.cash = initial_equity
        self.portfolio_value = initial_equity
        self.current_time = mock_clock_start or datetime(2026, 11, 13, 14, 30, 0, tzinfo=timezone.utc)
        self._is_market_open = is_market_open
        self._is_extended_hours = False

        self.orders: Dict[str, Dict[str, Any]] = {}
        self.positions: Dict[str, Dict[str, Any]] = {}
        self.ticks: Dict[str, Dict[str, Any]] = {}
        self.injected_errors: List[Tuple[int, Dict[str, Any]]] = []
        self.partial_fill_ratio: Optional[float] = None
        self.received_payloads: List[Dict[str, Any]] = []

    # -------------------------------------------------------------------------
    # Clock & Session Management
    # -------------------------------------------------------------------------

    def advance_clock(self, seconds: int = 1) -> datetime:
        self.current_time += timedelta(seconds=seconds)
        return self.current_time

    def set_clock(self, dt: datetime) -> None:
        self.current_time = dt

    def set_market_open(self, is_open: bool) -> None:
        self._is_market_open = is_open

    def is_market_open(self) -> bool:
        return self._is_market_open

    def set_extended_hours(self, is_ext: bool) -> None:
        self._is_extended_hours = is_ext

    def is_extended_hours(self) -> bool:
        return self._is_extended_hours

    # -------------------------------------------------------------------------
    # Injected Anomalies (Errors, Latency, Partial Fills)
    # -------------------------------------------------------------------------

    def inject_error(self, status_code: int, count: int = 1, error_body: Optional[Dict[str, Any]] = None) -> None:
        """Injects status_code errors for the next `count` requests."""
        body = error_body or {"code": status_code, "message": f"Injected HTTP {status_code} error"}
        if status_code == 429 and "retry_after" not in body:
            body["retry_after"] = 0.05
        for _ in range(count):
            self.injected_errors.append((status_code, body))

    def set_partial_fill_ratio(self, ratio: Optional[float]) -> None:
        """Sets the ratio of filled quantity on orders (e.g. 0.5 for 50% partial fill)."""
        self.partial_fill_ratio = ratio

    # -------------------------------------------------------------------------
    # Mock Market Data / Ticks
    # -------------------------------------------------------------------------

    def emit_mock_tick(
        self,
        ticker: str,
        price: Union[Decimal, float],
        volume: int = 100,
        bid: Optional[Union[Decimal, float]] = None,
        ask: Optional[Union[Decimal, float]] = None,
    ) -> Dict[str, Any]:
        p = round(float(price), 4)
        b = round(float(bid), 4) if bid is not None else round(p * 0.9995, 4)
        a = round(float(ask), 4) if ask is not None else round(p * 1.0005, 4)
        tick = {
            "symbol": ticker.upper().strip(),
            "price": p,
            "bid": b,
            "ask": a,
            "volume": volume,
            "timestamp": self.current_time.isoformat(),
        }
        self.ticks[tick["symbol"]] = tick
        return tick

    # -------------------------------------------------------------------------
    # Simulated Order Execution
    # -------------------------------------------------------------------------

    def route_mock_order(self, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """
        Simulates Alpaca matching engine order routing and rule validation.
        """
        self.received_payloads.append(payload)

        # Check injected error queue
        if self.injected_errors:
            err_code, err_body = self.injected_errors.pop(0)
            return err_code, err_body

        symbol = str(payload.get("symbol", "")).upper().strip()
        side = str(payload.get("side", "buy")).lower()
        order_type = str(payload.get("type", "market")).lower()
        time_in_force = str(payload.get("time_in_force", "day")).lower()
        extended_hours = bool(payload.get("extended_hours", False))
        order_class = payload.get("order_class")
        qty_str = payload.get("qty", "1")

        try:
            qty_val = float(qty_str)
        except (ValueError, TypeError):
            qty_val = 1.0

        is_fractional = (qty_val % 1 != 0)

        # Rule 1: Extended-hours bracket order validation
        # Alpaca strictly rejects bracket orders when extended_hours is True or during extended hours session
        if order_class in ("bracket", "oco", "oto") and (extended_hours or self._is_extended_hours or not self._is_market_open):
            return 422, {
                "code": 422201,
                "message": "extended_hours not supported with bracket orders",
            }

        # Rule 2: Fractional shares not supported with bracket, stop, or stop_limit orders
        if is_fractional and (order_class in ("bracket", "oco", "oto") or order_type in ("stop", "stop_limit", "trailing_stop")):
            return 422, {
                "code": 422202,
                "message": "fractional shares not supported for bracket/stop orders",
            }

        # Rule 3: Market orders in extended hours / closed session
        if order_type == "market" and not self._is_market_open and not extended_hours:
            return 422, {
                "code": 422203,
                "message": "market orders are not supported when market is closed",
            }

        # Pricing determination
        nominal_price = 100.0
        if symbol in self.ticks:
            tick = self.ticks[symbol]
            nominal_price = tick["ask"] if side == "buy" else tick["bid"]
        elif payload.get("limit_price"):
            nominal_price = float(payload["limit_price"])

        order_id = f"alp_mock_{uuid.uuid4().hex[:12]}"
        client_order_id = payload.get("client_order_id", f"cid_{order_id}")

        # Check fills: Market orders fill immediately if open, limit orders fill if price crosses
        is_filled = False
        fill_qty = int(qty_val) if not is_fractional else qty_val
        status = "submitted"

        if self._is_market_open and order_type == "market":
            is_filled = True
        elif order_type == "limit":
            lim_p = float(payload.get("limit_price", nominal_price))
            if (side == "buy" and lim_p >= nominal_price) or (side == "sell" and lim_p <= nominal_price):
                is_filled = True

        if is_filled:
            if self.partial_fill_ratio is not None and self.partial_fill_ratio < 1.0:
                fill_qty = max(1, int(qty_val * self.partial_fill_ratio))
                status = "partially_filled"
            else:
                status = "filled"

        order_record = {
            "id": order_id,
            "client_order_id": client_order_id,
            "created_at": self.current_time.isoformat(),
            "updated_at": self.current_time.isoformat(),
            "submitted_at": self.current_time.isoformat(),
            "filled_at": self.current_time.isoformat() if status in ("filled", "partially_filled") else None,
            "expired_at": None,
            "canceled_at": None,
            "failed_at": None,
            "asset_id": str(uuid.uuid4()),
            "symbol": symbol,
            "asset_class": "us_equity",
            "qty": str(qty_val),
            "filled_qty": str(fill_qty) if status in ("filled", "partially_filled") else "0",
            "filled_avg_price": str(nominal_price) if status in ("filled", "partially_filled") else None,
            "order_class": order_class or "simple",
            "order_type": order_type,
            "type": order_type,
            "side": side,
            "time_in_force": time_in_force,
            "limit_price": payload.get("limit_price"),
            "stop_price": payload.get("stop_price"),
            "status": status,
            "extended_hours": extended_hours,
        }
        self.orders[order_id] = order_record

        # Update simulated positions and cash if filled
        if status == "filled":
            trade_cost = Decimal(str(fill_qty)) * Decimal(str(nominal_price))
            if side == "buy":
                self.cash -= trade_cost
                pos = self.positions.setdefault(symbol, {"symbol": symbol, "qty": "0", "avg_entry_price": "0"})
                old_qty = float(pos["qty"])
                new_qty = old_qty + fill_qty
                pos["qty"] = str(new_qty)
                pos["avg_entry_price"] = str(nominal_price)
            else:
                self.cash += trade_cost
                if symbol in self.positions:
                    old_qty = float(self.positions[symbol]["qty"])
                    new_qty = max(0.0, old_qty - fill_qty)
                    self.positions[symbol]["qty"] = str(new_qty)

        return 200, order_record

    # -------------------------------------------------------------------------
    # Transport Override Factory (Plugs into AlpacaClient)
    # -------------------------------------------------------------------------

    def create_transport_override(self) -> Callable[[str, str, Dict[str, str], Optional[Dict[str, Any]]], Tuple[int, Dict[str, Any]]]:
        def _transport(method: str, path: str, headers: Dict[str, str], payload: Optional[Dict[str, Any]]) -> Tuple[int, Dict[str, Any]]:
            clean_path = path.lstrip("/").split("?")[0]

            # Injected errors take priority
            if self.injected_errors:
                code, body = self.injected_errors.pop(0)
                return code, body

            # Clock endpoint
            if clean_path == "clock":
                return 200, {
                    "timestamp": self.current_time.isoformat(),
                    "is_open": self._is_market_open,
                    "next_open": (self.current_time + timedelta(hours=14)).isoformat(),
                    "next_close": (self.current_time + timedelta(hours=6)).isoformat(),
                }

            # Account endpoint
            if clean_path == "account":
                return 200, {
                    "id": "alp_acc_mock_123",
                    "status": "ACTIVE",
                    "currency": "USD",
                    "buying_power": str(round(float(self.cash * 2), 2)),
                    "cash": str(round(float(self.cash), 2)),
                    "portfolio_value": str(round(float(self.portfolio_value), 2)),
                    "pattern_day_trader": False,
                }

            # Orders dispatch
            if clean_path == "orders" and method == "POST":
                return self.route_mock_order(payload or {})

            # Orders list
            if clean_path == "orders" and method == "GET":
                return 200, list(self.orders.values())  # type: ignore

            # Cancel order
            if clean_path.startswith("orders/") and method == "DELETE":
                oid = clean_path.split("/", 1)[1]
                if oid in self.orders:
                    self.orders[oid]["status"] = "canceled"
                    return 200, self.orders[oid]
                return 404, {"code": 404100, "message": f"Order {oid} not found"}

            # Single order lookup
            if clean_path.startswith("orders/") and method == "GET":
                oid = clean_path.split("/", 1)[1]
                if oid in self.orders:
                    return 200, self.orders[oid]
                return 404, {"code": 404100, "message": f"Order {oid} not found"}

            # Positions
            if clean_path == "positions":
                active_pos = [p for p in self.positions.values() if float(p["qty"]) > 0]
                return 200, active_pos  # type: ignore

            return 200, {}

        return _transport
