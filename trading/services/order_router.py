import logging
import threading
import time
import uuid
from decimal import ROUND_HALF_UP, Decimal
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any
from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from django.core.cache import cache
from decouple import config

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings, AutomationLog
from trading.services.risk_manager import get_risk_manager, RiskViolationError

# Any non-terminal order state that still holds shares or reserved cash at the
# broker.  ``PARTIALLY_FILLED`` is deliberately included: the remainder is
# still working even though part of the quantity has settled.
OPEN_ORDER_STATUSES = (
    "PENDING",
    "SUBMITTED",
    "TRIGGERED",
    "ACCEPTED",
    "NEW",
    "HELD",
    "PARTIALLY_FILLED",
)


# Small deltas are noise: one-share churn just pays the bid-ask spread.
MIN_REBALANCE_SHARES = 2


@dataclass
class LiquidationReport:
    """Outcome of an emergency flat, including anything still working."""

    trades: List[Trade] = field(default_factory=list)
    cancel_failures: List[int] = field(default_factory=list)
    remaining_open_orders: List[int] = field(default_factory=list)
    skipped: bool = False

    @property
    def complete(self) -> bool:
        """True only when every order was cancelled and the book is flat."""
        return (
            not self.skipped
            and not self.cancel_failures
            and not self.remaining_open_orders
        )


def _latest_verified_close(stock: Any) -> Optional[Decimal]:
    """Newest stored close that proves an RTH session, or ``None``.

    ``Stock.latest_close_price`` is a denormalized field that a night/partial
    print can overwrite.  V10 sizes and risk-checks an order against the close
    the engine replayed, so pricing must prefer a provenance-verified row.
    """

    from trading.models import PriceData
    from trading.services.engine_v10 import LATEST_QUOTE_LOOKBACK_BARS
    from trading.services.overnight_policy import rth_close_problem

    rows = (
        PriceData.objects.filter(stock=stock, close__isnull=False)
        .order_by("-date")
        .values_list("date", "close", "session_kind", "close_minute_et")[
            :LATEST_QUOTE_LOOKBACK_BARS
        ]
    )
    for day, close, kind, minute in rows:
        if close is None or close <= Decimal("0"):
            continue
        if rth_close_problem(day, kind, minute) is None:
            return Decimal(str(close))
    return None

# Thin extended/23-hour sessions cannot absorb market orders or resting DAY
# orders, and a wide quote is a liquidity warning rather than a fill price.
THIN_SESSION_SPREAD_LIMIT_PCT = Decimal("1.00")

logger = logging.getLogger(__name__)

_local = threading.local()


def _sor_lock_name(lock_key: str) -> str:
    return f"sor:{lock_key}"


def _sor_lock_key(portfolio: Portfolio, stock: Stock, action: str) -> str:
    """Serialise a symbol/action per broker account, not per local row."""
    from trading.services.process_lock import broker_account_key

    scope = broker_account_key(portfolio) or portfolio.id
    return f"sor_lock_{scope}_{stock.id}_{action}"


def _acquire_sor_lock(lock_key: str, timeout: int = 15) -> Tuple[bool, str]:
    """Acquire a cross-process, per-(account, stock, action) order lock.

    The Django cache is LocMem, so ``cache.add`` only excluded threads in one
    process; a daemon and a web-triggered cycle could still route the same
    symbol concurrently.  The OS file lock is host-wide and per database
    namespace.  Contention is skipped rather than queued, with a short bounded
    retry so a settlement in the same cycle does not fail spuriously.
    """
    from trading.services.process_lock import InterProcessLock

    held = getattr(_local, "held_locks", None)
    if held is None:
        held = {}
        _local.held_locks = held
    if lock_key in held:
        return True, "reentrant"

    lock = InterProcessLock(_sor_lock_name(lock_key))
    for _ in range(20):
        if lock.acquire():
            held[lock_key] = lock
            return True, f"oslock_{uuid.uuid4().hex}"
        time.sleep(0.05)
    return False, ""


def _release_sor_lock(lock_key: str, token: str) -> None:
    """Release the OS-backed order lock if this thread still holds it."""
    if token == "reentrant":
        return
    held = getattr(_local, "held_locks", None) or {}
    lock = held.pop(lock_key, None)
    if lock is not None:
        lock.release()


def _env_flag_true(name: str) -> bool:
    return config(name, default="").strip().lower() in ("1", "true", "yes", "on")


def _get_broker_executor(portfolio: Portfolio):
    """Returns appropriate broker execution service (Alpaca Direct vs SnapTrade)."""
    sys_settings = SystemSettings.get_settings()
    use_direct_alpaca = bool(
        (getattr(portfolio, "broker_name", "") or "").upper() == "ALPACA_DIRECT"
        or (getattr(sys_settings, "broker_backend", "") or "").lower() == "alpaca"
        or _env_flag_true("ALPACA_DIRECT_EXECUTION")
    )
    if use_direct_alpaca:
        from trading.services.alpaca_client import get_alpaca_execution_service
        return get_alpaca_execution_service()
    from trading.services.snaptrade_client import get_trading_executor
    return get_trading_executor()


def _is_broker_connected(portfolio: Portfolio) -> bool:
    """Verifies whether portfolio has valid active broker credentials connected."""
    sys_settings = SystemSettings.get_settings()
    use_direct_alpaca = bool(
        (getattr(portfolio, "broker_name", "") or "").upper() == "ALPACA_DIRECT"
        or (getattr(sys_settings, "broker_backend", "") or "").lower() == "alpaca"
        or _env_flag_true("ALPACA_DIRECT_EXECUTION")
    )
    if use_direct_alpaca:
        # Both halves are required; a key without its secret cannot place a
        # single order and must not make the desk look "connected".
        api_key = config("APCA_API_KEY_ID", default="").strip() or config(
            "ALPACA_API_KEY", default=""
        ).strip()
        api_secret = config("APCA_API_SECRET_KEY", default="").strip() or config(
            "ALPACA_SECRET_KEY", default=""
        ).strip()
        return bool(api_key and api_secret)
    uid = (getattr(portfolio, "snaptrade_user_id", "") or "").strip()
    aid = (getattr(portfolio, "snaptrade_account_id", "") or "").strip()
    sec = (getattr(portfolio, "snaptrade_user_secret", "") or "").strip()
    if not (uid and aid and sec):
        return False
    if uid.lower().startswith("mock") or uid.lower() in ("mock-user-123", "mock-user"):
        return False
    if aid == "00000000-0000-0000-0000-000000000000" or aid.lower().startswith("mock"):
        return False
    return True


class SetupArchetype:
    """Trading setup archetypes for Smart Order Router execution fill optimization."""
    BREAKOUT = "BREAKOUT"
    CONSOLIDATION_BREAKOUT = "CONSOLIDATION_BREAKOUT"
    VOLUME_BREAKOUT = "VOLUME_BREAKOUT"
    PULLBACK = "PULLBACK"
    PULLBACK_DIP = "PULLBACK_DIP"
    EMA_21_PULLBACK = "21_EMA_PULLBACK"
    TREND_RUNNER = "TREND_RUNNER"


