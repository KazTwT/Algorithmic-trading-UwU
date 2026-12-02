"""Dependency-free cycle/broker metrics for the operator layer.

The autotrader and order router update a tiny process-local registry; the
``/api/metrics/`` probe renders it as JSON.  Rendering is read-only: it never
writes a row, calls a broker, or opens a network socket.

Every recorded broker/driver error is passed through :func:`redact_secrets`
before it is stored.  The payload additionally exposes only the exception
*class* and a redacted, length-capped message, so a token or account id can
never leak from a stack trace into an operator dashboard.
"""

from __future__ import annotations

import functools
import math
import threading
import time
from datetime import datetime, timezone as dt_timezone
from typing import Any, Callable, Dict, Optional

from trading.services.redaction import REDACTED, redact_secrets

DEFAULT_SYNC_STALE_AFTER_SECONDS = 1800
MAX_ERROR_TEXT = 300

_lock = threading.Lock()

_cycle: Dict[str, Any] = {
    "runs": 0,
    "successes": 0,
    "failures": 0,
    "skipped": 0,
    "last_duration_seconds": None,
    "last_status": None,
    "last_completed_at": None,
    "total_duration_seconds": 0.0,
    "max_duration_seconds": 0.0,
}

_broker: Dict[str, Any] = {
    "requests": 0,
    "successes": 0,
    "failures": 0,
    "last_latency_ms": None,
    "total_latency_ms": 0.0,
    "max_latency_ms": 0.0,
    "last_operation": None,
    "last_error_class": None,
    "last_error": None,
    "by_operation": {},
}

_order_rejects: Dict[str, Any] = {"total": 0, "by_reason": {}}
_gate_failures: Dict[str, Any] = {"total": 0, "by_reason": {}}
_sync: Dict[str, Any] = {"failures": 0, "last_failure_class": None}


def _utc_iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch), tz=dt_timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _safe_text(value: Any, limit: int = MAX_ERROR_TEXT) -> Optional[str]:
    if value is None:
        return None
    try:
        text = str(value)
    except Exception:
        return None
    cleaned = redact_secrets(text)
    cleaned = "" if cleaned is None else str(cleaned)
    return cleaned[:limit]


def _safe_reason(value: Any) -> str:
    """Normalise a gate/reject code without allowing free-form secret text."""

    text = _safe_text(value, limit=80) or "unknown"
    text = text.strip().replace(" ", "_")
    return text.upper() or "UNKNOWN"


def _bump(mapping: Dict[str, int], key: str) -> None:
    mapping[key] = int(mapping.get(key, 0)) + 1


def reset_metrics() -> None:
    """Test/helper reset.  Never called by the read-only endpoint."""

    with _lock:
        _cycle.update(
            {
                "runs": 0,
                "successes": 0,
                "failures": 0,
                "skipped": 0,
                "last_duration_seconds": None,
                "last_status": None,
                "last_completed_at": None,
                "total_duration_seconds": 0.0,
                "max_duration_seconds": 0.0,
            }
        )
        _broker.update(
            {
                "requests": 0,
                "successes": 0,
                "failures": 0,
                "last_latency_ms": None,
                "total_latency_ms": 0.0,
                "max_latency_ms": 0.0,
                "last_operation": None,
                "last_error_class": None,
                "last_error": None,
                "by_operation": {},
            }
        )
        _order_rejects.clear()
        _order_rejects.update({"total": 0, "by_reason": {}})
        _gate_failures.clear()
        _gate_failures.update({"total": 0, "by_reason": {}})
        _sync.clear()
        _sync.update({"failures": 0, "last_failure_class": None})


def record_cycle(duration_seconds: float, status: str = "success") -> None:
    """Record one autotrader cycle.  ``status`` is success/skipped/exception."""

    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration < 0:
        duration = 0.0
    normalised = str(status or "unknown").strip().lower()
    if normalised not in ("success", "skipped", "exception", "error", "failed"):
        normalised = "unknown"
    with _lock:
        _cycle["runs"] += 1
        _cycle["last_duration_seconds"] = round(duration, 4)
        _cycle["last_status"] = normalised
        _cycle["last_completed_at"] = _utc_iso(time.time())
        _cycle["total_duration_seconds"] = round(
            float(_cycle["total_duration_seconds"]) + duration, 4
        )
        _cycle["max_duration_seconds"] = round(
            max(float(_cycle["max_duration_seconds"]), duration), 4
        )
        if normalised == "success":
            _cycle["successes"] += 1
        elif normalised == "skipped":
            _cycle["skipped"] += 1
        else:
            _cycle["failures"] += 1


