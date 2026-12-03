"""Guarded 23/5 execution for Strategy V10.1.

This service is the only place that may submit an order while the regular
session is closed.  It deliberately does *not* reuse the market-order
rebalance path: night orders are limit-only, bounded by the last verified RTH
close, gated on a fresh two-sided quote, cancelled at 20:30 ET, and never carry
a bracket/OCO.

The service fails closed at every step:

* policy mode ``off``/``exits_only`` or an unverified daily close -> no order;
* paper/dry-run accounts -> no order (there is no real night book to gate on);
* a missing executor, quote feed, or quote field -> no order;
* a sell leg that cannot be placed -> all buy legs for that cycle are skipped,
  because the buy was funded by the sell.

If no night order is placed, nothing is lost: the unchanged V10.1 target is
executed by the normal 09:30 cycle.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from django.utils import timezone

from portfolio.models import Trade
from trading.models import AutomationLog, SystemSettings
from trading.services.overnight_policy import (
    CODE_BAD_QUOTE,
    CODE_DEFERRED_EXIT,
    CODE_DISABLED,
    CODE_NO_QUOTE,
    CODE_OK,
    CODE_OUTSIDE_WINDOW,
    MODE_OFF,
    OvernightConfig,
    OvernightQuote,
    OvernightWindow,
    assess_order,
    describe_policy,
    overnight_window_state,
    resolve_config,
)

logger = logging.getLogger(__name__)

# Alpaca's overnight book accepts DAY or GTC on LIMIT orders.  V10.1 uses DAY
# (the order remains active through the next day's sessions until 20:00 ET).
# Kept as a constant so the documentation freshness test tracks the code.
OVERNIGHT_TIME_IN_FORCE = "DAY"


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
    except Exception:
        return None
    # NaN/Infinity are malformed book values, not tradeable prices.  Dropping
    # them here means a bad broker payload becomes "no quote" and never reaches
    # Decimal comparisons that would raise InvalidOperation (#300).
    return parsed if parsed.is_finite() else None


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt_timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def quote_from_broker_payload(raw: Any, now: Optional[datetime] = None) -> Optional[OvernightQuote]:
    """Normalise an Alpaca-style quote payload, or ``None`` if incomplete."""

    if not isinstance(raw, dict):
        return None
    bid = _decimal(raw.get("bid") if raw.get("bid") is not None else raw.get("bp"))
    ask = _decimal(raw.get("ask") if raw.get("ask") is not None else raw.get("ap"))
    if bid is None or ask is None:
        return None
    bid_size = raw.get("bid_size")
    if bid_size is None:
        bid_size = raw.get("bs")
    ask_size = raw.get("ask_size")
    if ask_size is None:
        ask_size = raw.get("as")
    try:
        bid_size = int(float(bid_size or 0))
        ask_size = int(float(ask_size or 0))
    except (TypeError, ValueError, OverflowError):
        return None
    as_of = _parse_timestamp(
        raw.get("timestamp") if raw.get("timestamp") is not None else raw.get("t")
    )
    if as_of is None:
        return None
    return OvernightQuote(
        bid=bid,
        ask=ask,
        bid_size=bid_size,
        ask_size=ask_size,
        as_of=as_of,
    )


class OvernightExecutionService:
    """Apply the guarded policy to one V10.1 plan."""

    def __init__(
        self,
        portfolio,
        settings=None,
        now: Optional[datetime] = None,
        quote_provider: Optional[Callable[[str], Any]] = None,
        router=None,
    ):
        self.portfolio = portfolio
        self.settings = settings or SystemSettings.get_settings()
        self.now = now or timezone.now()
        self.config: OvernightConfig = resolve_config(self.settings)
        self.window: OvernightWindow = overnight_window_state(
            self.now, config=self.config
        )
        if router is None:
            from trading.services.order_router import get_order_router

            router = get_order_router(portfolio)
        self.router = router
        self.quote_provider = quote_provider or self._default_quote_provider()

    # -- wiring ------------------------------------------------------------

    def _default_quote_provider(self) -> Optional[Callable[[str], Any]]:
        try:
            from trading.services.order_router import _get_broker_executor

            executor = _get_broker_executor(self.portfolio)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("[Overnight] no broker executor for quotes: %s", exc)
            return None
        client = getattr(executor, "client", None)
        if client is None or not hasattr(client, "get_latest_quote"):
            return None

        def fetch(symbol: str):
            return client.get_latest_quote(symbol)

        return fetch

    def _quote(self, ticker: str) -> Optional[OvernightQuote]:
        if self.quote_provider is None:
            return None
        try:
            raw = self.quote_provider(ticker)
        except Exception as exc:
            logger.warning("[Overnight] quote fetch failed for %s: %s", ticker, exc)
            return None
        if isinstance(raw, OvernightQuote):
            return raw
        return quote_from_broker_payload(raw, self.now)

    # -- 20:30 cutoff ------------------------------------------------------

    def maintain(self) -> Dict[str, Any]:
        """Cancel night orders once the 20:00-20:30 window is over.

        Called on every daemon tick and at the start of every cycle, so a
        restarted process still re-arms correctly.  Orders are only cancelled
        when the window is *not* open, which makes this idempotent.
        """

        # Only the live entry window is exempt.  When the policy is disabled,
        # any night order that was already working is cancelled immediately
        # rather than left to work unguarded.
        if self.config.enabled and self.window.entry_open:
            return {"cancelled": 0, "reason": "entry window is open"}

        from trading.services.order_router import OPEN_ORDER_STATUSES

        open_orders = list(
            Trade.objects.filter(
                portfolio=self.portfolio,
                is_overnight=True,
                status__in=OPEN_ORDER_STATUSES,
                is_settled=False,
            )
        )
        cancelled = 0
        failed_ids = []
        for trade in open_orders:
            try:
                if self.router.cancel_order(
                    trade.id, reason="20:30 ET overnight cutoff; re-armed for 09:30"
                ):
                    cancelled += 1
                else:
                    failed_ids.append(trade.id)
            except Exception as exc:
                failed_ids.append(trade.id)
                logger.warning(
                    "[Overnight] failed to cancel night order #%s: %s", trade.id, exc
                )

        total_value = getattr(self.portfolio, "total_value", Decimal("0.00"))
        if cancelled:
            AutomationLog.objects.create(
                action="ORDER_EXEC",
                status="INFO",
                details=(
                    "[Overnight] 20:30 ET cutoff: cancelled "
                    f"{cancelled} night order(s). V10.1 is re-armed for the "
                    "09:30 ET regular session."
                ),
                signals_count=0,
                trades_count=cancelled,
                total_value=total_value,
            )
        if failed_ids:
            AutomationLog.objects.create(
                action="ORDER_EXEC",
                status="ERROR",
                details=(
                    "[Overnight] 20:30 ET cutoff: failed to cancel "
                    f"{len(failed_ids)} night order(s): "
                    f"{', '.join(f'#{trade_id}' for trade_id in failed_ids)}. "
                    "They remain open; manual intervention may be required."
                ),
                signals_count=0,
                trades_count=0,
                total_value=total_value,
            )
        return {
            "cancelled": cancelled,
            "failed": len(failed_ids),
            "failed_ids": failed_ids,
            "phase": self.window.phase,
            "success": not failed_ids,
        }

    # -- execution ---------------------------------------------------------

    def execute(
        self,
        plan: Dict[str, Any],
        prices: Optional[Dict[str, Tuple[Any, Decimal]]] = None,
    ) -> Dict[str, Any]:
        """Submit the gated night legs for a ready V10.1 plan."""

        base = {
            "mode": self.config.mode,
            "phase": self.window.phase,
            "policy": describe_policy(self.config),
            "executed": [],
            "skipped": [],
            "success": False,
        }

        if not self.config.enabled:
            base.update(success=True, message="overnight execution is off")
            return base

        if not self.window.entry_open:
            base.update(
                success=True,
                code=CODE_OUTSIDE_WINDOW,
                message=f"outside the guarded window ({self.window.phase})",
            )
            return base

        if not plan or not plan.get("ready"):
            base.update(
                code="PLAN_NOT_READY",
                message="V10.1 plan is not ready; refusing night orders",
            )
            return base

        if getattr(self.settings, "execution_mode", "") != "broker":
            base.update(
                success=True,
                code="DRY_RUN",
                message=(
                    "paper mode: no night order submitted (there is no real "
                    "night book to gate on)"
                ),
            )
            return base

        from trading.services.order_router import _is_broker_connected

        if not _is_broker_connected(self.portfolio):
            base.update(
                code="BROKER_NOT_CONNECTED",
                message="broker is not connected; refusing night orders",
            )
            return base

        if self.quote_provider is None:
            base.update(
                code=CODE_NO_QUOTE,
                message="no overnight quote source; refusing night orders",
            )
            return base

        if prices is None:
            from trading.services.engine_v10 import V10Engine

            prices = V10Engine(portfolio=self.portfolio).latest_quotes()

        as_of = plan.get("as_of")
        deltas = self._deltas(plan)
        if not deltas:
            base.update(success=True, message="already at target; no night legs")
            return base

        priced: Dict[str, Tuple[Any, Decimal]] = {}
        sell_failed = False
        sell_working = False
        for ticker, _stock, _delta, action in deltas:
            quote_price = prices.get(ticker)
            if quote_price is None:
                self._skip(base, ticker, action, "NO_VERIFIED_CLOSE", None)
                sell_failed = sell_failed or action == "SELL"
                continue
            priced[ticker] = quote_price

        for ticker, stock, delta, action in deltas:
            price_day, price = priced.get(ticker, (None, None))  # type: ignore[assignment]
            if price is None:
                sell_failed = sell_failed or action == "SELL"
                continue
            if as_of is None or price_day != as_of:
                self._skip(
                    base,
                    ticker,
                    action,
                    "STALE_VERIFIED_CLOSE",
                    f"close is {price_day}, plan is {as_of}",
                )
                sell_failed = sell_failed or action == "SELL"
                continue

            if action == "BUY" and sell_failed:
                self._skip(
                    base,
                    ticker,
                    action,
                    "SELL_NOT_FILLED" if sell_working else "SELL_LEG_FAILED",
                    (
                        "funding sell is still working (unfilled)"
                        if sell_working
                        else "funding sell leg was not placed"
                    ),
                )
                continue

            is_risk_exit = bool(
                action == "SELL" and str(plan.get("regime", "")).upper() == "RISK_OFF"
            )
            # guarded_entries: a rotation SELL is an exit, and exits are
            # deferred to the 09:30 open.  Skip it before the quote lookup and
            # the router so no night order is ever left working.  The funding
            # buy is then skipped by the existing SELL_LEG_FAILED discipline.
            if (
                action == "SELL"
                and not is_risk_exit
                and self.config.defers_rotation_sells
            ):
                self._skip(
                    base,
                    ticker,
                    action,
                    CODE_DEFERRED_EXIT,
                    "guarded_entries defers rotation sells to the 09:30 open",
                )
                sell_failed = True
                continue

            quote = self._quote(ticker)
            try:
                decision = assess_order(
                    action=action,
                    quantity=abs(int(delta)),
                    last_rth_close=price,
                    quote=quote,
                    now=self.now,
                    config=self.config,
                    window=self.window,
                    close_proven=True,
                    is_risk_exit=is_risk_exit,
                )
            except Exception as exc:
                # A malformed quote must fail closed for this symbol without
                # aborting the other legs of the night cycle (#300).
                logger.warning(
                    "[Overnight] quote assessment failed for %s %s: %s",
                    action,
                    ticker,
                    exc,
                )
                self._skip(
                    base,
                    ticker,
                    action,
                    CODE_BAD_QUOTE,
                    f"quote assessment failed: {exc}",
                )
                sell_failed = sell_failed or action == "SELL"
                continue
            if not decision.allowed:
                self._skip(base, ticker, action, decision.code, decision.reason)
                sell_failed = sell_failed or action == "SELL"
                continue

            try:
                trade = self.router.route_order(
                    portfolio=self.portfolio,
                    stock=stock,
                    action=action,
                    order_type="LIMIT",
                    quantity=abs(int(delta)),
                    limit_price=decision.limit_price,
                    price=decision.limit_price,
                    time_in_force=OVERNIGHT_TIME_IN_FORCE,
                    extended_hours=True,
                    night_book=True,
                    strategy_context="v10",
                    decision_reference_price=price,
                    decision_reference_source="rth_close",
                    confirm_fill=(action == "SELL"),
                )
            except Exception as exc:
                logger.warning(
                    "[Overnight] %s %s was rejected by the router: %s",
                    action,
                    ticker,
                    exc,
                )
                self._skip(base, ticker, action, "ROUTER_REJECTED", str(exc))
                sell_failed = sell_failed or action == "SELL"
                continue

            if trade is not None:
                status = str(getattr(trade, "status", "") or "").upper()
                if status in ("REJECTED", "CANCELLED", "CANCELED", "EXPIRED", "FAILED"):
                    # The router can persist a terminal row instead of raising
                    # (broker rejection, immediate cancel/expiry).  That order
                    # was not placed: a SELL must not fund the BUY leg and the
                    # run must not report success on it.
                    self._skip(
                        base,
                        ticker,
                        action,
                        f"ORDER_{status}",
                        f"router returned a terminal {status} order",
                    )
                    sell_failed = sell_failed or action == "SELL"
                    continue
                if (
                    getattr(trade, "source", "manual") == "manual"
                    and hasattr(trade, "save")
                ):
                    trade.source = "v10"
                    trade.save(update_fields=["source"])
                base["executed"].append(
                    {
                        "ticker": ticker,
                        "action": action,
                        "quantity": abs(int(delta)),
                        "limit_price": str(decision.limit_price),
                        "trade_id": trade.id,
                        "reason": decision.reason,
                    }
                )
                if action == "SELL":
                    filled = getattr(trade, "filled_quantity", 0) or 0
                    if status != "FILLED" or filled < abs(int(delta)):
                        # A working sell does not release cash; the backing BUY
                        # must wait for a confirmed fill or the 09:30 rotation.
                        sell_working = True
                        sell_failed = True
            else:
                # A router that silently returns None did not place the order;
                # a sell leg that did not happen cannot fund the buy leg.
                self._skip(base, ticker, action, "ROUTER_RETURNED_NONE", None)
                sell_failed = sell_failed or action == "SELL"

        executed = len(base["executed"])
        skipped = len(base["skipped"])
        base["success"] = executed > 0
        base["message"] = (
            f"guarded 23/5 window: {executed} limit order(s), "
            f"{skipped} skipped"
        )
        details = base["message"]
        if base["skipped"]:
            details += " | " + "; ".join(
                f"{item['action']} {item['ticker']}: {item['code']}"
                for item in base["skipped"][:12]
            )
        AutomationLog.objects.create(
            action="ORDER_EXEC",
            status="SUCCESS" if executed else "INFO",
            details=f"[Overnight] {details}",
            signals_count=0,
            trades_count=executed,
            total_value=getattr(self.portfolio, "total_value", Decimal("0.00")),
        )
        return base

    def _deltas(self, plan: Dict[str, Any]) -> List[Tuple[str, Any, int, str]]:
        """Net target deltas, sells first, mirroring the RTH router rules."""

        from trading.services.order_router import (
            MIN_REBALANCE_SHARES,
            OPEN_ORDER_STATUSES,
        )

        current: Dict[str, int] = {}
        stocks: Dict[str, Any] = {}
        for position in self.portfolio.positions.all().select_related("stock"):
            key = position.stock.ticker.upper()
            current[key] = current.get(key, 0) + position.quantity
            stocks.setdefault(key, position.stock)

        targets: Dict[str, Tuple[Any, int]] = {}
        for stock, qty in (plan.get("allocations") or {}).items():
            key = stock.ticker.upper()
            previous = targets.get(key)
            if previous is None or qty > previous[1]:
                targets[key] = (stock, qty)

        open_tickers = {
            ticker.upper()
            for ticker in Trade.objects.filter(
                portfolio=self.portfolio,
                status__in=OPEN_ORDER_STATUSES,
                is_settled=False,
            ).values_list("stock__ticker", flat=True)
        }

        legs: List[Tuple[str, Any, int, str]] = []
        for key, (target_stock, target_qty) in targets.items():
            delta = target_qty - current.get(key, 0)
            if delta == 0 or key in open_tickers:
                continue
            if abs(delta) < MIN_REBALANCE_SHARES:
                continue
            stock = stocks.get(key) or target_stock
            legs.append((key, stock, delta, "SELL" if delta < 0 else "BUY"))
        legs.sort(key=lambda item: 0 if item[3] == "SELL" else 1)
        return legs

    @staticmethod
    def _skip(
        base: Dict[str, Any],
        ticker: str,
        action: str,
        code: str,
        reason: Optional[str],
    ) -> None:
        base["skipped"].append(
            {
                "ticker": ticker,
                "action": action,
                "code": code,
                "reason": reason or "",
            }
        )


__all__ = [
    "OvernightExecutionService",
    "quote_from_broker_payload",
]