class OrderRouterService:
    """
    Omnichannel Order Management System (OMS) and Order Router.
    Routes advanced order types across Live Broker (SnapTrade/Alpaca) and
    Local High-Precision Paper Ledger.

    Supported Order Types:
    - MARKET: Immediate execution at prevailing market price.
    - LIMIT: Fills at specified limit price or better (BUY <= limit, SELL >= limit).
    - STOP: Stop-loss order triggering market execution when stop threshold is breached.
    - STOP_LIMIT: Triggers when stop price breached; executes only at limit price or better.
    - TRAILING_STOP: Ratchets dynamic stop price relative to peak high (or trough for shorts).
    - BRACKET / OCO: Entry order with linked Take-Profit (Limit) and Stop-Loss (Stop/Trailing Stop).
    """

    def __init__(self, portfolio: Optional[Portfolio] = None):
        self.portfolio = portfolio or Portfolio.objects.filter(is_active=True).first()

    @staticmethod
    def optimize_order_for_setup(
        setup_type: Optional[str] = None,
        order_type: str = "MARKET",
        price: Optional[Decimal] = None,
        limit_price: Optional[Decimal] = None,
        ask_price: Optional[Decimal] = None,
        bid_price: Optional[Decimal] = None,
        ema_21: Optional[Decimal] = None,
    ) -> Tuple[str, Optional[Decimal], Optional[Decimal]]:
        """
        Execution Fill Optimization for trading setup archetypes:
        - For breakout setups: use MARKET or aggressive LIMIT at ask.
          (Aggressive limit pegged to ask guarantees immediate execution with slippage protection,
           or market order if ask quote is unavailable).
        - For pullback dips at 21-EMA: use LIMIT orders.
          (Resting limit order at 21-EMA or specified limit price).

        Returns: (optimized_order_type, optimized_limit_price, optimized_price)
        """
        st = (setup_type or "").upper().strip()
        ot = (order_type or "MARKET").upper().strip()

        # Support setup alias in order_type (e.g. order_type="BREAKOUT")
        if "BREAKOUT" in ot:
            st = "BREAKOUT"
        elif any(k in ot for k in ("PULLBACK", "DIP", "EMA")):
            st = "PULLBACK"

        if not st:
            return ot, limit_price, price

        # Breakout setups: use MARKET or aggressive LIMIT at ask
        if "BREAKOUT" in st:
            if ask_price is not None and ask_price > Decimal("0"):
                return "LIMIT", ask_price, ask_price
            elif ot == "LIMIT" and limit_price is not None and limit_price > Decimal("0"):
                return "LIMIT", limit_price, limit_price
            else:
                return "MARKET", None, price

        # Pullback dips at 21-EMA: use LIMIT orders
        if any(k in st for k in ("PULLBACK", "DIP", "EMA")):
            target_limit = limit_price or ema_21 or price
            return "LIMIT", target_limit, target_limit

        return ot, limit_price, price

    def route_breakout_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        quantity: Optional[int] = None,
        ask_price: Optional[Decimal] = None,
        price: Optional[Decimal] = None,
        action: str = "BUY",
        time_in_force: str = "DAY",
        **kwargs,
    ) -> Trade:
        """
        Execution Fill Optimization for Breakout Setups:
        Uses aggressive LIMIT at ask price if ask quote is available, otherwise MARKET.
        Time-in-force is DAY for intraday breakout momentum.
        """
        return self.route_order(
            portfolio=portfolio,
            stock=stock,
            action=action,
            order_type="MARKET",
            setup_type="BREAKOUT",
            quantity=quantity,
            price=price or ask_price,
            ask_price=ask_price,
            time_in_force=time_in_force,
            **kwargs,
        )

    def route_pullback_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        quantity: Optional[int] = None,
        ema_21: Optional[Decimal] = None,
        limit_price: Optional[Decimal] = None,
        price: Optional[Decimal] = None,
        action: str = "BUY",
        time_in_force: str = "GTC",
        **kwargs,
    ) -> Trade:
        """
        Execution Fill Optimization for Pullback Dips at 21-EMA:
        Uses LIMIT orders placed at the 21-EMA level or specified limit price.
        Time-in-force defaults to GTC so resting limit orders catch the dip across sessions.
        """
        return self.route_order(
            portfolio=portfolio,
            stock=stock,
            action=action,
            order_type="LIMIT",
            setup_type="PULLBACK_DIP",
            quantity=quantity,
            price=price or limit_price or ema_21,
            limit_price=limit_price or ema_21,
            ema_21=ema_21,
            time_in_force=time_in_force,
            **kwargs,
        )

    def _confirm_broker_fill(
        self,
        executor: Any,
        trade: Trade,
        attempts: int = 10,
        interval: float = 0.2,
    ) -> Trade:
        """Wait for a submitted order to fill and settle the local ledger.

        Broker APIs commonly acknowledge a market order with ``accepted``/``new``
        before the matching engine reports the fill.  A V10.1 rotation sells the
        old ETF first and sizes the buy leg from the released cash, so returning
        an acknowledged-but-unsettled sell leaves ``current_cash`` unchanged and
        the buy leg is refused as INSUFFICIENT_CASH.  Poll the broker (bounded),
        then apply the fill through ``Trade.update_position`` exactly once.
        """
        if trade is None:
            return trade
        if trade.status in ("REJECTED", "CANCELLED", "EXPIRED", "FAILED"):
            return trade

        if trade.status not in ("FILLED", "PARTIALLY_FILLED") and trade.external_order_id:
            for attempt in range(max(1, attempts)):
                try:
                    executor.update_trade_status(trade)
                except Exception as exc:
                    logger.warning(
                        "[OrderRouter] Could not confirm broker fill for Trade #%s (%s): %s",
                        trade.pk,
                        trade.stock.ticker,
                        exc,
                    )
                    break
                trade.refresh_from_db()
                if trade.status in (
                    "FILLED",
                    "PARTIALLY_FILLED",
                    "REJECTED",
                    "CANCELLED",
                    "EXPIRED",
                ):
                    break
                if attempt < attempts - 1:
                    time.sleep(interval)

        if trade.status == "FILLED" and not trade.is_settled:
            trade.update_position()
            trade.refresh_from_db()

        if trade.status != "FILLED":
            logger.warning(
                "[OrderRouter] Broker MARKET order #%s (%s) is still %s after confirmation; "
                "cash/position stay unsettled until the broker fills it.",
                trade.pk,
                trade.stock.ticker,
                trade.status,
            )
        return trade

    def route_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        action: str,  # "BUY" or "SELL"
        order_type: str = "MARKET",  # "MARKET", "LIMIT", "STOP", "STOP_LIMIT", "TRAILING_STOP"
        quantity: Optional[int] = None,
        price: Optional[Decimal] = None,  # Limit price
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        notional_value: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        is_short_authorized: bool = False,
        parent_trade: Optional[Trade] = None,
        take_profit_price: Optional[Decimal] = None,
        stop_loss_price: Optional[Decimal] = None,
        trailing_stop_pct: Optional[Decimal] = None,
        setup_type: Optional[str] = None,
        ask_price: Optional[Decimal] = None,
        bid_price: Optional[Decimal] = None,
        ema_21: Optional[Decimal] = None,
        client_order_id: Optional[str] = None,
        extra_params: Optional[Dict[str, Any]] = None,
        strategy_context: Optional[str] = None,
        extended_hours: bool = False,
        night_book: bool = False,
        decision_reference_price: Optional[Decimal] = None,
        decision_reference_source: str = "rth_close",
        confirm_fill: bool = False,
        **kwargs,
    ) -> Trade:
        """
        Validates, sizes, and routes an order to the active broker or paper ledger.
        Optionally attaches bracket orders (Take-Profit & Stop-Loss).
        """
        action = str(action).upper().strip()
        raw_order_type = str(order_type).upper().strip()
        explicit_extended = bool(extended_hours)
        session_mode = str(
            getattr(settings, "TRADING_SESSION_MODE", "regular") or "regular"
        ).strip().lower()
        advanced_legs = bool(
            extra_params
            and (
                str(extra_params.get("order_class") or "").strip().lower()
                in ("bracket", "oco", "oto")
                or extra_params.get("take_profit")
                or extra_params.get("stop_loss")
                or extra_params.get("bracket")
                or extra_params.get("trailing_stop")
            )
        )
        if not explicit_extended:
            # Session mode alone may opt a *simple* LIMIT order into the night
            # book.  Stop/trailing/bracket orders keep extended_hours=False;
            # an explicit True for those is rejected by the interlock below.
            extended_hours = bool(
                session_mode in ("extended", "twenty_three_hour")
                and raw_order_type == "LIMIT"
                and not advanced_legs
            )

        # 0. 23/5 safety interlock.  An extended-hours order is *only* valid as
        # a plain limit order: the venues reject unbounded/marketable orders in
        # the night session and Alpaca rejects brackets with extended_hours.
        # Enforce that here so no caller can accidentally attach a stop-loss or
        # an OCO to a night order.
        if extended_hours:
            bracket_requested = bool(
                take_profit_price
                or stop_loss_price
                or trailing_stop_pct
                or extra_params
                or parent_trade is not None
                or (kwargs.get("order_class") in ("bracket", "oco", "oto"))
            )
            if bracket_requested:
                raise RiskViolationError(
                    "Bracket/OCO/stop attachments are prohibited with "
                    "extended_hours=True; the 23/5 night session is limit-only.",
                    "OVERNIGHT_BRACKET_PROHIBITED",
                )
            if raw_order_type != "LIMIT":
                raise RiskViolationError(
                    f"extended_hours=True requires a LIMIT order (got "
                    f"{raw_order_type}); the night session does not accept "
                    "market or stop orders.",
                    "OVERNIGHT_LIMIT_ONLY",
                )
            if limit_price is None and price is None:
                raise RiskViolationError(
                    "an overnight LIMIT order needs an explicit limit price.",
                    "OVERNIGHT_LIMIT_ONLY",
                )
            if str(time_in_force or "DAY").upper() not in ("DAY", "GTC"):
                raise RiskViolationError(
                    f"extended_hours=True supports DAY or GTC only (got "
                    f"{time_in_force}); IOC/FOK are rejected overnight.",
                    "OVERNIGHT_LIMIT_ONLY",
                )

        # 0A. Optimize execution fill dynamics based on setup archetype
        opt_ot, opt_limit_p, opt_p = self.optimize_order_for_setup(
            setup_type=setup_type,
            order_type=raw_order_type,
            price=price or limit_price,
            limit_price=limit_price,
            ask_price=ask_price or getattr(stock, "ask_price", None),
            bid_price=bid_price or getattr(stock, "bid_price", None),
            ema_21=ema_21,
        )
        order_type = opt_ot
        if opt_limit_p is not None:
            limit_price = opt_limit_p
        if opt_p is not None:
            price = opt_p
        if extended_hours and order_type != "LIMIT":
            if explicit_extended:
                raise RiskViolationError(
                    f"extended_hours=True requires a LIMIT order (got "
                    f"{order_type}); the night session does not accept "
                    "market or stop orders.",
                    "OVERNIGHT_LIMIT_ONLY",
                )
            extended_hours = False

        # 0B. Time-in-Force normalization & validation for Alpaca / broker compatibility
        # Alpaca rules:
        # - Standalone MARKET orders must use DAY (or IOC/FOK).
        # - LIMIT and STOP orders support both DAY and GTC.
        # - Attached bracket orders (TP and SL) default to GTC.
        raw_tif = str(time_in_force).upper().strip() if time_in_force else "DAY"
        if raw_tif not in ("DAY", "GTC", "IOC", "FOK"):
            raw_tif = "DAY"

        if order_type == "MARKET" and raw_tif == "GTC" and not extra_params:
            logger.info(
                f"[OrderRouter] Normalizing GTC to DAY for MARKET order on {stock.ticker} "
                "to ensure Alpaca matching engine compatibility."
            )
            time_in_force = "DAY"
        else:
            time_in_force = raw_tif

        # Overnight/23-hour execution is a thin venue.  Market orders sweep a
        # wide book and DAY orders expire at the RTH close, leaving the book
        # unprotected; require a GTC limit/stop and a sane two-sided quote.
        session_mode = str(
            getattr(settings, "TRADING_SESSION_MODE", "regular") or "regular"
        ).strip().lower()
        # The mode enables an extended window; it does not make the venue thin
        # around the clock.  The V10.1 rotation executes at the regular open,
        # where a MARKET order is the normal, correct instrument.
        from trading.services.market_calendar import is_market_open

        in_regular_session = is_market_open(session="regular")
        if session_mode in ("extended", "twenty_three_hour") and not in_regular_session:
            if order_type == "MARKET":
                raise RiskViolationError(
                    f"MARKET orders are disabled in the {session_mode} session; place a LIMIT order.",
                    "THIN_SESSION_MARKET_ORDER",
                )
            if time_in_force == "DAY" and not explicit_extended:
                raise RiskViolationError(
                    f"DAY orders are disabled in the {session_mode} session; use GTC.",
                    "THIN_SESSION_DAY_ORDER",
                )
            bid_ref = bid_price or getattr(stock, "bid_price", None)
            ask_ref = ask_price or getattr(stock, "ask_price", None)
            quote_ref = None
            if (
                bid_ref is not None
                and ask_ref is not None
                and bid_ref > Decimal("0")
                and ask_ref > Decimal("0")
            ):
                mid = (bid_ref + ask_ref) / Decimal("2")
                quote_ref = mid
                spread_pct = ((ask_ref - bid_ref) / mid) * Decimal("100")
                if spread_pct > THIN_SESSION_SPREAD_LIMIT_PCT:
                    raise RiskViolationError(
                        f"Quote spread {spread_pct:.2f}% for {stock.ticker} exceeds the "
                        f"{THIN_SESSION_SPREAD_LIMIT_PCT:.2f}% overnight liquidity limit.",
                        "THIN_SESSION_WIDE_SPREAD",
                    )
            if quote_ref is None:
                # No two-sided quote reached the router (Stock has no bid/ask
                # columns).  Use the last completed close as the liquidity
                # reference so an overnight limit far from the market cannot
                # sweep a thin book unguarded.
                reference = getattr(stock, "latest_close_price", None)
                if reference is None or reference <= Decimal("0"):
                    raise RiskViolationError(
                        f"No two-sided quote or last close for {stock.ticker}; "
                        "refusing an overnight order without a liquidity reference.",
                        "THIN_SESSION_NO_QUOTE",
                    )
                effective = limit_price or stop_price or price
                if effective is not None and effective > Decimal("0"):
                    deviation_pct = (
                        abs(effective - reference) / reference
                    ) * Decimal("100")
                    if deviation_pct > THIN_SESSION_SPREAD_LIMIT_PCT:
                        raise RiskViolationError(
                            f"Order price {effective} is {deviation_pct:.2f}% away from "
                            f"the last close {reference} for {stock.ticker}; exceeds the "
                            f"{THIN_SESSION_SPREAD_LIMIT_PCT:.2f}% overnight liquidity limit.",
                            "THIN_SESSION_WIDE_SPREAD",
                        )

        lim_p = limit_price if limit_price is not None else (price if order_type in ("LIMIT", "STOP_LIMIT") else None)
        stp_p = stop_price
        tp_pct = trail_percent if trail_percent is not None else (trailing_stop_pct if order_type == "TRAILING_STOP" else None)

        nominal_p = (
            (lim_p if (lim_p is not None and lim_p > Decimal("0")) else None)
            or (stp_p if (stp_p is not None and stp_p > Decimal("0")) else None)
            or (price if (price is not None and price > Decimal("0")) else None)
            or stock.latest_close_price
        )
        if nominal_p is None or nominal_p <= Decimal("0"):
            # Never invent a $100 fill price.  Without a real quote or a
            # caller-supplied limit/stop, the order cannot be sized or risk
            # checked and must be rejected.
            raise RiskViolationError(
                f"No usable market price for {stock.ticker}; refusing to route {action} {order_type}.",
                "NO_MARKET_PRICE",
            )

        if quantity is None:
            if notional_value and notional_value > 0:
                quantity = max(1, int(float(notional_value) / float(nominal_p)))
            else:
                quantity = 1

        # Never route a zero/negative quantity. This is what produced the
        # "BUY 0 shares" rows users saw: a caller passed an empty position size
        # and the broker executor silently coerced it (or recorded it as-is).
        try:
            qty_decimal = Decimal(str(quantity)).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
        except (ArithmeticError, TypeError, ValueError):
            raise RiskViolationError(
                f"Invalid order quantity for {stock.ticker}: {quantity!r}",
                "INVALID_QUANTITY",
            )
        if qty_decimal <= 0:
            raise RiskViolationError(
                f"A positive order quantity is required for {stock.ticker} "
                f"({action} {order_type}); received {quantity}.",
                "ZERO_QUANTITY",
            )
        # Whole shares stay ints; fractional positions liquidate their exact
        # units (brokers support fractional market orders).
        quantity = (
            int(qty_decimal)
            if qty_decimal == qty_decimal.to_integral_value()
            else qty_decimal
        )

        # 0C. Concurrency Mutex & Check-Then-Act Race Prevention
        # Serialize concurrent routing per (broker account, stock, action).
        # Account scope matters because two ``Portfolio`` rows can point at
        # the same live broker book; a pk-scoped key would let them race.
        lock_key = _sor_lock_key(portfolio, stock, action)
        lock_acquired, lock_token = _acquire_sor_lock(lock_key, timeout=15)
        if not lock_acquired:
            logger.debug(f"[OrderRouter] Blocking order due to risk rule: {self.strategy if hasattr(self, 'strategy') else ''}")
            raise RiskViolationError(
                f"Concurrent Order Contention: Another order for {stock.ticker} ({action}) "
                f"is currently being processed. Duplicate order blocked to eliminate race conditions.",
                "DUPLICATE_ORDER",
            )

        try:
            # Everything after the lock is inside try/finally.  A pre-try DB
            # probe here used to raise and leak the OS lock into this thread's
            # reentrant cache, silently bypassing it while other processes
            # stayed blocked (#279).
            allow_duplicate = kwargs.get("allow_duplicate", False)
            is_liquidation = kwargs.get("is_liquidation", False)
            is_short_cover = kwargs.get("is_short_cover", False) or (portfolio.positions.filter(stock=stock, quantity__lt=0).exists())
            # Cash read under the per-symbol lock, before the risk gate: a
            # concurrent fill may have committed since the caller loaded the
            # portfolio object.
            portfolio.refresh_from_db(
                fields=[
                    "current_cash",
                    "total_value",
                    "broker_buying_power",
                    "broker_total_equity",
                ]
            )
            # Atomic in-flight duplicate order check inside critical section (60-second window)
            # Never block buy-to-cover orders and exclude expired orders (Resolves OMS-02)
            if parent_trade is None and action == "BUY" and not allow_duplicate and not is_short_cover:
                with transaction.atomic():
                    # Serialize order checks per portfolio to eliminate Check-Then-Act TOCTOU race conditions
                    Portfolio.objects.select_for_update().filter(pk=portfolio.pk).first()
                    sixty_secs_ago = timezone.now() - timedelta(seconds=60)
                    existing_recent_or_inflight = Trade.objects.filter(
                        portfolio=portfolio,
                        stock=stock,
                        trade_type="BUY",
                        parent_trade__isnull=True,
                    ).filter(
                        Q(status__in=OPEN_ORDER_STATUSES, is_settled=False)
                        | Q(created_at__gte=sixty_secs_ago)
                    ).exclude(status__in=["REJECTED", "CANCELLED", "EXPIRED"]).first()

                    if existing_recent_or_inflight:
                        trade_ref = f"(Trade #{existing_recent_or_inflight.id} - {existing_recent_or_inflight.order_type})"
                        logger.warning(
                            f"[OrderRouter] BLOCKED BUY {stock.ticker}: Duplicate Order Prohibited within 60-second window. "
                            f"Order {trade_ref} is already active or was submitted in the last 60 seconds."
                        )
                        logger.debug(f"[OrderRouter] Blocking order due to risk rule: {self.strategy if hasattr(self, 'strategy') else ''}")
                        raise RiskViolationError(
                            f"Duplicate Order Prohibited: A BUY order for {stock.ticker} was already submitted "
                            f"within the last 60 seconds {trade_ref}. Additional buy blocked to prevent order accumulation.",
                            "DUPLICATE_ORDER",
                        )

            if parent_trade is None and action == "SELL" and not is_short_authorized:
                pos = portfolio.positions.filter(stock=stock).first()
                owned_qty = pos.quantity if (pos and pos.quantity > 0) else 0
                in_flight_sells = sum(
                    t.quantity for t in Trade.objects.filter(
                        portfolio=portfolio,
                        stock=stock,
                        trade_type="SELL",
                        status__in=OPEN_ORDER_STATUSES,
                        is_settled=False,
                        parent_trade__isnull=True,
                    )
                )
                available_shares = max(0, owned_qty - in_flight_sells)
                if available_shares <= 0:
                    reason = (
                        f"Naked Shorting / Duplicate Sell Prohibited: Requested to SELL {quantity} shares of {stock.ticker}, "
                        f"but portfolio has 0 available shares ({owned_qty} owned, {in_flight_sells} in-flight)."
                    )
                    logger.warning(f"[OrderRouter] BLOCKED SELL {stock.ticker}: {reason}")
                    logger.debug(f"[OrderRouter] Blocking order due to risk rule: {self.strategy if hasattr(self, 'strategy') else ''}")
                    raise RiskViolationError(reason, "NAKED_SHORT_PROHIBITED")
                elif quantity > available_shares:
                    # Flaw 7: Clamp closing SELL order quantity to available_shares to prevent accidental short flipping
                    logger.warning(
                        f"[OrderRouter] Clamping SELL order quantity from {quantity} to {available_shares} "
                        f"for {stock.ticker} to prevent accidental short flipping."
                    )
                    quantity = available_shares

            # 1. Pre-Trade Risk Gatekeeper Validation
            risk_mgr = get_risk_manager()
            risk_res = risk_mgr.validate_order(
                portfolio=portfolio,
                stock=stock,
                order_type=order_type,
                quantity=quantity,
                price=nominal_p,
                total_value=notional_value,
                action=action,
                limit_price=lim_p,
                stop_price=stp_p,
                trail_percent=tp_pct,
                is_short_authorized=is_short_authorized,
                parent_trade=parent_trade,
                strategy_context=strategy_context,
                is_liquidation=is_liquidation,
            )
            if not risk_res.is_approved:
                logger.warning(
                    f"[OrderRouter] Risk Guardrail BLOCKED {action} {order_type} for {stock.ticker}: "
                    f"{risk_res.rejection_reason} [{risk_res.risk_code}]"
                )
                logger.debug(f"[OrderRouter] Blocking order due to risk rule: {self.strategy if hasattr(self, 'strategy') else ''}")
                raise RiskViolationError(risk_res.rejection_reason or "Risk check failed", risk_res.risk_code or "RISK_REJECTED")

            # 2. Check Execution Mode (Broker vs Paper Ledger)
            sys_settings = SystemSettings.get_settings()
            is_broker_mode = (sys_settings.execution_mode == "broker")
            is_broker_connected = _is_broker_connected(portfolio)

            if extended_hours and not (is_broker_mode and is_broker_connected):
                if explicit_extended:
                    raise RiskViolationError(
                        "extended-hours orders require a connected live broker; "
                        "the paper ledger has no overnight book.",
                        "OVERNIGHT_REQUIRES_BROKER",
                    )
                # A session-mode auto-flag on a paper ledger has no night book
                # to gate on; simulate it in the regular session instead of
                # leaving a pending night row that never fills.
                logger.warning(
                    "[OrderRouter] auto extended-hours on a paper ledger; "
                    "submitting it without the night flag."
                )
                extended_hours = False

            trade = None
            if is_broker_mode and is_broker_connected:
                executor = _get_broker_executor(portfolio)
                if extended_hours and not getattr(
                    executor, "supports_extended_hours", False
                ):
                    raise RiskViolationError(
                        "The connected broker executor does not support "
                        "extended-hours orders; refusing to submit a 23/5 "
                        "night order through it.",
                        "OVERNIGHT_BROKER_UNSUPPORTED",
                    )
                tracking_client_order_id = client_order_id or f"sor_{portfolio.id}_{stock.ticker}_{uuid.uuid4().hex[:12]}"
                submission_start = timezone.now()

                # If placing a SELL order (or covering short), cancel any active/pending orders
                # on this stock first so the broker releases any held shares (prevents HTTP 400 'held for orders').
                if (action == "SELL" and not is_short_authorized) or (action == "BUY" and is_short_authorized):
                    conflicting_trades = Trade.objects.filter(
                        portfolio=portfolio,
                        stock=stock,
                        trade_type=action,
                        status__in=OPEN_ORDER_STATUSES
                    ).exclude(order_type="MARKET")
                    if conflicting_trades.exists():
                        logger.info(f"[OrderRouter] Cancelling {conflicting_trades.count()} open orders for {stock.ticker} to release held shares prior to {action}")
                        for ct in conflicting_trades:
                            try:
                                self.cancel_order(ct.id, reason=f"Cancelled prior to {action} {quantity} shares")
                            except Exception as ce:
                                logger.warning(f"[OrderRouter] Failed to cancel open order #{ct.id} for {stock.ticker}: {ce}")

                try:
                    trade = executor.place_advanced_order(
                        portfolio=portfolio,
                        stock=stock,
                        action=action,
                        order_type=order_type,
                        quantity=quantity,
                        price=lim_p or nominal_p,
                        stop_price=stp_p,
                        trail_percent=tp_pct,
                        trail_amount=trail_amount,
                        notional_value=notional_value,
                        time_in_force=time_in_force,
                        is_short_authorized=is_short_authorized,
                        parent_trade=parent_trade,
                        client_order_id=tracking_client_order_id,
                        extra_params=extra_params,
                        extended_hours=extended_hours,
                        night_book=night_book,
                    )
                except Exception as broker_exc:
                    logger.error(
                        f"[OrderRouter] Broker API error placing {order_type} {action} {quantity} shs {stock.ticker}: {broker_exc}"
                    )
                    err_msg = str(broker_exc)
                    AutomationLog.objects.create(
                        action="BROKER_ORDER_ERROR",
                        status="ERROR",
                        details=f"Broker error for {stock.ticker} ({order_type} {action} {quantity}): {broker_exc}.",
                        signals_count=0,
                        trades_count=0,
                        total_value=portfolio.total_value,
                    )
                    # The executor created its own PENDING record with this client
                    # order id before calling the broker; reuse it instead of
                    # minting a second rejection row for the same attempt.
                    trade = Trade.objects.filter(
                        portfolio=portfolio,
                        external_order_id=tracking_client_order_id,
                    ).order_by("-created_at").first()
                    if not trade:
                        trade = Trade.objects.filter(
                            portfolio=portfolio,
                            stock=stock,
                            status="PENDING",
                            created_at__gte=submission_start,
                        ).order_by("-created_at").first()

                    # A timeout/connection reset does not prove the broker
                    # rejected the order: it may already be working.  Marking it
                    # REJECTED released the symbol and let the next cycle submit
                    # a duplicate.  Reconcile by client_order_id first; only a
                    # deterministic broker rejection is terminal.
                    ambiguous = not is_deterministic_rejection(broker_exc)
                    broker_order_id = None
                    terminal_status = None
                    if ambiguous and hasattr(
                        executor, "get_order_by_client_order_id"
                    ):
                        try:
                            found = executor.get_order_by_client_order_id(
                                tracking_client_order_id
                            )
                            if isinstance(found, dict):
                                broker_order_id = (
                                    found.get("id")
                                    or found.get("brokerage_order_id")
                                    or found.get("order_id")
                                )
                                found_status = str(
                                    found.get("status") or ""
                                ).upper()
                            elif found is not None:
                                broker_order_id = (
                                    getattr(found, "external_order_id", None)
                                    or getattr(found, "id", None)
                                )
                                found_status = str(
                                    getattr(found, "status", "") or ""
                                ).upper()
                            else:
                                found_status = ""
                            if not isinstance(broker_order_id, (str, int)) or not broker_order_id:
                                broker_order_id = None
                            # The broker lookup can prove the order already
                            # died; do not keep it open forever.
                            if found_status in ("REJECTED", "FAILED"):
                                terminal_status = "REJECTED"
                                ambiguous = False
                            elif found_status in ("CANCELED", "CANCELLED"):
                                terminal_status = "CANCELLED"
                                ambiguous = False
                            elif found_status == "EXPIRED":
                                terminal_status = "EXPIRED"
                                ambiguous = False
                        except Exception as rec_exc:
                            logger.debug(
                                f"[OrderRouter] client_order_id reconciliation failed for {tracking_client_order_id}: {rec_exc}"
                            )

                    if ambiguous:
                        # Keep the row open so the broker poller settles the real
                        # fill; the duplicate guard then blocks a resubmission.
                        if not trade:
                            trade = Trade.objects.create(
                                portfolio=portfolio,
                                stock=stock,
                                trade_type=action,
                                order_type=order_type,
                                quantity=quantity,
                                price=nominal_p,
                                status="SUBMITTED",
                                external_order_id=str(
                                    broker_order_id or tracking_client_order_id
                                ),
                                error_message=err_msg[:500],
                            )
                        else:
                            trade.status = "SUBMITTED"
                            trade.external_order_id = str(
                                broker_order_id or tracking_client_order_id
                            )
                            trade.error_message = (
                                f"Broker submission result unknown ({err_msg}); "
                                "pending reconciliation by client_order_id."
                            )[:500]
                            trade.save(
                                update_fields=[
                                    "status",
                                    "external_order_id",
                                    "error_message",
                                ]
                            )
                    else:
                        # For live broker portfolios, never fake a filled paper
                        # trade.  A deterministic rejection (or a broker lookup
                        # that proves the order is dead) is terminal.
                        final_status = terminal_status or "REJECTED"
                        if not trade:
                            Trade.objects.create(
                                portfolio=portfolio,
                                stock=stock,
                                trade_type=action,
                                order_type=order_type,
                                quantity=quantity,
                                price=nominal_p,
                                status=final_status,
                                external_order_id=str(
                                    broker_order_id or tracking_client_order_id
                                ),
                                error_message=err_msg[:500],
                            )
                        else:
                            trade.status = final_status
                            if broker_order_id:
                                trade.external_order_id = str(broker_order_id)
                            trade.error_message = err_msg[:500]
                            trade.save(
                                update_fields=[
                                    "status",
                                    "external_order_id",
                                    "error_message",
                                ]
                            )
                    raise Exception(f"Broker order submission failed for {stock.ticker}: {err_msg}")
            else:
                # Paper Ledger Execution
                if order_type == "MARKET":
                    # Market order fills immediately
                    try:
                        trade = Trade.record_filled_trade(
                            portfolio=portfolio,
                            stock=stock,
                            trade_type=action,
                            quantity=quantity,
                            price=nominal_p,
                            order_type="MARKET",
                            time_in_force=time_in_force,
                            is_short_authorized=is_short_authorized,
                            parent_trade=parent_trade,
                            enforce_cash=True,
                        )
                    except ValueError as cash_err:
                        raise RiskViolationError(
                            str(cash_err), "INSUFFICIENT_CASH"
                        ) from cash_err
                    logger.info(
                        f"[OrderRouter] Filled PAPER MARKET {action} {quantity} shs {stock.ticker} @ ${nominal_p:.2f} (Trade #{trade.id})"
                    )
                else:
                    # Advanced order: open pending order in the order book
                    trade = Trade.create_pending_order(
                        portfolio=portfolio,
                        stock=stock,
                        trade_type=action,
                        quantity=quantity,
                        order_type=order_type,
                        price=nominal_p,
                        limit_price=lim_p,
                        stop_price=stp_p,
                        trail_percent=tp_pct,
                        trail_amount=trail_amount,
                        time_in_force=time_in_force,
                        is_short_authorized=is_short_authorized,
                        parent_trade=parent_trade,
                    )
                    logger.info(
                        f"[OrderRouter] Created PENDING {order_type} {action} {quantity} shs {stock.ticker} (Trade #{trade.id}) "
                        f"Limit: {lim_p}, Stop: {stp_p}, Trail: {tp_pct}%, TIF: {time_in_force}"
                    )

            # 2b. Tag the ledger row.  The 20:30 cutoff and the dashboard both
            # need to find guarded 23/5 night-book orders.  Extended-hours
            # capability alone (pre-market/after-hours in ``extended`` or
            # ``twenty_three_hour`` mode) is *not* a night-book order and must
            # not be cancelled by the 20:30 maintenance (#299).
            if trade is not None and night_book and not trade.is_overnight:
                trade.is_overnight = True
                trade.save(update_fields=["is_overnight"])

            # 2c. Record the decision/submit references on the ledger row before
            # any fill confirmation.  Execution quality is computed from these
            # prices by the post-save hook when the broker reports the fill, so
            # a partial or delayed fill is still measured against the same
            # decision.  No reference -> the row stays explicitly unknown.
            if trade is not None:
                from trading.services.execution_quality import (
                    apply_execution_quality,
                )

                apply_execution_quality(
                    trade,
                    decision_reference=decision_reference_price,
                    decision_reference_source=decision_reference_source,
                    submit_reference=(lim_p if lim_p is not None else nominal_p),
                )

            # Market orders are the V10.1 rotation leg (sell releases cash for
            # the buy).  Confirm the broker fill and settle locally before the
            # caller computes the next leg's buying power.  Overnight callers
            # pass ``confirm_fill`` for their limit sells for the same reason.
            if (
                trade is not None
                and is_broker_mode
                and is_broker_connected
                and (order_type == "MARKET" or confirm_fill)
            ):
                trade = self._confirm_broker_fill(executor, trade)
                if trade is not None:
                    from trading.services.execution_quality import (
                        recompute_trade_quality,
                    )

                    recompute_trade_quality(trade)

            # 3. Handle Attached Bracket Orders (Take-Profit & Stop-Loss)
            has_bracket_params = bool(
                (take_profit_price and take_profit_price > Decimal("0"))
                or (trailing_stop_pct and trailing_stop_pct > Decimal("0"))
                or (stop_loss_price and stop_loss_price > Decimal("0"))
            )

            if trade:
                is_filled = (trade.status == "FILLED")
                is_valid_entry = (action == "BUY") or (action == "SELL" and is_short_authorized)

                if is_valid_entry and has_bracket_params and trade.status not in ("REJECTED", "CANCELLED", "EXPIRED"):
                    bracket_opposite_action = "BUY" if (action == "SELL" and is_short_authorized) else "SELL"

                    if is_filled:
                        # 1. Attach Stop-Loss / Trailing-Stop order FIRST (Capital Protection Priority, Resolves OMS-01)
                        if stop_loss_price and stop_loss_price > Decimal("0"):
                            try:
                                self.route_order(
                                    portfolio=portfolio,
                                    stock=stock,
                                    action=bracket_opposite_action,
                                    order_type="STOP",
                                    quantity=quantity,
                                    stop_price=stop_loss_price,
                                    price=nominal_p,
                                    time_in_force="GTC",
                                    parent_trade=trade,
                                    is_short_authorized=False,
                                )
                            except Exception as stop_e:
                                logger.error(f"[OrderRouter] Failed to attach required Stop Loss for {stock.ticker}: {stop_e}")
                        elif trailing_stop_pct and trailing_stop_pct > Decimal("0"):
                            try:
                                self.route_order(
                                    portfolio=portfolio,
                                    stock=stock,
                                    action=bracket_opposite_action,
                                    order_type="TRAILING_STOP",
                                    quantity=quantity,
                                    trail_percent=trailing_stop_pct,
                                    price=nominal_p,
                                    time_in_force="GTC",
                                    parent_trade=trade,
                                    is_short_authorized=False,
                                )
                            except Exception as stop_e:
                                logger.error(f"[OrderRouter] Failed to attach required Trailing Stop for {stock.ticker}: {stop_e}")

                        # 2. Attach Take-Profit Limit order (GTC)
                        if take_profit_price and take_profit_price > Decimal("0"):
                            try:
                                self.route_order(
                                    portfolio=portfolio,
                                    stock=stock,
                                    action=bracket_opposite_action,
                                    order_type="LIMIT",
                                    quantity=quantity,
                                    price=take_profit_price,
                                    limit_price=take_profit_price,
                                    time_in_force="GTC",
                                    parent_trade=trade,
                                    is_short_authorized=False,
                                )
                            except Exception as tp_e:
                                logger.warning(f"[OrderRouter] Take Profit attachment failed ({tp_e}); stop loss remains active.")
                    elif trade.status in ("PENDING", "SUBMITTED", "NEW", "ACCEPTED", "TRIGGERED"):
                        # Pending entry order: preserve bracket spec so it attaches immediately upon fill
                        bracket_meta = (
                            f"[ATTACH_BRACKET:tp={take_profit_price or ''};"
                            f"sl={stop_loss_price or ''};ts={trailing_stop_pct or ''}]"
                        )
                        trade.error_message = f"{trade.error_message or ''} {bracket_meta}".strip()
                        trade.save(update_fields=["error_message"])

            if trade:
                try:
                    from trading.services.notification_service import get_notification_publisher
                    get_notification_publisher().publish_trade(trade)
                except Exception:
                    pass

            return trade
        finally:
            _release_sor_lock(lock_key, lock_token)

    def evaluate_pending_orders(
        self,
        portfolio: Optional[Portfolio] = None,
        ticks: Optional[Dict[str, Decimal]] = None,
        session_guard: bool = False,
    ) -> List[Trade]:
        """
        High-Frequency Engine evaluating all open PENDING / SUBMITTED / TRIGGERED orders
        against live market ticks.
        Executes fills atomically with guaranteed position and cash synchronization.

        ``session_guard`` (used by the live daemon) refuses to fill a paper DAY
        order before its own session opens; direct/test callers keep the older
        evaluation-only behavior.
        """
        p = portfolio or self.portfolio
        if not p:
            return []

        if ticks is None:
            ticks = {}

        now_et = None
        if session_guard:
            from trading.services.market_calendar import get_eastern_time

            now_et = get_eastern_time()

        pending_orders = list(
            Trade.objects.filter(
                portfolio=p,
                status__in=[
                    "PENDING",
                    "SUBMITTED",
                    "TRIGGERED",
                    "PARTIALLY_FILLED",
                ],
                is_settled=False,
                # A guarded night order must be reconciled from the broker's
                # overnight fills, never filled locally against a stale regular
                # session print.  This loop has no overnight quote, so it would
                # otherwise invent a fill at the RTH close.
                is_overnight=False,
            ).select_related("stock", "portfolio", "parent_trade")
        )

        if not pending_orders:
            return []

        from trading.services.db_concurrency import atomic_transaction

        filled_trades = []

        for trade in pending_orders:
            # Check DB freshness to prevent evaluating orders cancelled by sibling OCO fills earlier in the loop
            trade_status = Trade.objects.filter(pk=trade.pk).values_list("status", flat=True).first()
            if not trade_status or trade_status not in (
                "PENDING",
                "SUBMITTED",
                "TRIGGERED",
                "PARTIALLY_FILLED",
            ):
                continue

            # A paper DAY order submitted after the close belongs to the next
            # session.  The evening evaluator must not fill it against a stale
            # close before that session actually opens (residual of #140).
            if (
                session_guard
                and now_et is not None
                and (trade.time_in_force or "DAY").upper().strip() == "DAY"
                and trade.created_at
            ):
                from trading.services.market_calendar import (
                    day_order_session,
                    session_open_passed,
                )

                is_broker_order = bool(
                    trade.snaptrade_order_id
                    or (
                        trade.external_order_id
                        and not trade.external_order_id.startswith("ORD-")
                    )
                )
                if not is_broker_order and not session_open_passed(
                    day_order_session(trade.created_at), now_et
                ):
                    continue

            # Double-fill prevention & partial-fill safety for OCO bracket child orders
            if trade.parent_trade_id:
                sibling_filled = Trade.objects.filter(
                    parent_trade_id=trade.parent_trade_id,
                    status__in=["FILLED", "PARTIALLY_FILLED"],
                ).exclude(pk=trade.pk).first()
                if sibling_filled:
                    needs_sibling_cancel = False
                    with atomic_transaction():
                        trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                        if trade_db.status in ("PENDING", "SUBMITTED", "TRIGGERED"):
                            sibling_fill_qty = sibling_filled.filled_quantity if (sibling_filled.filled_quantity and sibling_filled.filled_quantity > 0) else (
                                sibling_filled.quantity if sibling_filled.status == "FILLED" else 0
                            )
                            if sibling_fill_qty >= trade_db.quantity:
                                # Do not flip the row to CANCELLED until the
                                # broker confirms: the opposite leg may still be
                                # working, and a local cancel would release the
                                # symbol while it can still fill.
                                trade_db.error_message = (
                                    f"OCO bracket completion: Sibling Trade #{sibling_filled.id} "
                                    f"filled ({sibling_fill_qty} shs); awaiting broker "
                                    "cancellation confirmation."
                                )
                                trade_db.save(update_fields=["error_message"])
                                needs_sibling_cancel = True
                            elif sibling_fill_qty > 0 and sibling_fill_qty < trade_db.quantity:
                                remaining_qty = trade_db.quantity - sibling_fill_qty
                                trade_db.quantity = remaining_qty
                                trade_db.error_message = f"Quantity decremented by {sibling_fill_qty} to {remaining_qty} due to partial fill on sibling Trade #{sibling_filled.id}."
                                trade_db.save(update_fields=["quantity", "error_message"])
                                logger.info(
                                    f"[OrderRouter] OCO Partial Fill Safety: Sibling #{sibling_filled.id} filled {sibling_fill_qty} shs; "
                                    f"decremented Trade #{trade_db.id} quantity to {remaining_qty} to keep open position protected."
                                )
                    if needs_sibling_cancel:
                        self.cancel_order(
                            trade.pk,
                            reason=(
                                "Cancelled by OCO bracket completion: Sibling "
                                f"Trade #{sibling_filled.id} already filled."
                            ),
                        )
                        continue

            ticker = trade.stock.ticker

            # Time-in-force expiration check: DAY orders expire at end of session
            # If trade has DAY TIF and was created on a previous date, mark CANCELLED/EXPIRED
            if (trade.time_in_force or "DAY").upper().strip() == "DAY" and trade.created_at:
                from trading.services.market_calendar import (
                    day_order_session,
                    session_close_passed,
                )

                # Compare against the order's own session close, not the ET
                # calendar date: after 16:00 the evening evaluator must expire
                # the DAY order instead of filling it at a night print, and the
                # order stays queued until its session (which may be the next
                # one for an after-hours submission).  Broker orders expire at
                # the broker; flipping them locally would release the symbol
                # while the broker may still work the order.  Paper/simulated
                # ids start with ``ORD-``; only real broker ids are reconciled
                # by the broker, not locally expired.
                is_broker_order = bool(
                    trade.snaptrade_order_id
                    or (
                        trade.external_order_id
                        and not trade.external_order_id.startswith("ORD-")
                    )
                )
                if (
                    not is_broker_order
                    and session_close_passed(
                        day_order_session(trade.created_at)
                    )
                ):
                    with atomic_transaction():
                        trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                        if trade_db.status in (
                            "PENDING",
                            "SUBMITTED",
                            "TRIGGERED",
                            "PARTIALLY_FILLED",
                        ):
                            if (
                                trade_db.filled_quantity
                                and trade_db.filled_quantity > 0
                                and not trade_db.is_settled
                            ):
                                trade_db.update_position()
                            trade_db.status = "CANCELLED"
                            trade_db.error_message = "Expired: Paper DAY order expired at end of session."
                            trade_db.save(update_fields=["status", "error_message"])
                            logger.info(f"[OrderRouter] Expired stale paper DAY order #{trade_db.id} ({ticker}).")
                    continue

            cur_price = ticks.get(ticker)
            if cur_price is None or cur_price <= Decimal("0"):
                # No quote for this ticker in the current evaluation pass.  Do
                # not substitute $100 (or a stale close): that can trigger a
                # stop/limit fill at a price the market never traded.
                continue

            cur_p = Decimal(str(cur_price))
            ot = (trade.order_type or "MARKET").upper().strip()
            tt = (trade.trade_type or "BUY").upper().strip()
            should_fill = False
            fill_price = cur_p
            triggered_now = False

            # -----------------------------------------------------------------
            # 1. LIMIT ORDER EVALUATION
            # -----------------------------------------------------------------
            if ot == "LIMIT":
                limit_p = trade.limit_price or trade.price
                if limit_p:
                    if tt == "BUY" and cur_p <= limit_p:
                        should_fill = True
                        fill_price = min(cur_p, limit_p)
                    elif tt == "SELL" and cur_p >= limit_p:
                        should_fill = True
                        fill_price = max(cur_p, limit_p)

            # -----------------------------------------------------------------
            # 2. STOP ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "STOP":
                stop_p = trade.stop_price or trade.price
                if stop_p:
                    if tt == "SELL" and cur_p <= stop_p:
                        # Stop-loss triggered on downside breach
                        should_fill = True
                        fill_price = cur_p
                    elif tt == "BUY" and cur_p >= stop_p:
                        # Breakout or short-squeeze cover stop triggered on upside breach
                        should_fill = True
                        fill_price = cur_p

            # -----------------------------------------------------------------
            # 3. STOP_LIMIT ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "STOP_LIMIT":
                stop_p = trade.stop_price
                limit_p = trade.limit_price or trade.price

                if trade.status == "TRIGGERED":
                    # Already triggered; check limit condition
                    if tt == "SELL" and cur_p >= limit_p:
                        should_fill = True
                        fill_price = max(cur_p, limit_p)
                    elif tt == "BUY" and cur_p <= limit_p:
                        should_fill = True
                        fill_price = min(cur_p, limit_p)
                else:
                    # Check stop trigger
                    if (tt == "SELL" and stop_p and cur_p <= stop_p) or (tt == "BUY" and stop_p and cur_p >= stop_p):
                        # The trigger is a write: re-read under a row lock so a
                        # cancel that committed after our freshness check is
                        # never overwritten back to TRIGGERED (and then filled).
                        with atomic_transaction():
                            trade_db = Trade.objects.select_for_update().get(
                                pk=trade.pk
                            )
                            if trade_db.status not in (
                                "PENDING",
                                "SUBMITTED",
                                "TRIGGERED",
                            ):
                                continue
                            if trade_db.status != "TRIGGERED":
                                trade_db.status = "TRIGGERED"
                                trade_db.save(update_fields=["status"])
                        trade.status = "TRIGGERED"
                        triggered_now = True
                        # Immediately check limit condition if price satisfied
                        if tt == "SELL" and limit_p and cur_p >= limit_p:
                            should_fill = True
                            fill_price = max(cur_p, limit_p)
                        elif tt == "BUY" and limit_p and cur_p <= limit_p:
                            should_fill = True
                            fill_price = min(cur_p, limit_p)

            # -----------------------------------------------------------------
            # 4. TRAILING_STOP ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "TRAILING_STOP":
                if tt == "SELL":
                    # Long position trailing stop: ratchets UP with new peak price
                    watermark = max(trade.peak_price or cur_p, cur_p)
                    needs_save = False
                    if watermark != trade.peak_price:
                        trade.peak_price = watermark
                        needs_save = True

                    if trade.trail_percent and trade.trail_percent > Decimal("0"):
                        dynamic_stop = watermark * (Decimal("1.00") - (trade.trail_percent / Decimal("100.00")))
                    elif trade.trail_amount and trade.trail_amount > Decimal("0"):
                        dynamic_stop = watermark - trade.trail_amount
                    else:
                        dynamic_stop = trade.stop_price or (watermark * Decimal("0.95"))

                    if trade.stop_price != dynamic_stop:
                        trade.stop_price = dynamic_stop
                        needs_save = True

                    if needs_save:
                        trade.save(update_fields=["peak_price", "stop_price"])

                    if cur_p <= dynamic_stop:
                        should_fill = True
                        fill_price = cur_p

                elif tt == "BUY":
                    # Short position trailing stop: ratchets DOWN with new lowest trough
                    watermark = min(trade.peak_price or cur_p, cur_p)
                    needs_save = False
                    if watermark != trade.peak_price:
                        trade.peak_price = watermark
                        needs_save = True

                    if trade.trail_percent and trade.trail_percent > Decimal("0"):
                        dynamic_stop = watermark * (Decimal("1.00") + (trade.trail_percent / Decimal("100.00")))
                    elif trade.trail_amount and trade.trail_amount > Decimal("0"):
                        dynamic_stop = watermark + trade.trail_amount
                    else:
                        dynamic_stop = trade.stop_price or (watermark * Decimal("1.05"))

                    if trade.stop_price != dynamic_stop:
                        trade.stop_price = dynamic_stop
                        needs_save = True

                    if needs_save:
                        trade.save(update_fields=["peak_price", "stop_price"])

                    if cur_p >= dynamic_stop:
                        should_fill = True
                        fill_price = cur_p

            # -----------------------------------------------------------------
            # 5. MARKET ORDER (FALLBACK / SUBMITTED)
            # -----------------------------------------------------------------
            elif ot == "MARKET":
                should_fill = True
                fill_price = cur_p

            # -----------------------------------------------------------------
            # ATOMIC EXECUTION & FILL
            # -----------------------------------------------------------------
            if should_fill:
                from trading.services.process_lock import (
                    interprocess_lock,
                    pending_order_fill_lock_name,
                )

                # One evaluator at a time may act on this order, across
                # processes.  The name follows the broker account (bounded
                # file count) and the lock path is scoped to this database.
                with interprocess_lock(
                    pending_order_fill_lock_name(p)
                ) as fill_lock:
                    if not fill_lock:
                        logger.info(
                            "[OrderRouter] Pending order #%s (%s) is being evaluated "
                            "in another process; skipping this pass.",
                            trade.pk,
                            ticker,
                        )
                        continue

                    # ---------------------------------------------------------
                    # PHASE 1 (short write transaction): validate the local
                    # order and collect what the broker call needs.  No network.
                    # ---------------------------------------------------------
                    pending_sibling_cancel = None
                    with atomic_transaction():
                        trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                        if trade_db.status in ("FILLED", "CANCELLED", "REJECTED") or trade_db.is_settled:
                            continue

                        if trade_db.parent_trade_id:
                            # Lock all sibling trades under the parent trade to serialize bracket execution across threads
                            _ = list(Trade.objects.select_for_update().filter(parent_trade_id=trade_db.parent_trade_id))
                            sibling_filled = Trade.objects.filter(
                                parent_trade_id=trade_db.parent_trade_id,
                                status="FILLED",
                            ).exclude(pk=trade_db.pk).first()
                            if sibling_filled:
                                # Never mark this leg cancelled before the broker
                                # confirms; the live opposite leg is handled in
                                # PHASE 4 / the retry loop.
                                pending_sibling_cancel = sibling_filled

                        # Carry over short authorization flag so update_position executes open_short
                        is_short_auth = getattr(trade, "is_short_authorized", False) or bool(trade_db.error_message and "[SHORT]" in trade_db.error_message)
                        if is_short_auth:
                            trade_db.is_short_authorized = True

                        # Pre-fill Naked Short / Position Guardrail:
                        # Verify portfolio actually owns sufficient shares to fill this sell order
                        if tt == "SELL" and not is_short_auth:
                            pos = Position.objects.select_for_update().filter(portfolio=p, stock=trade_db.stock).first()
                            owned_qty = pos.quantity if (pos and pos.quantity > 0) else 0
                            if owned_qty < trade_db.quantity:
                                logger.warning(
                                    f"[OrderRouter] BLOCKED SELL Trade #{trade_db.id} ({ticker}): "
                                    f"Owned {owned_qty} < order qty {trade_db.quantity}. Cancelling to prevent naked shorting / double fill."
                                )
                                trade_db.status = "CANCELLED"
                                trade_db.error_message = (
                                    f"Cancelled by Risk Control: Insufficient shares owned ({owned_qty} < {trade_db.quantity}) "
                                    f"to fill sell order."
                                )
                                trade_db.save(update_fields=["status", "error_message"])
                                continue

                        sys_settings = SystemSettings.get_settings()
                        is_broker_mode = (sys_settings.execution_mode == "broker")
                        is_broker_connected = _is_broker_connected(p)
                        broker_executor = (
                            _get_broker_executor(p)
                            if is_broker_mode and is_broker_connected
                            else None
                        )
                        # Internally managed order -> dispatch a market order.
                        # Order already resting at the broker -> query its status.
                        broker_owned = bool(
                            trade_db.snaptrade_order_id
                            or (
                                trade_db.external_order_id
                                and not trade_db.external_order_id.startswith(
                                    "ORD-"
                                )
                            )
                        )
                        if broker_owned and broker_executor is None:
                            # The broker owns this order and we cannot query it
                            # (mode switched to paper or credentials lost).  A
                            # local fill would double-apply the ledger.
                            trade_db.error_message = (
                                "Broker-owned order cannot be verified because "
                                "broker execution is disabled/disconnected; "
                                "refusing a local fill. Reconnect and reconcile."
                            )
                            trade_db.save(update_fields=["error_message"])
                            logger.warning(
                                "[OrderRouter] Refusing to locally fill broker-owned "
                                "Trade #%s (%s): broker reconciliation unavailable.",
                                trade_db.id,
                                ticker,
                            )
                            continue
                        dispatch_to_broker = bool(
                            broker_executor
                            and not broker_owned
                        )
                        query_broker_status = bool(
                            broker_executor and broker_owned
                        )
                        sibling_cancel_targets = []
                        if dispatch_to_broker and trade_db.parent_trade_id:
                            for sib in Trade.objects.filter(
                                parent_trade_id=trade_db.parent_trade_id,
                                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                            ).exclude(pk=trade_db.pk):
                                broker_oid = sib.external_order_id or sib.snaptrade_order_id
                                if broker_oid and not broker_oid.startswith("ORD-"):
                                    sibling_cancel_targets.append(sib.pk)

                    if pending_sibling_cancel is not None:
                        # Broker-first: if the cancel is not confirmed the row
                        # stays open and this path retries on the next pass.
                        self.cancel_order(
                            trade.pk,
                            reason=(
                                "Cancelled by OCO bracket completion: Sibling "
                                f"Trade #{pending_sibling_cancel.id} already filled."
                            ),
                        )
                        continue

                    # ---------------------------------------------------------
                    # PHASE 2 (no DB transaction): broker HTTP calls and retries.
                    # A slow or rate-limited broker must never hold SQLite's
                    # write lock, or every other writer stalls behind it.
                    # ---------------------------------------------------------
                    broker_confirmed_fill = False
                    broker_trade = None
                    if dispatch_to_broker:
                        # If this order is part of an OCO bracket, cancel resting
                        # broker siblings first so the matching engine releases
                        # shares held at the broker.  A cancel the broker did not
                        # confirm must abort this fill: submitting anyway risks a
                        # rejection or a second live sell leg.
                        sibling_cancels_confirmed = True
                        for sib_pk in sibling_cancel_targets:
                            if not self.cancel_order(
                                sib_pk,
                                reason=(
                                    "Cancelled before bracket sibling fill "
                                    f"(Trade #{trade_db.id})."
                                ),
                            ):
                                sibling_cancels_confirmed = False
                        if not sibling_cancels_confirmed:
                            with atomic_transaction():
                                trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                                if trade_db.status in (
                                    "PENDING",
                                    "SUBMITTED",
                                    "TRIGGERED",
                                ):
                                    trade_db.error_message = (
                                        "Waiting for the broker to confirm OCO "
                                        "sibling cancellation before filling."
                                    )
                                    trade_db.save(update_fields=["error_message"])
                            continue
                        try:
                            broker_trade = broker_executor.place_advanced_order(
                                portfolio=p,
                                stock=trade.stock,
                                action=tt,
                                order_type="MARKET",
                                quantity=trade_db.quantity,
                                price=fill_price,
                                time_in_force="DAY",  # Alpaca requires DAY for market orders
                                is_short_authorized=is_short_auth,
                            )
                        except Exception as broker_err:
                            logger.error(
                                f"[OrderRouter] Broker fill routing failed for Trade #{trade_db.id} ({ticker}): {broker_err}"
                            )
                            with atomic_transaction():
                                trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                                if trade_db.status in ("PENDING", "SUBMITTED", "TRIGGERED"):
                                    trade_db.error_message = f"Broker fill routing failed: {broker_err}"
                                    trade_db.save(update_fields=["error_message"])
                            continue

                        if (
                            not broker_trade
                            or getattr(broker_trade, "status", "") == "REJECTED"
                            or not (
                                getattr(broker_trade, "external_order_id", "")
                                or getattr(broker_trade, "snaptrade_order_id", "")
                            )
                        ):
                            logger.error(
                                f"[OrderRouter] Broker fill order was rejected or returned no ID for Trade #{trade_db.id} ({ticker})"
                            )
                            with atomic_transaction():
                                trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                                if trade_db.status in ("PENDING", "SUBMITTED", "TRIGGERED"):
                                    trade_db.error_message = f"Broker fill order rejected or returned no ID: {getattr(broker_trade, 'error_message', '')}".strip()
                                    trade_db.save(update_fields=["error_message"])
                            continue

                        broker_confirmed_fill = getattr(broker_trade, "status", "") in (
                            "FILLED",
                            "PARTIALLY_FILLED",
                        )
                        broker_fill_price = getattr(broker_trade, "filled_price", None)
                        if broker_fill_price and broker_fill_price > Decimal("0"):
                            fill_price = broker_fill_price

                    elif query_broker_status:
                        # Resting broker order: the broker matching engine is the
                        # sole source of fill truth.  Use the executor already
                        # selected for this portfolio (Alpaca direct or SnapTrade).
                        try:
                            broker_executor.update_trade_status(trade_db)
                            trade_db.refresh_from_db()
                            # A timeout/ambiguous submission stores the client
                            # id, which the broker's get-order endpoint does not
                            # accept.  Poll by client id before giving up so the
                            # row is not stuck until GTC/DAY expiry.
                            if (
                                trade_db.status in ("PENDING", "SUBMITTED")
                                and (trade_db.external_order_id or "").startswith("sor_")
                                and hasattr(
                                    broker_executor,
                                    "get_order_by_client_order_id",
                                )
                            ):
                                found = None
                                lookup_ok = True
                                try:
                                    found = broker_executor.get_order_by_client_order_id(
                                        trade_db.external_order_id
                                    )
                                except Exception:
                                    # A transport outage is NOT proof the broker
                                    # never saw the order; never expire it on a
                                    # failed lookup.
                                    lookup_ok = False
                                if isinstance(found, dict):
                                    st = str(found.get("status") or "").upper()
                                    status_map = {
                                        "FILLED": "FILLED",
                                        "EXECUTED": "FILLED",
                                        "CANCELED": "CANCELLED",
                                        "CANCELLED": "CANCELLED",
                                        "EXPIRED": "EXPIRED",
                                        "REJECTED": "REJECTED",
                                        "FAILED": "REJECTED",
                                    }
                                    mapped = status_map.get(st)
                                    if mapped:
                                        trade_db.status = mapped
                                        updates = ["status"]
                                        fq = found.get("filled_qty") or found.get(
                                            "filled_quantity"
                                        )
                                        if fq is not None:
                                            trade_db.filled_quantity = Decimal(
                                                str(fq)
                                            ).quantize(Decimal("0.000001"))
                                            updates.append("filled_quantity")
                                        fp = found.get("filled_avg_price") or found.get(
                                            "filled_price"
                                        )
                                        if fp is not None:
                                            trade_db.filled_price = Decimal(str(fp))
                                            updates.append("filled_price")
                                        trade_db.save(update_fields=updates)
                                elif (
                                    found is None
                                    and lookup_ok
                                    and trade_db.created_at
                                    < timezone.now() - timedelta(minutes=5)
                                ):
                                    # The broker never saw the submission and the
                                    # reconciliation window expired: release the
                                    # ticker instead of locking it forever.
                                    trade_db.status = "EXPIRED"
                                    trade_db.error_message = (
                                        "Broker never confirmed the ambiguous "
                                        "submission; expired after reconciliation "
                                        "timeout."
                                    )
                                    trade_db.save(
                                        update_fields=["status", "error_message"]
                                    )
                            if trade_db.status in (
                                "CANCELLED",
                                "EXPIRED",
                                "REJECTED",
                            ):
                                # The order died after a partial fill: apply the
                                # shares that actually traded, then release the
                                # ticker without waiting for a full fill.
                                if (
                                    trade_db.filled_quantity
                                    and trade_db.filled_quantity > 0
                                    and not trade_db.is_settled
                                ):
                                    trade_db.update_position()
                                continue
                            if trade_db.status != "FILLED":
                                # PARTIALLY_FILLED stays working and is polled on
                                # the next pass; never ghost-fill it.
                                continue
                            broker_confirmed_fill = True
                            fill_price = trade_db.filled_price or fill_price
                        except Exception as broker_sync_err:
                            logger.error(
                                f"[OrderRouter] Broker status check failed for Trade #{trade_db.id} ({ticker}): {broker_sync_err}"
                            )
                            continue

                    # ---------------------------------------------------------
                    # PHASE 3 (short write transaction): apply the local fill and
                    # cancel OCO siblings in the book.  No network here.
                    # ---------------------------------------------------------
                    sibling_fill_cancels = []
                    with atomic_transaction():
                        trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                        if trade_db.status in ("CANCELLED", "REJECTED"):
                            continue
                        if trade_db.status == "FILLED" and not broker_confirmed_fill:
                            continue
                        if trade_db.is_settled and not broker_confirmed_fill:
                            continue

                        enforce_local_cash = (
                            not dispatch_to_broker and not query_broker_status
                        )
                        # #276: the paper cash guard must run BEFORE the row is
                        # written as FILLED.  Saving first fired ORDER_FILLED,
                        # then the locked check rejected the fill and left a
                        # phantom fill in the append-only audit trail.  Check
                        # the same portfolio row the fill will lock, so a
                        # passing check cannot then fail in update_position.
                        if (
                            enforce_local_cash
                            and str(trade_db.trade_type or "").upper() == "BUY"
                            and not getattr(trade_db, "is_short_authorized", False)
                        ):
                            locked_portfolio = (
                                Portfolio.objects.select_for_update().get(
                                    pk=trade_db.portfolio_id
                                )
                            )
                            required_cash = (
                                Decimal(str(trade_db.quantity or 0))
                                * Decimal(str(fill_price))
                                + Decimal(str(trade_db.commission or "0"))
                            )
                            if locked_portfolio.current_cash < required_cash:
                                cash_err = (
                                    "Insufficient settled cash for this paper "
                                    f"fill: need {required_cash}, available "
                                    f"{locked_portfolio.current_cash}."
                                )
                                trade_db.status = "REJECTED"
                                trade_db.filled_quantity = 0
                                trade_db.filled_price = None
                                trade_db.filled_at = None
                                trade_db.error_message = cash_err
                                trade_db.save(
                                    update_fields=[
                                        "status",
                                        "filled_quantity",
                                        "filled_price",
                                        "filled_at",
                                        "error_message",
                                    ]
                                )
                                logger.warning(
                                    "[OrderRouter] Rejected paper pending BUY "
                                    "Trade #%s (%s): %s",
                                    trade_db.id,
                                    ticker,
                                    cash_err,
                                )
                                continue

                        trade_db.status = "FILLED"
                        trade_db.filled_at = timezone.now()
                        if not broker_confirmed_fill or not trade_db.filled_quantity:
                            trade_db.filled_quantity = trade_db.quantity
                        trade_db.filled_price = fill_price
                        trade_db.order_value = Decimal(str(trade_db.quantity)) * Decimal(str(fill_price))
                        if dispatch_to_broker:
                            trade_db.external_order_id = (
                                getattr(broker_trade, "external_order_id", "")
                                or trade_db.external_order_id
                            )
                            trade_db.snaptrade_order_id = (
                                getattr(broker_trade, "snaptrade_order_id", "")
                                or trade_db.snaptrade_order_id
                            )
                        trade_db.save(update_fields=["status", "filled_at", "filled_quantity", "filled_price", "order_value", "external_order_id", "snaptrade_order_id"])

                        if not trade_db.is_settled:
                            try:
                                trade_db.update_position(
                                    # Only a purely local paper fill may
                                    # refuse on local cash.  Broker-owned rows
                                    # are settled from the broker's confirmed
                                    # state even when local cash is stale.
                                    enforce_cash=enforce_local_cash
                                )
                            except ValueError as cash_err:
                                # A resting BUY may trigger after another fill
                                # drained the account.  Book a rejection, never
                                # a fill that would create a margin debit.
                                trade_db.status = "REJECTED"
                                trade_db.filled_quantity = 0
                                trade_db.filled_price = None
                                trade_db.filled_at = None
                                trade_db.error_message = str(cash_err)
                                trade_db.save(
                                    update_fields=[
                                        "status",
                                        "filled_quantity",
                                        "filled_price",
                                        "filled_at",
                                        "error_message",
                                    ]
                                )
                                logger.warning(
                                    "[OrderRouter] Rejected paper pending BUY "
                                    "Trade #%s (%s): %s",
                                    trade_db.id,
                                    ticker,
                                    cash_err,
                                )
                                continue
                        filled_trades.append(trade_db)

                        # Handle OCO (One-Cancels-the-Other) Bracket Cancellation:
                        # If this trade has sibling child trades under the same parent
                        # trade, request cancellation of the opposite sibling.  The
                        # rows stay open until the broker confirms; flipping them to
                        # CANCELLED first would leave a live bracket leg untracked.
                        if trade_db.parent_trade_id:
                            sibling_orders = Trade.objects.filter(
                                parent_trade_id=trade_db.parent_trade_id,
                                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                            ).exclude(pk=trade_db.pk)
                            for sib in sibling_orders:
                                sib.error_message = (
                                    f"OCO bracket completion: Trade #{trade_db.id} "
                                    "filled; awaiting broker cancellation confirmation."
                                )
                                sib.save(update_fields=["error_message"])
                                sibling_fill_cancels.append(sib.pk)
                                logger.info(
                                    f"[OrderRouter] OCO bracket completion for Trade "
                                    f"#{trade_db.id}; requesting cancellation of "
                                    f"sibling Trade #{sib.id}."
                                )

                    # ---------------------------------------------------------
                    # PHASE 4 (no DB transaction): broker cancellation of OCO
                    # siblings, bracket attachment, notification and audit log.
                    # ---------------------------------------------------------
                    for sib_pk in sibling_fill_cancels:
                        # Broker-first: a failed/unconfirmed cancel leaves the
                        # sibling open so the next evaluation pass retries it.
                        self.cancel_order(
                            sib_pk,
                            reason=(
                                "Cancelled by OCO bracket completion: "
                                f"Trade #{trade_db.id} filled."
                            ),
                        )

                    # Handle attached bracket orders for pending entries that just filled
                    if trade_db.error_message and "[ATTACH_BRACKET:" in trade_db.error_message:
                        try:
                            bracket_str = trade_db.error_message.split("[ATTACH_BRACKET:")[1].split("]")[0]
                            parts = dict(kv.split("=") for kv in bracket_str.split(";") if "=" in kv)
                            b_tp = Decimal(parts["tp"]) if parts.get("tp") else None
                            b_sl = Decimal(parts["sl"]) if parts.get("sl") else None
                            b_ts = Decimal(parts["ts"]) if parts.get("ts") else None

                            opp_action = "BUY" if is_short_auth else "SELL"
                            if b_tp and b_tp > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="LIMIT",
                                    quantity=trade_db.quantity,
                                    price=b_tp,
                                    limit_price=b_tp,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                            if b_ts and b_ts > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="TRAILING_STOP",
                                    quantity=trade_db.quantity,
                                    trail_percent=b_ts,
                                    price=fill_price,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                            elif b_sl and b_sl > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="STOP",
                                    quantity=trade_db.quantity,
                                    stop_price=b_sl,
                                    price=fill_price,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                        except Exception as b_err:
                            logger.error(f"[OrderRouter] Error attaching child bracket orders: {b_err}")

                    # Broadcast trade execution
                    try:
                        from trading.services.notification_queue import broadcast_trade
                        broadcast_trade(trade_db)
                    except Exception as be:
                        logger.debug(f"[OrderRouter] Broadcast note: {be}")

                    # Log to AutomationLog
                    action_tag = "ORDER_EXEC"
                    if ot in ("STOP", "TRAILING_STOP"):
                        action_tag = "STOP_LOSS"
                    elif ot == "LIMIT" and tt == "SELL":
                        action_tag = "TAKE_PROFIT"

                    AutomationLog.objects.create(
                        action=action_tag,
                        status="SUCCESS",
                        details=(
                            f"[ORDER ROUTER] Filled {ot} {tt} {trade_db.quantity} shs {ticker} @ ${fill_price:.2f}. "
                            f"Total Value: ${trade_db.order_value:,.2f}."
                        ),
                        signals_count=1,
                        trades_count=1,
                        total_value=trade_db.order_value,
                    )

        return filled_trades

    def _record_unconfirmed_cancel(
        self, trade: Trade, broker_order_id: str, error: object
    ) -> None:
        """Count and audit a cancellation the broker did not confirm.

        The local row must stay open in this case: marking it CANCELLED would
        release the symbol while a live leg still works at the broker.
        """

        from trading.services.cancel_status import record_unconfirmed

        record_unconfirmed(broker_order_id)
        try:
            from trading.services.audit_logger import log_trade_event

            log_trade_event(
                "ORDER_CANCEL_UNCONFIRMED",
                trade=trade,
                data={
                    "broker_order_id": str(broker_order_id),
                    "reason": (
                        "Broker did not confirm cancellation; the order may "
                        "still be working and the local row stays open."
                    ),
                    "error": str(error)[:500],
                },
            )
        except Exception as audit_err:
            logger.error(
                "[OrderRouter] Could not audit unconfirmed cancellation for "
                "Trade #%s: %s",
                trade.id,
                audit_err,
            )

    def cancel_order(self, trade_id: int, reason: str = "") -> bool:
        """Cancels an active pending or submitted order locally and at broker."""
        trade = Trade.objects.filter(pk=trade_id).first()
        if not trade:
            return False

        if trade.status in ("FILLED", "CANCELLED", "REJECTED"):
            return False

        # Cancel on the broker first when the order is resting there.  A local
        # CANCELLED while the broker still works the order unlocks the symbol
        # and lets a duplicate/opposite order through; only a confirmed broker
        # cancel may release it.
        broker_order_id = trade.external_order_id or trade.snaptrade_order_id
        if broker_order_id and not broker_order_id.startswith("ORD-"):
            try:
                executor = _get_broker_executor(trade.portfolio)
                if not hasattr(executor, "cancel_order"):
                    logger.error(
                        "[OrderRouter] Cannot confirm broker cancel for Trade #%s (%s): "
                        "executor has no cancel_order; leaving the order open.",
                        trade.id,
                        trade.stock.ticker,
                    )
                    self._record_unconfirmed_cancel(
                        trade,
                        broker_order_id,
                        "executor has no cancel_order",
                    )
                    return False
                broker_cancelled = executor.cancel_order(
                    broker_order_id, portfolio=trade.portfolio
                )
            except Exception as b_cx_err:
                logger.warning(
                    "[OrderRouter] Broker cancellation failed for Trade #%s (%s): %s. "
                    "Leaving the order open until the broker confirms.",
                    trade.id,
                    trade.stock.ticker,
                    b_cx_err,
                )
                self._record_unconfirmed_cancel(
                    trade, broker_order_id, b_cx_err
                )
                return False
            if broker_cancelled is False:
                logger.warning(
                    "[OrderRouter] Broker did not confirm cancellation of Trade #%s (%s); "
                    "leaving the order open.",
                    trade.id,
                    trade.stock.ticker,
                )
                self._record_unconfirmed_cancel(
                    trade,
                    broker_order_id,
                    "broker returned false",
                )
                return False
            from trading.services.cancel_status import record_confirmed

            record_confirmed()

        trade.status = "CANCELLED"
        trade.error_message = reason or "Cancelled by user or strategy supervisor."
        trade.save(update_fields=["status", "error_message"])
        logger.info(f"[OrderRouter] Cancelled Trade #{trade.id} for {trade.stock.ticker}. Reason: {reason}")
        return True

    def get_open_orders(self, portfolio: Optional[Portfolio] = None):
        """Returns all open orders for a portfolio."""
        p = portfolio or self.portfolio
        if not p:
            return Trade.objects.none()
        return Trade.objects.filter(
            portfolio=p,
            status__in=OPEN_ORDER_STATUSES,
            is_settled=False,
        ).order_by("-created_at")

    def panic_liquidate(
        self,
        stock: Stock,
        portfolio: Optional[Portfolio] = None,
        reason: str = "Panic liquidation",
    ) -> Optional[Trade]:
        """
        Executes an immediate market order liquidation for 100% of held shares of a stock.
        Handles both long positions (sells) and short positions (covers).
        """
        p = portfolio or self.portfolio
        if not p:
            return None

        pos = p.positions.filter(stock=stock).first()

        # Cancel resting orders for this symbol even when the position is
        # already flat.  An orphan SELL/stop on a zero-quantity ticker must not
        # keep working after the book is flattened.
        open_orders = Trade.objects.filter(
            portfolio=p,
            stock=stock,
            status__in=OPEN_ORDER_STATUSES
        )
        for oo in open_orders:
            try:
                self.cancel_order(oo.id, reason=f"Cancelled by panic liquidation: {reason}")
            except Exception as e:
                logger.warning(f"[OrderRouter] Could not cancel open order #{oo.id} for {stock.ticker}: {e}")

        if not pos or pos.quantity == 0:
            return None

        action = "SELL" if pos.quantity > 0 else "BUY"
        qty = abs(pos.quantity)
        cur_p = pos.current_price or stock.latest_close_price
        if not cur_p or cur_p <= Decimal("0"):
            logger.warning(
                "[OrderRouter] Panic liquidation blocked for %s: no usable market price.",
                stock.ticker,
            )
            return None

        logger.warning(f"[OrderRouter] Panic liquidation dispatched for {stock.ticker} ({qty} shares): {reason}")
        return self.route_order(
            portfolio=p,
            stock=stock,
            action=action,
            order_type="MARKET",
            quantity=qty,
            price=cur_p,
            time_in_force="DAY",
            is_short_authorized=(action == "BUY"),
            is_liquidation=True,
        )

    def panic_liquidate_all(
        self,
        portfolio: Optional[Portfolio] = None,
        reason: str = "Emergency panic liquidation",
        already_locked: bool = False,
    ) -> List[Trade]:
        """Liquidate the whole book and return the liquidation trades.

        Kept as a list for existing callers; use
        :meth:`panic_liquidate_all_report` when cancellation failures or
        still-working orders must be surfaced.
        """
        return self.panic_liquidate_all_report(
            portfolio=portfolio,
            reason=reason,
            already_locked=already_locked,
        ).trades

    def panic_liquidate_all_report(
        self,
        portfolio: Optional[Portfolio] = None,
        reason: str = "Emergency panic liquidation",
        already_locked: bool = False,
    ) -> LiquidationReport:
        """Liquidate the whole book under the per-portfolio lock.

        The web endpoint already holds the lock and passes ``already_locked``;
        the automated kill-switch path does not, so it must acquire it here to
        avoid tearing a concurrent rebalance.
        """
        p = portfolio or self.portfolio
        if not p:
            return LiquidationReport(skipped=True)

        if already_locked:
            return self._panic_liquidate_all_unlocked(p, reason)

        from trading.services.process_lock import (
            InterProcessLock,
            portfolio_rebalance_lock_name,
        )

        lock = InterProcessLock(portfolio_rebalance_lock_name(p))
        if not lock.acquire():
            logger.warning(
                "[OrderRouter] Panic liquidation skipped: portfolio %s is "
                "already in a rebalance/order cycle.",
                p.pk,
            )
            return LiquidationReport(skipped=True)
        try:
            return self._panic_liquidate_all_unlocked(p, reason)
        finally:
            lock.release()

    def _panic_liquidate_all_unlocked(
        self,
        p: Portfolio,
        reason: str,
    ) -> LiquidationReport:
        """Body of :meth:`panic_liquidate_all`; caller holds the portfolio lock."""
        if not p:
            return LiquidationReport(skipped=True)

        # 1. Cancel every in-flight order, BUY and SELL alike.  A resting SELL
        # or stop on a flat ticker is still an order that can fire after the
        # emergency flat; cancelling only BUYs leaves it working.  This must
        # reach the broker too: flipping only the local row would leave a live
        # order working while the book is being liquidated.
        open_orders = list(
            Trade.objects.filter(
                portfolio=p, status__in=OPEN_ORDER_STATUSES
            )
        )
        cancel_failures: List[int] = []
        for oo in open_orders:
            try:
                cancelled = self.cancel_order(
                    oo.id,
                    reason=f"Cancelled by panic liquidation: {reason}",
                )
            except Exception as cancel_err:
                logger.warning(
                    "[OrderRouter] Panic cancel failed for Trade #%s: %s",
                    oo.id,
                    cancel_err,
                )
                cancelled = False
            if not cancelled:
                cancel_failures.append(oo.id)

        # 2. Liquidate all active positions
        positions = list(p.positions.exclude(quantity=0).select_related("stock"))
        liquidated_trades = []
        for pos in positions:
            trade = self.panic_liquidate(stock=pos.stock, portfolio=p, reason=reason)
            if trade:
                liquidated_trades.append(trade)

        # 3. Report anything the broker did not confirm as cancelled or that
        # is still working after the flat; never claim a clean success.
        remaining_open_orders = list(
            Trade.objects.filter(
                portfolio=p, status__in=OPEN_ORDER_STATUSES
            ).values_list("id", flat=True)
        )
        report = LiquidationReport(
            trades=liquidated_trades,
            cancel_failures=cancel_failures,
            remaining_open_orders=remaining_open_orders,
        )
        details = (
            f"[PANIC LIQUIDATION] Closed {len(liquidated_trades)} positions and "
            f"cancelled {len(open_orders) - len(cancel_failures)} orders. "
            f"Reason: {reason}"
        )
        if cancel_failures:
            details += f" Cancel failures: {cancel_failures}."
        if remaining_open_orders:
            details += f" Orders still working: {remaining_open_orders}."
        AutomationLog.objects.create(
            action="ORDER_EXEC",
            status="ERROR" if not report.complete else "WARNING",
            details=details,
            trades_count=len(liquidated_trades),
            total_value=sum((t.order_value or Decimal("0.00")) for t in liquidated_trades),
        )
        if remaining_open_orders:
            logger.error(
                "[OrderRouter] Panic liquidation left orders working for "
                "portfolio %s: %s (cancel failures: %s).",
                p.pk,
                remaining_open_orders,
                cancel_failures,
            )
        return report

    def rebalance(
        self,
        target_allocations: Dict[Stock, int],
        portfolio: Optional[Portfolio] = None,
        strategy_context: Optional[str] = None,
        decision_references: Optional[Dict[str, Decimal]] = None,
    ) -> Dict[str, List[Trade]]:
        """
        Executes portfolio rebalancing by calculating difference between target share counts
        and current holdings. Sells are executed first to release capital before buys.

        ``decision_references`` optionally carries the verified RTH close the
        signal used, keyed by ticker.  When omitted, the router records the
        canonical close it already prices the order from (``latest_close_price``)
        so the fill can still be measured; a genuinely missing close stays
        unknown rather than being invented.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"sells": [], "buys": []}

        current_by_ticker: Dict[str, int] = {}
        canonical_stock: Dict[str, Stock] = {}
        for pos in p.positions.all().select_related("stock"):
            key = pos.stock.ticker.upper()
            current_by_ticker[key] = current_by_ticker.get(key, 0) + pos.quantity
            canonical_stock.setdefault(key, pos.stock)

        # Collapse duplicate Stock rows onto one ticker target so the same
        # symbol can never receive both a BUY and a SELL in one cycle.
        targets_by_ticker: Dict[str, Tuple[Stock, int]] = {}
        for stock, target_qty in target_allocations.items():
            key = stock.ticker.upper()
            previous = targets_by_ticker.get(key)
            if previous is None or target_qty > previous[1]:
                targets_by_ticker[key] = (stock, target_qty)

        # An unsettled order holds shares/cash at the broker.  Age is not a
        # reason to ignore it: sending a second order for the same symbol is a
        # double-order, not a recovery.  Stale rows are surfaced for the
        # operator/reconciler, and the symbol stays locked until they settle or
        # are explicitly cancelled.
        stale_cutoff = timezone.now() - timedelta(minutes=30)
        stale_orders = Trade.objects.filter(
            portfolio=p,
            status__in=OPEN_ORDER_STATUSES,
            is_settled=False,
            created_at__lt=stale_cutoff,
        )
        for stale in stale_orders[:10]:
            logger.warning(
                "[OrderRouter] Stale %s order #%s for %s is still open in rebalance; "
                "reconcile it and keeping the symbol locked.",
                stale.status,
                stale.id,
                stale.stock.ticker,
            )

        open_tickers = {
            ticker.upper()
            for ticker in Trade.objects.filter(
                portfolio=p,
                status__in=OPEN_ORDER_STATUSES,
                is_settled=False,
            ).values_list("stock__ticker", flat=True)
        }

        pending_deltas: List[Tuple[str, Stock, int]] = []
        for ticker, (target_stock, target_qty) in targets_by_ticker.items():
            current_qty = current_by_ticker.get(ticker, 0)
            delta = target_qty - current_qty
            if delta == 0:
                continue
            if ticker in open_tickers:
                logger.info(
                    "[OrderRouter] Skipping %s rebalance: an open order is already pending.",
                    ticker,
                )
                continue
            if abs(delta) < MIN_REBALANCE_SHARES:
                logger.info(
                    "[OrderRouter] Skipping %s rebalance: delta %s is below the %s-share minimum.",
                    ticker,
                    delta,
                    MIN_REBALANCE_SHARES,
                )
                continue
            stock = canonical_stock.get(ticker) or target_stock
            pending_deltas.append((ticker, stock, delta))

        sell_trades = []
        buy_trades = []

        from trading.services.engine_v10 import ASSET_TICKERS as _V10_ASSETS

        # 1. Execute required Sells first (one net order per ticker)
        for ticker, stock, delta in pending_deltas:
            if delta >= 0:
                continue
            # Price at the verified close the engine sized against, never at a
            # newer night/partial print sitting in Stock.latest_close_price.
            reference = (decision_references or {}).get(ticker)
            cur_p = reference or _latest_verified_close(stock)
            if not cur_p or cur_p <= Decimal("0"):
                cur_p = stock.latest_close_price
            if not cur_p or cur_p <= Decimal("0"):
                held = p.positions.filter(stock=stock).first()
                cur_p = getattr(held, "current_price", None)
            if not cur_p or cur_p <= Decimal("0"):
                if ticker not in _V10_ASSETS:
                    # A stray broker holding without local history must not
                    # abort the V10 rotation; leave it for the operator/broker.
                    logger.warning(
                        "[OrderRouter] Skipping non-V10 holding %s: no price "
                        "history; rotation continues.",
                        ticker,
                    )
                    continue
            reference = reference or cur_p
            trade = self.route_order(
                portfolio=p,
                stock=stock,
                action="SELL",
                order_type="MARKET",
                quantity=-delta,
                price=cur_p,
                strategy_context=strategy_context,
                decision_reference_price=reference,
            )
            if trade:
                sell_trades.append(trade)

        # 2. Execute required Buys second, using the precomputed net deltas
        if sell_trades:
            p.refresh_from_db()
        for ticker, stock, delta in pending_deltas:
            if delta <= 0:
                continue
            reference = (decision_references or {}).get(ticker)
            cur_p = reference or _latest_verified_close(stock)
            if not cur_p or cur_p <= Decimal("0"):
                cur_p = stock.latest_close_price
            if not cur_p or cur_p <= Decimal("0"):
                held = p.positions.filter(stock=stock).first()
                cur_p = getattr(held, "current_price", None)
            if not cur_p or cur_p <= Decimal("0"):
                if ticker not in _V10_ASSETS:
                    logger.warning(
                        "[OrderRouter] Skipping non-V10 cover %s: no price "
                        "history; rotation continues.",
                        ticker,
                    )
                    continue
            reference = reference or cur_p
            trade = self.route_order(
                portfolio=p,
                stock=stock,
                action="BUY",
                order_type="MARKET",
                quantity=delta,
                price=cur_p,
                allow_duplicate=True,
                strategy_context=strategy_context,
                decision_reference_price=reference,
            )
            if trade:
                buy_trades.append(trade)

        return {"sells": sell_trades, "buys": buy_trades}

    def submit_v5_oto_entry(
        self,
        stock: Stock,
        campaign_id: str,
        quantity: int,
        sl_price: Decimal,
        portfolio: Optional[Portfolio] = None,
        executor: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Convenience method on OrderRouterService for submitting advanced OTO bracket entries."""
        p = portfolio or self.portfolio
        if not p:
            raise ValueError("No active portfolio provided for OTO entry.")
        if executor is None:
            from trading.services.snaptrade_client import get_trading_executor
            executor = get_trading_executor()
        return submit_v5_oto_entry(
            executor=executor,
            portfolio=p,
            stock=stock,
            campaign_id=campaign_id,
            quantity=quantity,
            sl_price=sl_price,
        )