def record_broker_request(
    latency_ms: float,
    operation: str = "broker",
    failed: bool = False,
    error: Any = None,
) -> None:
    """Record one broker/driver request, its latency and failure state."""

    try:
        latency = float(latency_ms)
    except (TypeError, ValueError):
        latency = 0.0
    if not math.isfinite(latency) or latency < 0:
        latency = 0.0
    operation_name = _safe_reason(operation)
    as_failure = bool(failed) or error is not None
    with _lock:
        _broker["requests"] += 1
        _broker["last_latency_ms"] = round(latency, 3)
        _broker["total_latency_ms"] = round(
            float(_broker["total_latency_ms"]) + latency, 3
        )
        _broker["max_latency_ms"] = round(
            max(float(_broker["max_latency_ms"]), latency), 3
        )
        _broker["last_operation"] = operation_name
        per_op = _broker["by_operation"].setdefault(
            operation_name, {"requests": 0, "failures": 0}
        )
        per_op["requests"] += 1
        if as_failure:
            _broker["failures"] += 1
            per_op["failures"] += 1
            _broker["last_error_class"] = type(error).__name__ if error is not None else None
            _broker["last_error"] = _safe_text(error)
        else:
            _broker["successes"] += 1


def record_order_reject(reason: Any = "unknown") -> None:
    reason_code = _safe_reason(reason)
    with _lock:
        _order_rejects["total"] += 1
        _bump(_order_rejects["by_reason"], reason_code)


def record_gate_failure(reason: Any = "unknown") -> None:
    reason_code = _safe_reason(reason)
    with _lock:
        _gate_failures["total"] += 1
        _bump(_gate_failures["by_reason"], reason_code)


def record_sync_failure(error: Any = None) -> None:
    with _lock:
        _sync["failures"] += 1
        if error is not None:
            _sync["last_failure_class"] = type(error).__name__
        else:
            _sync["last_failure_class"] = None


def staleness_threshold_seconds(interval_minutes: Optional[Any] = None) -> int:
    """Broker sync is stale after three execution intervals, minimum 30 min."""

    try:
        interval = max(1, int(interval_minutes or 15))
    except (TypeError, ValueError):
        interval = 15
    return max(DEFAULT_SYNC_STALE_AFTER_SECONDS, interval * 60 * 3)


