"""Realized execution quality (slippage) for Strategy V10.1.

V10.1 decides at a completed regular-session close and executes at the next
open.  The gap between the decision price, the price actually sent to the
broker, and the price the broker reports as the average fill used to be
invisible.  This module makes that gap a stored, queryable fact.

Definitions
-----------
``decision_reference_price``
    The price the signal decided against.  For V10.1 that is the verified RTH
    close the engine used for sizing.  If no close is available the caller may
    record the submit-time quote instead and label it explicitly.

``submit_reference_price``
    The limit price (or, for a market order, the market reference) handed to
    the broker.

``filled_price``
    The broker's actual average fill for the trade.

Slippage is side-aware and always a *cost when positive*::

    BUY : (fill - reference) / reference * 10000
    SELL: (reference - fill) / reference * 10000

A buy filling above its reference and a sell filling below its reference are
therefore both positive.  Slippage is stored against the decision reference
when one exists, otherwise against the submit reference (``slippage_source``
says which).  When neither exists ``slippage_bps`` stays ``None`` and
``slippage_source`` is ``"unknown"`` -- an unmeasured fill is never reported as
zero.  No price is ever synthesized.

This module is deliberately side-effect free at import time; the Django
signals in :mod:`trading.signals` call :func:`recompute_trade_quality` when a
trade or one of its fill slices is persisted.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

BPS_SCALE = Decimal("10000")
BPS_QUANTUM = Decimal("0.0001")

DEFAULT_SLIPPAGE_ALERT_CAP_BPS = 25

SESSION_REGULAR = "regular"
SESSION_OVERNIGHT = "overnight"

SOURCE_DECISION = "decision"
SOURCE_SUBMIT = "submit"
SOURCE_UNKNOWN = "unknown"

FILLED_STATUSES = ("FILLED", "PARTIALLY_FILLED")


@dataclass(frozen=True)
class ExecutionQuality:
    """The measured prices and the signed cost they imply."""

    decision_slippage_bps: Optional[Decimal]
    submit_slippage_bps: Optional[Decimal]
    slippage_bps: Optional[Decimal]
    slippage_source: str


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _positive(value: Optional[Decimal]) -> Optional[Decimal]:
    return value if value is not None and value > 0 else None


def _quantize_bps(value: Decimal) -> Decimal:
    return value.quantize(BPS_QUANTUM, rounding=ROUND_HALF_UP)


def signed_slippage_bps(
    reference: Any, fill: Any, action: str
) -> Optional[Decimal]:
    """Side-aware slippage in basis points, or ``None`` without both prices.

    ``None`` is intentional: a missing reference is a data gap, not 0 bps.
    """

    ref = _positive(_dec(reference))
    filled = _positive(_dec(fill))
    if ref is None or filled is None:
        return None

    side = str(action or "").strip().upper()
    if side == "BUY":
        delta = filled - ref
    elif side == "SELL":
        delta = ref - filled
    else:
        return None

    return _quantize_bps(delta / ref * BPS_SCALE)


def measure_execution_quality(
    *,
    action: str,
    fill_price: Any,
    decision_reference: Any = None,
    submit_reference: Any = None,
) -> ExecutionQuality:
    """Measure a fill against the best available reference.

    The decision reference is preferred because it is the price the strategy
    actually decided against.  The submit reference is a labelled fallback, not
    a substitute for a missing RTH close.
    """

    decision_bps = signed_slippage_bps(decision_reference, fill_price, action)
    submit_bps = signed_slippage_bps(submit_reference, fill_price, action)

    if decision_bps is not None:
        return ExecutionQuality(
            decision_slippage_bps=decision_bps,
            submit_slippage_bps=submit_bps,
            slippage_bps=decision_bps,
            slippage_source=SOURCE_DECISION,
        )
    if submit_bps is not None:
        return ExecutionQuality(
            decision_slippage_bps=None,
            submit_slippage_bps=submit_bps,
            slippage_bps=submit_bps,
            slippage_source=SOURCE_SUBMIT,
        )
    return ExecutionQuality(
        decision_slippage_bps=None,
        submit_slippage_bps=None,
        slippage_bps=None,
        slippage_source=SOURCE_UNKNOWN,
    )


# -- persistence -----------------------------------------------------------


def average_fill_price(trade: Any) -> Optional[Decimal]:
    """Actual average fill price for ``trade``.

    The broker-reported ``filled_price`` wins.  When a broker reports slice
    fills instead (partial fills) the quantity-weighted average of the stored
    ``TradeFill`` rows is used.  No price is inferred when both are missing.
    """

    direct = _positive(_dec(getattr(trade, "filled_price", None)))
    if direct is not None:
        return direct

    if getattr(trade, "pk", None) is None:
        return None

    try:
        fills = list(trade.fills.all())
    except Exception:
        return None

    total_quantity = 0
    total_notional = Decimal("0")
    for fill in fills:
        price = _positive(_dec(getattr(fill, "fill_price", None)))
        quantity = int(getattr(fill, "fill_quantity", 0) or 0)
        if price is None or quantity <= 0:
            continue
        total_quantity += quantity
        total_notional += price * Decimal(quantity)

    if total_quantity <= 0 or total_notional <= 0:
        return None
    return total_notional / Decimal(total_quantity)


def resolve_alert_cap_bps(settings_obj: Any = None) -> int:
    """Configured slippage cap (default 25 bps).  Bad values fall back."""

    if settings_obj is None:
        try:
            from trading.models import SystemSettings

            settings_obj = SystemSettings.get_settings()
        except Exception:
            return DEFAULT_SLIPPAGE_ALERT_CAP_BPS

    raw = getattr(settings_obj, "slippage_alert_cap_bps", None)
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_SLIPPAGE_ALERT_CAP_BPS
    return cap if cap > 0 else DEFAULT_SLIPPAGE_ALERT_CAP_BPS


def session_for_trade(trade: Any) -> str:
    return SESSION_OVERNIGHT if bool(getattr(trade, "is_overnight", False)) else SESSION_REGULAR


def _update_fields(trade: Any, fields: Dict[str, Any]) -> bool:
    """Persist ``fields`` without re-entering the post_save signal."""

    if getattr(trade, "pk", None) is None:
        for name, value in fields.items():
            setattr(trade, name, value)
        return False

    changed = {
        name: value
        for name, value in fields.items()
        if getattr(trade, name, None) != value
    }
    if not changed:
        return False

    try:
        from portfolio.models import Trade

        Trade.objects.filter(pk=trade.pk).update(**changed)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(
            "[ExecutionQuality] could not persist quality for Trade #%s: %s",
            trade.pk,
            exc,
        )
        return False

    for name, value in changed.items():
        setattr(trade, name, value)
    return True


def _alert_if_over_cap(
    trade: Any, bps: Optional[Decimal], source: str, fill_price: Optional[Decimal]
) -> None:
    if bps is None:
        return

    cap = resolve_alert_cap_bps()
    if bps <= Decimal(cap):
        return
    if bool(getattr(trade, "slippage_alerted", False)):
        return

    ticker = getattr(getattr(trade, "stock", None), "ticker", "?")
    action = str(getattr(trade, "trade_type", "") or "").upper()
    reference_label = "decision" if source == SOURCE_DECISION else "submit"
    reference = (
        getattr(trade, "decision_reference_price", None)
        if source == SOURCE_DECISION
        else getattr(trade, "submit_reference_price", None)
    )
    detail = (
        "[ExecutionQuality] SLIPPAGE CAP BREACH: "
        f"{action} {ticker} filled at {fill_price} "
        f"vs {reference_label} reference {reference} "
        f"= {bps} bps (cap {cap} bps, session {session_for_trade(trade)})"
    )
    logger.warning(detail)
    try:
        from trading.models import AutomationLog

        AutomationLog.objects.create(
            action="ORDER_EXEC",
            status="WARNING",
            details=detail,
            signals_count=0,
            trades_count=1,
            total_value=getattr(getattr(trade, "portfolio", None), "total_value", Decimal("0.00"))
            or Decimal("0.00"),
        )
    except Exception as exc:  # pragma: no cover - logging must never break a fill
        logger.warning("[ExecutionQuality] alert log failed: %s", exc)

    _update_fields(trade, {"slippage_alerted": True})


def _note_unknown_reference(trade: Any, fill_price: Optional[Decimal]) -> None:
    """Log that a fill cannot be measured, without pretending it is 0.

    This is deliberately a log line and not an alert: a broker can create a
    filled row before the router has attached the submit and decision
    references, and a later reconciliation may make it measurable.  The
    durable facts are the stored ``slippage_source='unknown'`` and the report's
    unknown count.
    """

    ticker = getattr(getattr(trade, "stock", None), "ticker", "?")
    action = str(getattr(trade, "trade_type", "") or "").upper()
    logger.debug(
        "[ExecutionQuality] %s %s fill %s has no usable decision or submit "
        "reference; slippage is unknown, not 0 (session %s)",
        action,
        ticker,
        fill_price if fill_price is not None else "n/a",
        session_for_trade(trade),
    )


def apply_execution_quality(
    trade: Any,
    *,
    decision_reference: Any = None,
    decision_reference_source: str = "",
    submit_reference: Any = None,
    fill_price: Any = None,
) -> Any:
    """Record the references and compute/persist slippage for one fill.

    Callers may pass the decision and submit references explicitly (the router
    does this at submit time).  Anything omitted keeps the value already stored
    on the trade.  ``fill_price`` defaults to the trade's real average fill.
    """

    if trade is None:
        return trade

    updates: Dict[str, Any] = {}

    decision_price = _positive(_dec(decision_reference))
    if decision_price is not None:
        updates["decision_reference_price"] = decision_price
        updates["decision_reference_source"] = (
            str(decision_reference_source or "rth_close").strip() or "rth_close"
        )

    submit_price = _positive(_dec(submit_reference))
    if submit_price is not None:
        updates["submit_reference_price"] = submit_price

    if updates:
        _update_fields(trade, updates)

    if str(getattr(trade, "status", "") or "").upper() not in FILLED_STATUSES:
        return trade

    fill = _positive(_dec(fill_price))
    if fill is None:
        fill = average_fill_price(trade)
    if fill is None:
        # A filled row without a fill price is a broker data gap; keep the
        # record explicitly unknown instead of inventing one.
        _update_fields(
            trade,
            {
                "decision_slippage_bps": None,
                "submit_slippage_bps": None,
                "slippage_bps": None,
                "slippage_source": SOURCE_UNKNOWN,
                "slippage_session": session_for_trade(trade),
            },
        )
        _note_unknown_reference(trade, None)
        return trade

    quality = measure_execution_quality(
        action=str(getattr(trade, "trade_type", "") or ""),
        fill_price=fill,
        decision_reference=getattr(trade, "decision_reference_price", None),
        submit_reference=getattr(trade, "submit_reference_price", None),
    )

    _update_fields(
        trade,
        {
            "decision_slippage_bps": quality.decision_slippage_bps,
            "submit_slippage_bps": quality.submit_slippage_bps,
            "slippage_bps": quality.slippage_bps,
            "slippage_source": quality.slippage_source,
            "slippage_session": session_for_trade(trade),
        },
    )
    if quality.slippage_source == SOURCE_UNKNOWN:
        _note_unknown_reference(trade, fill)
    else:
        _alert_if_over_cap(trade, quality.slippage_bps, quality.slippage_source, fill)
    return trade


def recompute_trade_quality(trade: Any) -> Any:
    """Idempotent hook used by the post-save signals."""

    if trade is None:
        return trade
    if str(getattr(trade, "status", "") or "").upper() not in FILLED_STATUSES:
        return trade
    return apply_execution_quality(trade)


# -- aggregate report ------------------------------------------------------


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _percentile(values: Sequence[Decimal], fraction: float) -> Optional[Decimal]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    # Nearest-rank p95: small samples must not be smoothed into a lower number.
    index = max(0, min(len(ordered) - 1, int(math.ceil(fraction * len(ordered))) - 1))
    return ordered[index]


def _stats(
    measured: Sequence[Decimal],
    unknown: int,
    cap_bps: int,
) -> Dict[str, Any]:
    breaches = sum(1 for value in measured if value > Decimal(cap_bps))
    if not measured:
        return {
            "count": 0,
            "unknown": unknown,
            "mean_bps": None,
            "median_bps": None,
            "p95_bps": None,
            "max_bps": None,
            "min_bps": None,
            "breaches": 0,
            "cap_bps": cap_bps,
        }

    total = sum(measured, Decimal("0"))
    mean = _quantize_bps(total / Decimal(len(measured)))
    rounded = sorted(measured)
    median = rounded[len(rounded) // 2] if len(rounded) % 2 else _quantize_bps(
        (rounded[len(rounded) // 2 - 1] + rounded[len(rounded) // 2]) / Decimal("2")
    )
    return {
        "count": len(measured),
        "unknown": unknown,
        "mean_bps": mean,
        "median_bps": median,
        "p95_bps": _percentile(measured, 0.95),
        "max_bps": rounded[-1],
        "min_bps": rounded[0],
        "breaches": breaches,
        "cap_bps": cap_bps,
    }


def aggregate_execution_quality(
    *,
    portfolio: Any = None,
    ticker: Optional[str] = None,
    session: Optional[str] = None,
    since: Any = None,
    queryset: Optional[Iterable[Any]] = None,
    settings_obj: Any = None,
) -> Dict[str, Any]:
    """Mean/median/p95 slippage overall, by ticker, and by session window.

    ``None`` slippage rows are counted as ``unknown`` and never folded in as
    zero.  The result is a plain dict; Decimal values are JSON-friendly when
    serialised through :func:`stats_to_json`.
    """

    cap_bps = resolve_alert_cap_bps(settings_obj)

    if queryset is None:
        from portfolio.models import Trade

        qs = Trade.objects.filter(status__in=FILLED_STATUSES)
        if portfolio is not None:
            qs = qs.filter(portfolio=portfolio)
        if ticker:
            qs = qs.filter(stock__ticker__iexact=ticker)
        if session:
            wanted = str(session).strip().lower()
            if wanted == SESSION_OVERNIGHT:
                qs = qs.filter(is_overnight=True)
            elif wanted in (SESSION_REGULAR, "rth"):
                qs = qs.filter(is_overnight=False)
        day = _as_date(since)
        if day is not None:
            qs = qs.filter(created_at__date__gte=day)
        queryset = list(qs.select_related("stock", "portfolio"))

    trades: List[Any] = []
    for trade in queryset:
        if str(getattr(trade, "status", "") or "").upper() in FILLED_STATUSES:
            trades.append(trade)

    overall_values: List[Decimal] = []
    overall_unknown = 0
    by_ticker: Dict[str, Dict[str, List]] = {}
    by_session: Dict[str, Dict[str, List]] = {}
    by_ticker_session: Dict[str, Dict[str, List]] = {}

    for trade in trades:
        value = _dec(getattr(trade, "slippage_bps", None))
        symbol = str(getattr(getattr(trade, "stock", None), "ticker", "?")).upper()
        window = str(getattr(trade, "slippage_session", "") or "").strip().lower()
        if not window:
            window = session_for_trade(trade)

        for bucket, key in (
            (by_ticker, symbol),
            (by_session, window),
            (by_ticker_session, f"{symbol}|{window}"),
        ):
            entry = bucket.setdefault(key, {"values": [], "unknown": 0})
            if value is None:
                entry["unknown"] += 1
            else:
                entry["values"].append(value)

        if value is None:
            overall_unknown += 1
        else:
            overall_values.append(value)

    def _bucket(bucket: Dict[str, Dict[str, List]]) -> Dict[str, Dict[str, Any]]:
        return {
            key: _stats(entry["values"], entry["unknown"], cap_bps)
            for key, entry in sorted(bucket.items())
        }

    return {
        "overall": _stats(overall_values, overall_unknown, cap_bps),
        "by_ticker": _bucket(by_ticker),
        "by_session": _bucket(by_session),
        "by_ticker_session": _bucket(by_ticker_session),
    }


def stats_to_json(value: Any) -> Any:
    """Recursively turn Decimals into strings for JSON output."""

    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: stats_to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [stats_to_json(item) for item in value]
    return value


__all__ = [
    "BPS_QUANTUM",
    "BPS_SCALE",
    "DEFAULT_SLIPPAGE_ALERT_CAP_BPS",
    "ExecutionQuality",
    "FILLED_STATUSES",
    "SESSION_OVERNIGHT",
    "SESSION_REGULAR",
    "SOURCE_DECISION",
    "SOURCE_SUBMIT",
    "SOURCE_UNKNOWN",
    "aggregate_execution_quality",
    "apply_execution_quality",
    "average_fill_price",
    "measure_execution_quality",
    "recompute_trade_quality",
    "resolve_alert_cap_bps",
    "session_for_trade",
    "signed_slippage_bps",
    "stats_to_json",
]