def get_order_router(portfolio: Optional[Portfolio] = None) -> OrderRouterService:
    return OrderRouterService(portfolio=portfolio)


def is_deterministic_rejection(error: Exception) -> bool:
    """
    Checks if an error represents a deterministic broker rejection (400, 403, 422, insufficient funds, etc.).
    Transient network errors, gateway 5xx timeouts, and connection drops return False.
    """
    if error is None:
        return False

    # Check status code on exception attributes
    status_code = getattr(error, "status_code", None)
    if status_code is None and hasattr(error, "response"):
        resp = getattr(error, "response", None)
        status_code = getattr(resp, "status_code", None)
    if status_code is None and hasattr(error, "code"):
        code_val = getattr(error, "code", None)
        if isinstance(code_val, int):
            status_code = code_val

    if status_code in (400, 403, 422):
        return True
    if status_code in (500, 502, 503, 504):
        return False

    err_str = str(error).lower()

    # Transient / 5xx / connection error keywords (definitely not deterministic)
    transient_keywords = [
        "500", "502", "503", "504", "gateway", "timeout", "timed out",
        "connection reset", "connection refused", "econnreset", "retry"
    ]
    if any(tk in err_str for tk in transient_keywords) and not any(f"{c}" in err_str for c in [400, 403, 422]):
        return False

    deterministic_keywords = [
        "400", "403", "422", "bad request", "forbidden", "unprocessable",
        "insufficient", "held shares", "not enough", "insufficient qty",
        "invalid", "rejected", "disallowed", "unauthorized",
        "buying power", "position closed", "closed position", "order not found"
    ]
    return any(k in err_str for k in deterministic_keywords)