def summarize_broker_sync(
    portfolio: Any = None,
    interval_minutes: Optional[Any] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Read-only broker-sync freshness used by health and metrics.

    The returned ``state`` is one of ``fresh``, ``stale``, ``partial``,
    ``error`` or ``never_synced``.  It never includes the persisted broker
    error text -- only whether one exists.
    """

    threshold = staleness_threshold_seconds(interval_minutes)
    if portfolio is None:
        return {
            "required": False,
            "fresh": False,
            "status": "UNKNOWN",
            "state": "not_required",
            "age_seconds": None,
            "stale_after_seconds": threshold,
            "last_confirmed_at": None,
            "last_attempt_at": None,
            "last_attempt_ok": None,
            "error_present": False,
            "never_synced": True,
        }

    if now is None:
        from django.utils import timezone

        now = timezone.now()

    last_synced = getattr(portfolio, "last_synced_at", None)
    age = None
    if last_synced is not None:
        try:
            age = max(0.0, (now - last_synced).total_seconds())
        except Exception:
            age = None

    status = str(getattr(portfolio, "sync_status", None) or "UNKNOWN").upper()
    never_synced = last_synced is None
    if never_synced:
        state = "never_synced"
    elif status == "PARTIAL":
        state = "partial"
    elif status != "OK" or (age is not None and age > threshold):
        state = "stale"
    else:
        state = "fresh"

    fresh = state == "fresh"
    last_attempt = getattr(portfolio, "last_sync_attempt_at", None)
    return {
        "required": True,
        "fresh": fresh,
        "status": status,
        "state": state,
        "age_seconds": round(age, 1) if age is not None else None,
        "stale_after_seconds": threshold,
        # "Confirmed" means the broker answered with a complete OK sync.
        "last_confirmed_at": (
            last_synced.isoformat()
            if last_synced is not None and status == "OK"
            else None
        ),
        "last_attempt_at": last_attempt.isoformat() if last_attempt else None,
        "last_attempt_ok": getattr(portfolio, "last_sync_attempt_ok", None),
        # Presence only: the raw broker/driver explanation stays server-side.
        "error_present": bool(getattr(portfolio, "broker_sync_error", "")),
        "never_synced": never_synced,
    }


def _snapshot() -> Dict[str, Any]:
    with _lock:
        broker = {
            "requests": int(_broker["requests"]),
            "successes": int(_broker["successes"]),
            "failures": int(_broker["failures"]),
            "failure_rate": (
                round(int(_broker["failures"]) / int(_broker["requests"]), 4)
                if _broker["requests"]
                else 0.0
            ),
            "last_latency_ms": _broker["last_latency_ms"],
            "avg_latency_ms": (
                round(float(_broker["total_latency_ms"]) / int(_broker["requests"]), 3)
                if _broker["requests"]
                else None
            ),
            "max_latency_ms": _broker["max_latency_ms"],
            "last_operation": _broker["last_operation"],
            "last_error_class": _broker["last_error_class"],
            "last_error": _broker["last_error"],
            "by_operation": {
                name: dict(values)
                for name, values in sorted(_broker["by_operation"].items())
            },
        }
        cycle = {
            "runs": int(_cycle["runs"]),
            "successes": int(_cycle["successes"]),
            "failures": int(_cycle["failures"]),
            "skipped": int(_cycle["skipped"]),
            "last_duration_seconds": _cycle["last_duration_seconds"],
            "avg_duration_seconds": (
                round(
                    float(_cycle["total_duration_seconds"]) / int(_cycle["runs"]), 4
                )
                if _cycle["runs"]
                else None
            ),
            "max_duration_seconds": _cycle["max_duration_seconds"],
            "last_status": _cycle["last_status"],
            "last_completed_at": _cycle["last_completed_at"],
        }
        order_rejects = {
            "total": int(_order_rejects["total"]),
            "by_reason": dict(sorted(_order_rejects["by_reason"].items())),
        }
        gate_failures = {
            "total": int(_gate_failures["total"]),
            "by_reason": dict(sorted(_gate_failures["by_reason"].items())),
        }
        sync_failures = {
            "failures": int(_sync["failures"]),
            "last_failure_class": _sync["last_failure_class"],
        }
    return {
        "cycle": cycle,
        "broker": broker,
        "order_rejects": order_rejects,
        "gate_failures": gate_failures,
        "sync_failures": sync_failures,
    }


def build_metrics_payload(
    portfolio: Any = None,
    interval_minutes: Optional[Any] = None,
) -> Dict[str, Any]:
    """Render the current metrics snapshot without mutating or querying writers."""

    if portfolio is None:
        try:
            from portfolio.models import Portfolio

            portfolio = Portfolio.objects.filter(is_active=True).first()
        except Exception:
            portfolio = None
    elif getattr(portfolio, "pk", None):
        # Build from the persisted timestamps even when a caller holds an
        # older instance (e.g. a test or a long-lived daemon object).  This is
        # still a read: no fields are written back.
        try:
            portfolio.refresh_from_db(
                fields=[
                    "last_synced_at",
                    "sync_status",
                    "last_sync_attempt_at",
                    "last_sync_attempt_ok",
                    "broker_sync_error",
                ]
            )
        except Exception:
            pass

    if interval_minutes is None:
        try:
            from trading.models import SystemSettings

            # ``get_settings`` may create the singleton on a fresh database;
            # diagnostics must stay read-only, so read the row if present.
            settings_obj = SystemSettings.objects.first()
            interval_minutes = getattr(
                settings_obj, "execution_interval_minutes", None
            )
            if portfolio is None and settings_obj is not None:
                portfolio = getattr(settings_obj, "target_portfolio", None)
        except Exception:
            interval_minutes = None

    snapshot = _snapshot()
    sync_failures = snapshot.pop("sync_failures")
    sync = summarize_broker_sync(portfolio, interval_minutes=interval_minutes)
    sync["failures"] = sync_failures["failures"]
    sync["last_failure_class"] = sync_failures["last_failure_class"]
    return {
        "success": True,
        "read_only": True,
        "source": "process-local",
        "generated_at": _utc_iso(time.time()),
        "cycle": snapshot["cycle"],
        "broker": snapshot["broker"],
        "order_rejects": snapshot["order_rejects"],
        "gate_failures": snapshot["gate_failures"],
        "sync": sync,
        "redaction": {
            "applied": True,
            "raw_error_text_exposed": False,
            "replacement": REDACTED,
        },
        "notes": [
            "GET only; no orders are placed, cancelled or modified.",
            "Broker and driver error text is redacted before storage/rendering.",
        ],
    }


def measured_cycle(func: Callable[..., Dict[str, Any]]) -> Callable[..., Dict[str, Any]]:
    """Decorator recording wall-clock duration for one ``run_cycle`` call."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        started = time.perf_counter()
        status = "exception"
        try:
            result = func(*args, **kwargs)
            if isinstance(result, dict):
                status = "success" if result.get("success") else "skipped"
            else:
                status = "success"
            return result
        finally:
            record_cycle(time.perf_counter() - started, status=status)

    return wrapper


__all__ = [
    "DEFAULT_SYNC_STALE_AFTER_SECONDS",
    "build_metrics_payload",
    "measured_cycle",
    "record_broker_request",
    "record_cycle",
    "record_gate_failure",
    "record_order_reject",
    "record_sync_failure",
    "reset_metrics",
    "staleness_threshold_seconds",
    "summarize_broker_sync",
]