def submit_v5_oto_entry(
    executor,
    portfolio: Portfolio,
    stock: Stock,
    campaign_id: str,
    quantity: int,
    sl_price: Decimal,
) -> Dict[str, Any]:
    """
    Submits an idempotent OTO entry with an explicit GTC hardware stop-loss leg,
    extracts the child stop order ID, and stores it in cache, on the position, and in the trade record.
    """
    client_order_id = f"v5_p{portfolio.id}_c{campaign_id}_{stock.ticker}_entry"
    oto_params = {
        "order_class": "oto",
        "time_in_force": "gtc",  # CRITICAL: Prevents stop-loss leg from expiring at 4:00 PM Day 1
        "stop_loss": {
            "stop_price": str(sl_price),
            "time_in_force": "gtc",
        },
    }
    try:
        broker_order = executor.place_advanced_order(
            portfolio=portfolio,
            stock=stock,
            action="BUY",
            order_type="MARKET",
            quantity=quantity,
            time_in_force="gtc",  # CRITICAL: Explicitly set GTC on entry order
            client_order_id=client_order_id,
            extra_params=oto_params,
        )

        # Extract child stop order ID from OTO legs (preferring STOP-type leg over LIMIT)
        child_stop_id = None
        legs = getattr(broker_order, "legs", None) or (broker_order.get("legs") if isinstance(broker_order, dict) else None)
        if legs:
            for leg in legs:
                leg_type = str(getattr(leg, "order_type", None) or (leg.get("order_type") if isinstance(leg, dict) else getattr(leg, "type", ""))).upper()
                leg_stop = getattr(leg, "stop_price", None) or (leg.get("stop_price") if isinstance(leg, dict) else None)
                if "STOP" in leg_type or leg_stop is not None:
                    child_stop_id = getattr(leg, "id", None) or (leg.get("id") if isinstance(leg, dict) else None)
                    break
            if not child_stop_id:
                first_leg = legs[0]
                child_stop_id = getattr(first_leg, "id", None) or (first_leg.get("id") if isinstance(first_leg, dict) else None)
        elif hasattr(broker_order, "child_stop_id") and broker_order.child_stop_id:
            child_stop_id = broker_order.child_stop_id
        elif isinstance(broker_order, dict) and broker_order.get("child_stop_id"):
            child_stop_id = broker_order["child_stop_id"]

        # Store child stop order ID and metadata
        if child_stop_id:
            child_stop_str = str(child_stop_id)
            cache.set(f"v5_active_stop_{portfolio.id}_{stock.ticker}", child_stop_str, timeout=86400 * 30)
            cache.set(f"v5_stop_price_{portfolio.id}_{stock.ticker}", str(sl_price), timeout=86400 * 30)
            cache.set(f"v5_campaign_{portfolio.id}_{stock.ticker}", campaign_id, timeout=86400 * 30)

            # Store on position if exists
            try:
                pos = Position.objects.filter(portfolio=portfolio, stock=stock).first()
                if pos:
                    pos.active_stop_order_id = child_stop_str
                    pos.current_stop_price = sl_price
                    pos.campaign_id = campaign_id
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            except Exception as pos_err:
                logger.debug(f"[OrderRouter] Could not link stop to position: {pos_err}")

        # If broker_order is a Trade instance, store metadata and child trade if in paper ledger
        if isinstance(broker_order, Trade):
            setattr(broker_order, "child_stop_id", child_stop_id)
            if not child_stop_id:
                child_trade = Trade.create_pending_order(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="SELL",
                    order_type="STOP",
                    quantity=quantity,
                    stop_price=sl_price,
                    time_in_force="GTC",
                    parent_trade=broker_order,
                )
                child_stop_id = str(child_trade.id)
                cache.set(f"v5_active_stop_{portfolio.id}_{stock.ticker}", str(child_stop_id), timeout=86400 * 30)

            broker_order.error_message = f"{broker_order.error_message} [CHILD_STOP:{child_stop_id}]".strip()
            broker_order.save(update_fields=["error_message"])

        return {"status": "SUBMITTED", "order": broker_order, "child_stop_id": child_stop_id}
    except Exception as e:
        logger.error(f"[OrderRouter] submit_v5_oto_entry error for {stock.ticker}: {e}")
        if is_deterministic_rejection(e):
            return {"status": "REJECTED", "error": str(e), "child_stop_id": None}
        return {"status": "PENDING_RECONCILIATION", "client_order_id": client_order_id, "error": str(e), "child_stop_id": None}


def execute_tranche_scale_out(
    executor,
    portfolio: Portfolio,
    pos: Any,
    tranche_shares: int,
    tranche_label: str,  # "t1" or "t2"
    new_ratchet_stop: Decimal,
    current_bid: Decimal,
) -> bool:
    """
    Executes a 2-step atomic tranche exit with small-lot (< 3 shares) ratchet support
    and idempotent fill verification before executing an emergency stop rollback.
    """
    original_qty = pos.quantity
    old_stop_id = getattr(pos, "active_stop_order_id", None)
    if not old_stop_id:
        old_stop_id = cache.get(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}")
    if not old_stop_id:
        stop_trade = Trade.objects.filter(
            portfolio=portfolio,
            stock=pos.stock,
            status__in=["PENDING", "SUBMITTED"],
            order_type="STOP",
        ).order_by("-created_at").first()
        if stop_trade and stop_trade.external_order_id:
            old_stop_id = stop_trade.external_order_id

    safe_stop_price = getattr(pos, "current_stop_price", Decimal("0.00")) or Decimal("0.00")
    if current_bid > (new_ratchet_stop * Decimal("1.0015")):
        safe_stop_price = max(safe_stop_price, new_ratchet_stop)

    # Small-Lot Path (< 3 shares where q1 == 0 or q2 == 0): Only ratchet the stop price, do NOT sell 0 shares!
    if tranche_shares <= 0:
        if safe_stop_price > (getattr(pos, "current_stop_price", Decimal("0.00")) or Decimal("0.00")):
            if hasattr(executor, "replace_broker_order") and old_stop_id:
                patch_resp = executor.replace_broker_order(
                    order_id=old_stop_id,
                    new_quantity=original_qty,
                    new_stop_price=safe_stop_price,
                )
                rep_id = getattr(patch_resp, "id", None) or (patch_resp.get("id") if isinstance(patch_resp, dict) else None)
                if patch_resp and rep_id:
                    pos.active_stop_order_id = str(rep_id)
                    pos.current_stop_price = safe_stop_price
                    cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(rep_id), timeout=86400 * 30)
                    cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            else:
                pos.current_stop_price = safe_stop_price
                cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)
                if hasattr(pos, "save"):
                    try:
                        pos.save(update_fields=["current_stop_price"])
                    except Exception:
                        try:
                            pos.save()
                        except Exception:
                            pass
        return True

    tranche_shares = min(tranche_shares, original_qty)
    remaining_shares = max(0, original_qty - tranche_shares)

    # Step 1: PATCH resting stop order quantity (and price if safe)
    # Prevents held-shares race conditions by shrinking resting stop BEFORE dispatching market sell
    new_stop_id = old_stop_id
    if hasattr(executor, "replace_broker_order") and old_stop_id:
        if remaining_shares > 0:
            patch_resp = executor.replace_broker_order(
                order_id=old_stop_id,
                new_quantity=remaining_shares,
                new_stop_price=safe_stop_price,
            )
            rep_id = getattr(patch_resp, "id", None) or (patch_resp.get("id") if isinstance(patch_resp, dict) else None)
            if not patch_resp or not rep_id:
                logger.error(f"[OMS] Stop PATCH failed for {old_stop_id}. Aborting {tranche_label} scale-out to prevent held-shares rejection.")
                return False

            new_stop_id = str(rep_id)
            pos.active_stop_order_id = new_stop_id
            pos.current_stop_price = safe_stop_price
            cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(new_stop_id), timeout=86400 * 30)
            cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)

            # Update Trade record with replacement order ID if mutated
            Trade.objects.filter(portfolio=portfolio, external_order_id=old_stop_id).update(external_order_id=new_stop_id)

            if hasattr(pos, "save"):
                try:
                    pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                except Exception:
                    try:
                        pos.save()
                    except Exception:
                        pass

            # Step 1B: Poll until matching engine transitions replacement stop to active state
            is_replacement_active = False
            for _ in range(20):
                order_state = executor.get_order_by_id(new_stop_id) if hasattr(executor, "get_order_by_id") else None
                if not order_state:
                    is_replacement_active = True
                    break
                status_val = (getattr(order_state, "status", None) or (order_state.get("status") if isinstance(order_state, dict) else "")).upper().strip()
                if status_val in ["NEW", "REPLACED", "ACCEPTED", "OPEN", "HELD"]:
                    is_replacement_active = True
                    break
                elif status_val in ["REJECTED", "CANCELED", "EXPIRED"]:
                    logger.error(f"[OMS] Replacement stop {new_stop_id} was {status_val}! Aborting {tranche_label} scale-out.")
                    return False
                time.sleep(0.05)

            # If replacement stop is still pending replace/new, abort market sell to avoid 422 held shares rejection
            if hasattr(executor, "get_order_by_id") and not is_replacement_active and order_state:
                status_val = (getattr(order_state, "status", None) or (order_state.get("status") if isinstance(order_state, dict) else "")).upper().strip()
                if "PENDING" in status_val:
                    logger.error(
                        f"[OMS] Replacement stop {new_stop_id} still {status_val} after polling deadline. "
                        f"Aborting {tranche_label} market sell to prevent 422 'held shares' rejection."
                    )
                    return False
        else:
            # 100% scale-out: cancel resting stop order completely
            if hasattr(executor, "cancel_order"):
                try:
                    executor.cancel_order(old_stop_id)
                except Exception as cx_err:
                    logger.warning(f"[OMS] Error cancelling resting stop {old_stop_id} on 100% exit: {cx_err}")

    # Step 2: Dispatch Market Sell for freed tranche shares
    campaign_id = getattr(pos, "campaign_id", f"{portfolio.id}_{pos.stock.ticker}")
    tranche_client_id = f"v5_p{portfolio.id}_c{campaign_id}_{pos.stock.ticker}_{tranche_label}_sell"
    try:
        sell_trade = executor.place_advanced_order(
            portfolio=portfolio,
            stock=pos.stock,
            action="SELL",
            order_type="MARKET",
            quantity=tranche_shares,
            price=(
                getattr(pos, "current_price", None)
                or pos.stock.latest_close_price
            ),
            client_order_id=tranche_client_id,
        )
        if not sell_trade:
            raise RuntimeError("Market sell returned None")
        pos.quantity = remaining_shares
        if hasattr(pos, "save"):
            try:
                pos.save(update_fields=["quantity"])
            except Exception:
                try:
                    pos.save()
                except Exception:
                    pass
        return True
    except Exception as sell_err:
        # Step 3: Verify whether the sell actually executed on the broker before rolling back!
        if not is_deterministic_rejection(sell_err):
            existing_sell = executor.get_order_by_client_order_id(tranche_client_id) if hasattr(executor, "get_order_by_client_order_id") else None
            existing_status = (getattr(existing_sell, "status", None) or (existing_sell.get("status") if isinstance(existing_sell, dict) else "")).upper().strip() if existing_sell else ""
            if existing_status in ["FILLED", "PARTIALLY_FILLED", "NEW", "ACCEPTED"]:
                logger.warning(
                    f"[OMS] {tranche_label} sell threw timeout ({sell_err}) but exists on broker ({existing_status}). Skipping rollback."
                )
                pos.quantity = remaining_shares
                if hasattr(pos, "save"):
                    try:
                        pos.save(update_fields=["quantity"])
                    except Exception:
                        try:
                            pos.save()
                        except Exception:
                            pass
                return True

        # Confirmed deterministic rejection: Roll back stop quantity to 100% (original_qty)
        logger.critical(
            f"[OMS] Confirmed {tranche_label} sell failure ({sell_err})! Rolling back stop {new_stop_id} to {original_qty} shares."
        )
        if hasattr(executor, "replace_broker_order") and new_stop_id:
            try:
                rollback_resp = executor.replace_broker_order(
                    order_id=new_stop_id,
                    new_quantity=original_qty,
                    new_stop_price=getattr(pos, "current_stop_price", safe_stop_price),
                )
                rb_id = getattr(rollback_resp, "id", None) or (rollback_resp.get("id") if isinstance(rollback_resp, dict) else None)
                if rollback_resp and rb_id:
                    pos.active_stop_order_id = str(rb_id)
                    cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(rb_id), timeout=86400 * 30)
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            except Exception as rollback_err:
                logger.error(
                    f"[OMS] Network timeout or broker failure during emergency stop rollback for {new_stop_id}: {rollback_err}. "
                    "Position stop quantity may be desynchronized with broker."
                )
        return False
