"""E12 — the scheduled digest: what happened, what is next, what broke.

One email per day (or week) with the four things an operator actually reads:
equity and P&L, the fills, the V8 vs V9 paper comparison, the next rebalance
date, and the errors logged in the window.  The same payload renders to plain
text and to HTML, and the ``/digest/`` page shows the exact preview.

Delivery is idempotent per slot: a ``DigestDelivery`` row with ``status=SENT``
for ``(period, window_end)`` blocks a second send, so a daemon restart or a
second tick never mails the same digest twice.  Quiet hours defer a due digest
until the window closes instead of dropping it.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from django.core.mail import send_mail
from django.db import IntegrityError
from django.db.models import Q
from django.utils import timezone

from trading.services.market_calendar import to_eastern_time

logger = logging.getLogger(__name__)

PERIOD_DAILY = "daily"
PERIOD_WEEKLY = "weekly"
PERIOD_TEST = "test"
PERIODS = (PERIOD_DAILY, PERIOD_WEEKLY, PERIOD_TEST)

#: Hours of history each period covers.
WINDOW_HOURS = {PERIOD_DAILY: 24, PERIOD_WEEKLY: 168, PERIOD_TEST: 24}

#: How often the background worker checks whether a digest is due.
DIGEST_CHECK_SECONDS = 300.0

#: Rows shown per section before the digest says "and N more".
MAX_FILL_ROWS = 20
MAX_ERROR_ROWS = 5


# ---------------------------------------------------------------------------
# Schedule arithmetic (all in US Eastern wall time)
# ---------------------------------------------------------------------------


def _local(now: datetime) -> datetime:
    return to_eastern_time(now)


def quiet_hours_active(now: datetime, config) -> bool:
    """True while the configured quiet window is open (ET wall clock).

    ``start == end`` means no quiet window.  A window that wraps midnight
    (22 -> 7, the default) is handled: the hour is inside when it is at or
    after ``start`` or before ``end``.
    """
    start = int(getattr(config, "digest_quiet_start_hour", 22)) % 24
    end = int(getattr(config, "digest_quiet_end_hour", 7)) % 24
    if start == end:
        return False
    hour = _local(now).hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def slot_for(now: datetime, config) -> datetime:
    """The most recent scheduled slot at or before ``now`` (UTC)."""
    local = _local(now)
    hour = int(getattr(config, "digest_hour_et", 8)) % 24
    if str(getattr(config, "digest_frequency", PERIOD_DAILY)) == PERIOD_WEEKLY:
        weekday = int(getattr(config, "digest_weekday", 0)) % 7
        days_back = (local.weekday() - weekday) % 7
        candidate = (local - timedelta(days=days_back)).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        if candidate > local:
            candidate -= timedelta(days=7)
    else:
        candidate = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate > local:
            candidate -= timedelta(days=1)
    return candidate.astimezone(dt_timezone.utc)


def next_slot(now: datetime, config) -> datetime:
    """The next scheduled slot strictly after ``now`` (UTC)."""
    local = _local(now)
    hour = int(getattr(config, "digest_hour_et", 8)) % 24
    if str(getattr(config, "digest_frequency", PERIOD_DAILY)) == PERIOD_WEEKLY:
        weekday = int(getattr(config, "digest_weekday", 0)) % 7
        days_ahead = (weekday - local.weekday()) % 7
        candidate = (local + timedelta(days=days_ahead)).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        if candidate <= local:
            candidate += timedelta(days=7)
    else:
        candidate = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate <= local:
            candidate += timedelta(days=1)
    return candidate.astimezone(dt_timezone.utc)


def digest_due(now: Optional[datetime] = None, config=None) -> bool:
    """Is a scheduled digest owed right now?"""
    from trading.models import DigestDelivery, SystemSettings

    now = now or timezone.now()
    config = config or SystemSettings.get_settings()
    if not getattr(config, "digest_enabled", False):
        return False
    if quiet_hours_active(now, config):
        return False
    period = str(getattr(config, "digest_frequency", PERIOD_DAILY))
    slot = slot_for(now, config)
    return not DigestDelivery.objects.filter(
        period=period, window_end=slot, status="SENT"
    ).exists()


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------


def _money(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"${value:,.2f}"


def _signed_money(value: Optional[float]) -> str:
    if value is None:
        return "—"
    sign = "+" if value >= 0 else "−"
    return f"{sign}${abs(value):,.2f}"


def _signed_pct(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def _equity_change(portfolio, start: datetime, end: datetime) -> Optional[Dict[str, Any]]:
    """Latest equity and the change since the window opened.

    ``EquitySnapshot`` is the broker-truth series.  The baseline is the last
    snapshot at or before ``start``; when the window has no earlier point the
    first snapshot inside it is used, and when there is only one point the
    change is reported as unknown rather than zero.
    """
    from portfolio.models import EquitySnapshot

    if portfolio is None:
        return None
    snaps = EquitySnapshot.objects.filter(portfolio=portfolio, timestamp__lte=end)
    latest = (
        snaps.order_by("-timestamp")
        .values_list("timestamp", "total_equity")
        .first()
    )
    if latest is None:
        return None
    as_of, equity = latest
    base = (
        snaps.filter(timestamp__lte=start)
        .order_by("-timestamp")
        .values_list("total_equity", flat=True)
        .first()
    )
    if base is None:
        base = (
            snaps.filter(timestamp__gt=start)
            .order_by("timestamp")
            .values_list("total_equity", flat=True)
            .first()
        )
    equity_f = float(equity)
    base_f = float(base) if base is not None else None
    change = None
    pct = None
    if base_f is not None and base_f > 0 and base_f != equity_f:
        change = equity_f - base_f
        pct = change / base_f * 100.0
    return {
        "book": portfolio.name,
        "equity": equity_f,
        "as_of": as_of,
        "base": base_f,
        "change": change,
        "pct": pct,
    }


def _fills(start: datetime, end: datetime) -> Dict[str, Any]:
    from portfolio.models import Trade

    qs = (
        Trade.objects.filter(status="FILLED")
        .filter(
            Q(filled_at__gte=start, filled_at__lte=end)
            | Q(filled_at__isnull=True, created_at__gte=start, created_at__lte=end)
        )
        .select_related("stock", "portfolio")
        .order_by("-filled_at", "-created_at")
    )
    count = qs.count()
    rows: List[Dict[str, Any]] = []
    for trade in qs[:MAX_FILL_ROWS]:
        qty = float(trade.filled_quantity or trade.quantity or 0)
        price = float(trade.filled_price or trade.price or 0)
        rows.append(
            {
                "time": trade.filled_at or trade.created_at,
                "ticker": trade.stock.ticker if trade.stock_id else "—",
                "side": trade.trade_type,
                "qty": qty,
                "price": price,
                "value": qty * price,
                "source": trade.source,
                "book": trade.portfolio.name if trade.portfolio_id else "—",
            }
        )
    return {"count": count, "rows": rows}


def _v8_v9(settings_obj, start: datetime, end: datetime) -> Dict[str, Any]:
    """The live paper comparison: V8's book against the V9 paper book."""
    from trading.services import v9_compare

    v8 = _equity_change(settings_obj.target_portfolio, start, end)
    v9_book = settings_obj.v9_portfolio if settings_obj.v9_enabled else None
    v9 = _equity_change(v9_book, start, end) if v9_book is not None else None
    forward: Dict[str, Any] = {"started": False, "sessions": 0, "decision_sessions": 252}
    try:
        gate = v9_compare.forward_gate(settings_obj)
        forward = {
            "started": gate["started"],
            "sessions": gate["sessions"],
            "decision_sessions": gate["decision_sessions"],
            "stage": gate["stage"],
        }
    except Exception:  # a missing price table must not break the digest
        logger.debug("[Digest] forward gate unavailable", exc_info=True)
    return {
        "v8": {
            "book": v8["book"] if v8 else None,
            "pct": v8["pct"] if v8 else None,
            "change": v8["change"] if v8 else None,
            "cagr": v9_compare.V8_HEADLINE["cagr"],
            "sharpe": v9_compare.V8_HEADLINE["sharpe"],
        },
        "v9": (
            {
                "book": v9["book"],
                "pct": v9["pct"],
                "change": v9["change"],
                "cagr": v9_compare.V9_HEADLINE["cagr"],
                "sharpe": v9_compare.V9_HEADLINE["sharpe"],
            }
            if v9
            else None
        ),
        "v9_enabled": bool(settings_obj.v9_enabled),
        "v9_book": v9_book.name if v9_book is not None else None,
        "forward": forward,
    }


def _next_rebalance() -> Dict[str, Any]:
    try:
        from trading.services.market_regime import get_display_regime

        regime = get_display_regime()
        return {
            "date": regime.get("next_rebalance"),
            "sessions": regime.get("sessions_to_rebalance"),
        }
    except Exception:
        logger.debug("[Digest] next rebalance unavailable", exc_info=True)
        return {"date": None, "sessions": None}


def _errors(start: datetime, end: datetime) -> Dict[str, Any]:
    from trading.models import AutomationLog

    qs = AutomationLog.objects.filter(
        timestamp__gte=start, timestamp__lte=end, status="ERROR"
    )
    count = qs.count()
    rows = [
        {
            "time": row.timestamp,
            "action": row.action,
            "details": (row.redacted_details or "")[:200],
        }
        for row in qs.order_by("-timestamp")[:MAX_ERROR_ROWS]
    ]
    return {"count": count, "rows": rows}


def build_digest(period: str = PERIOD_DAILY, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Everything the digest says, as data — the text and HTML render from this."""
    from trading.models import SystemSettings

    now = now or timezone.now()
    period = period if period in PERIODS else PERIOD_DAILY
    hours = WINDOW_HOURS.get(period, 24)
    start = now - timedelta(hours=hours)
    settings_obj = SystemSettings.get_settings()

    v8_book = settings_obj.target_portfolio
    v9_book = settings_obj.v9_portfolio if settings_obj.v9_enabled else None
    return {
        "period": period,
        "generated_at": now,
        "window_start": start,
        "window_end": now,
        "window_hours": hours,
        "v8_equity": _equity_change(v8_book, start, now),
        "v9_equity": _equity_change(v9_book, start, now) if v9_book is not None else None,
        "fills": _fills(start, now),
        "v8_v9": _v8_v9(settings_obj, start, now),
        "next_rebalance": _next_rebalance(),
        "errors": _errors(start, now),
        "state": {
            "auto_trading": bool(settings_obj.auto_trading_enabled),
            "kill_switch": bool(settings_obj.kill_switch_active),
            "circuit_breaker": bool(settings_obj.circuit_breaker_triggered),
            "strategy": settings_obj.strategy,
        },
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _et(dt: Optional[datetime], fmt: str = "%Y-%m-%d %H:%M") -> str:
    if dt is None:
        return "—"
    local = to_eastern_time(dt)
    return f"{local.strftime(fmt)} {local.tzname() or 'ET'}"


def subject_for(payload: Dict[str, Any]) -> str:
    period = payload["period"]
    label = {"daily": "daily digest", "weekly": "weekly digest", "test": "test digest"}.get(
        period, "digest"
    )
    day = to_eastern_time(payload["generated_at"]).strftime("%Y-%m-%d")
    return f"Instrument — {label} · {day}"


def render_text(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(subject_for(payload))
    lines.append(_et(payload["generated_at"], "%Y-%m-%d %H:%M"))
    lines.append("")

    lines.append("EQUITY & P&L")
    for label, block in (("V8 book", payload["v8_equity"]), ("V9 paper", payload["v9_equity"])):
        if not block:
            lines.append(f"  {label:<10} no equity snapshot in the window")
            continue
        lines.append(
            f"  {label:<10} {block['book']}: {_money(block['equity'])}  "
            f"{_signed_pct(block['pct'])}  ({_signed_money(block['change'])})  "
            f"over {payload['window_hours']}h"
        )
    lines.append("")

    fills = payload["fills"]
    lines.append(f"FILLS — {fills['count']} in the last {payload['window_hours']}h")
    if not fills["rows"]:
        lines.append("  none")
    for row in fills["rows"]:
        lines.append(
            f"  {_et(row['time'], '%Y-%m-%d %H:%M')}  {row['side']:<4} {row['ticker']:<6} "
            f"{row['qty']:g} @ {row['price']:,.2f} = {_money(row['value'])}  "
            f"({row['source']} · {row['book']})"
        )
    if fills["count"] > len(fills["rows"]):
        lines.append(f"  … and {fills['count'] - len(fills['rows'])} more")
    lines.append("")

    cmp_ = payload["v8_v9"]
    lines.append("V8 vs V9 (paper)")
    v8 = cmp_["v8"]
    lines.append(
        f"  V8 live   {_signed_pct(v8['pct'])} over {payload['window_hours']}h · "
        f"published {v8['cagr']:.2f}% CAGR / {v8['sharpe']:.3f} Sharpe"
    )
    if cmp_["v9"]:
        v9 = cmp_["v9"]
        lines.append(
            f"  V9 paper  {_signed_pct(v9['pct'])} over {payload['window_hours']}h · "
            f"published {v9['cagr']:.2f}% CAGR / {v9['sharpe']:.3f} Sharpe"
        )
    else:
        lines.append("  V9 paper  not running (flag off or no isolated paper book)")
    fwd = cmp_["forward"]
    if fwd.get("started"):
        lines.append(
            f"  V9 flag {'on' if cmp_['v9_enabled'] else 'off'} · forward test "
            f"{fwd['sessions']} / {fwd['decision_sessions']} sessions"
        )
    else:
        lines.append(f"  V9 flag {'on' if cmp_['v9_enabled'] else 'off'} · forward test not started")
    lines.append("")

    nxt = payload["next_rebalance"]
    lines.append("NEXT REBALANCE")
    if nxt["date"]:
        sessions = nxt["sessions"]
        when = f"{nxt['date']} ({sessions} session{'s' if sessions != 1 else ''})"
        lines.append(f"  {when} — decision date; executed the next open")
    else:
        lines.append("  unknown (no fresh panel)")
    lines.append("")

    errors = payload["errors"]
    lines.append(f"ERRORS — {errors['count']} in the last {payload['window_hours']}h")
    if not errors["rows"]:
        lines.append("  none")
    for row in errors["rows"]:
        lines.append(f"  {_et(row['time'], '%Y-%m-%d %H:%M')}  {row['action']}  {row['details']}")
    if errors["count"] > len(errors["rows"]):
        lines.append(f"  … and {errors['count'] - len(errors['rows'])} more")
    lines.append("")

    state = payload["state"]
    lines.append(
        f"STATE  auto-trading {'on' if state['auto_trading'] else 'off'} · "
        f"kill switch {'ENGAGED' if state['kill_switch'] else 'clear'} · "
        f"circuit breaker {'TRIPPED' if state['circuit_breaker'] else 'clear'}"
    )
    return "\n".join(lines) + "\n"


def _esc(value: Any) -> str:
    from django.utils.html import escape

    return escape(str(value))


def render_html(payload: Dict[str, Any]) -> str:
    """A plain, inline-styled HTML body — no external assets, no tracking."""
    rows: List[str] = []

    def h(text: str) -> None:
        rows.append(
            f'<h2 style="font:600 13px/1.4 -apple-system,Segoe UI,Arial,sans-serif;'
            f'letter-spacing:.06em;text-transform:uppercase;color:#6b7280;margin:22px 0 6px">{_esc(text)}</h2>'
        )

    def p(text: str) -> None:
        rows.append(
            f'<p style="font:14px/1.5 -apple-system,Segoe UI,Arial,sans-serif;'
            f'color:#111827;margin:4px 0">{text}</p>'
        )

    h("Equity & P&L")
    for label, block in (("V8 book", payload["v8_equity"]), ("V9 paper", payload["v9_equity"])):
        if not block:
            p(f"{_esc(label)}: no equity snapshot in the window")
            continue
        p(
            f"<b>{_esc(label)}</b> · {_esc(block['book'])} · "
            f"{_esc(_money(block['equity']))} · {_esc(_signed_pct(block['pct']))} "
            f"({_esc(_signed_money(block['change']))}) over {payload['window_hours']}h"
        )

    fills = payload["fills"]
    h(f"Fills — {fills['count']} in the last {payload['window_hours']}h")
    if not fills["rows"]:
        p("none")
    else:
        cells = "".join(
            "<tr>"
            f'<td style="padding:3px 8px 3px 0;font:13px/1.4 monospace">{_esc(_et(r["time"], "%Y-%m-%d %H:%M"))}</td>'
            f'<td style="padding:3px 8px 3px 0;font:13px/1.4 monospace">{_esc(r["side"])}</td>'
            f'<td style="padding:3px 8px 3px 0;font:13px/1.4 monospace">{_esc(r["ticker"])}</td>'
            f'<td style="padding:3px 8px 3px 0;font:13px/1.4 monospace">{r["qty"]:g} @ {r["price"]:,.2f}</td>'
            f'<td style="padding:3px 8px 3px 0;font:13px/1.4 monospace">{_esc(_money(r["value"]))}</td>'
            f'<td style="padding:3px 0;font:13px/1.4 monospace;color:#6b7280">{_esc(r["source"])} · {_esc(r["book"])}</td>'
            "</tr>"
            for r in fills["rows"]
        )
        rows.append(f'<table style="border-collapse:collapse">{cells}</table>')
        if fills["count"] > len(fills["rows"]):
            p(f"… and {fills['count'] - len(fills['rows'])} more")

    cmp_ = payload["v8_v9"]
    h("V8 vs V9 (paper)")
    v8 = cmp_["v8"]
    p(
        f"<b>V8 live</b> {_esc(_signed_pct(v8['pct']))} over {payload['window_hours']}h · "
        f"published {v8['cagr']:.2f}% CAGR / {v8['sharpe']:.3f} Sharpe"
    )
    if cmp_["v9"]:
        v9 = cmp_["v9"]
        p(
            f"<b>V9 paper</b> {_esc(_signed_pct(v9['pct']))} over {payload['window_hours']}h · "
            f"published {v9['cagr']:.2f}% CAGR / {v9['sharpe']:.3f} Sharpe"
        )
    else:
        p("V9 paper: not running (flag off or no isolated paper book)")
    fwd = cmp_["forward"]
    if fwd.get("started"):
        p(
            f"V9 flag {'on' if cmp_['v9_enabled'] else 'off'} · forward test "
            f"{fwd['sessions']} / {fwd['decision_sessions']} sessions"
        )
    else:
        p(f"V9 flag {'on' if cmp_['v9_enabled'] else 'off'} · forward test not started")

    nxt = payload["next_rebalance"]
    h("Next rebalance")
    if nxt["date"]:
        sessions = nxt["sessions"]
        p(
            f"{_esc(nxt['date'])} ({sessions} session{'s' if sessions != 1 else ''}) — "
            "decision date; executed the next open"
        )
    else:
        p("unknown (no fresh panel)")

    errors = payload["errors"]
    h(f"Errors — {errors['count']} in the last {payload['window_hours']}h")
    if not errors["rows"]:
        p("none")
    for row in errors["rows"]:
        p(
            f"{_esc(_et(row['time'], '%Y-%m-%d %H:%M'))} · {_esc(row['action'])} · "
            f"{_esc(row['details'])}"
        )
    if errors["count"] > len(errors["rows"]):
        p(f"… and {errors['count'] - len(errors['rows'])} more")

    state = payload["state"]
    h("State")
    p(
        f"auto-trading {'on' if state['auto_trading'] else 'off'} · "
        f"kill switch {'ENGAGED' if state['kill_switch'] else 'clear'} · "
        f"circuit breaker {'TRIPPED' if state['circuit_breaker'] else 'clear'}"
    )

    return (
        '<div style="max-width:640px;margin:0 auto;padding:16px;background:#ffffff">'
        f'<div style="font:600 16px/1.3 -apple-system,Segoe UI,Arial,sans-serif;color:#111827">'
        f"{_esc(subject_for(payload))}</div>"
        f'<div style="font:13px/1.4 -apple-system,Segoe UI,Arial,sans-serif;color:#6b7280">'
        f"{_esc(_et(payload['generated_at'], '%Y-%m-%d %H:%M'))}</div>"
        + "".join(rows)
        + "</div>"
    )


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------


def default_recipient() -> str:
    """The configured digest recipient, else the first superuser's email."""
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


def send_digest(
    period: str = PERIOD_DAILY,
    now: Optional[datetime] = None,
    *,
    force: bool = False,
    dry_run: bool = False,
    recipient: Optional[str] = None,
) -> Dict[str, Any]:
    """Build, render and mail one digest; record the attempt.

    Returns a dict with ``status`` in ``sent`` / ``dry_run`` / ``skipped`` /
    ``failed``.  A scheduled period is skipped when it is not due (disabled,
    quiet hours, or a SENT row already exists for the slot) unless ``force``.
    """
    from trading.models import DigestDelivery, SystemSettings

    now = now or timezone.now()
    period = period if period in PERIODS else PERIOD_DAILY
    config = SystemSettings.get_settings()

    if period != PERIOD_TEST and not force:
        if not config.digest_enabled:
            return {"status": "skipped", "reason": "disabled", "period": period}
        if quiet_hours_active(now, config):
            return {"status": "skipped", "reason": "quiet_hours", "period": period}

    slot = now if period == PERIOD_TEST else slot_for(now, config)
    already = DigestDelivery.objects.filter(
        period=period, window_end=slot, status="SENT"
    ).exists()
    if already and not force:
        return {"status": "skipped", "reason": "already_sent", "period": period, "slot": slot}
    if already and force:
        # A forced re-send is its own delivery row, not the slot's.
        slot = now

    payload = build_digest(period, now=now)
    subject = subject_for(payload)
    text = render_text(payload)
    html = render_html(payload)
    to = (recipient or default_recipient() or "").strip()

    if dry_run:
        return {
            "status": "dry_run",
            "period": period,
            "subject": subject,
            "text": text,
            "html": html,
            "recipient": to,
            "payload": payload,
        }

    if not to:
        DigestDelivery.objects.create(
            period=period,
            window_end=slot,
            recipient="",
            status="SKIPPED",
            subject=subject,
            detail="no recipient configured",
        )
        return {"status": "skipped", "reason": "no_recipient", "period": period}

    from django.core.cache import cache
    lock_key = f"digest-send:{period}:{slot.isoformat()}"
    if not force and not cache.add(lock_key, "1", timeout=300):
        return {"status": "skipped", "reason": "already_sending", "period": period, "slot": slot}
    if force:
        # Still take a short lock to avoid duplicate forced sends from double-clicks.
        if not cache.add(lock_key, "1", timeout=60):
            return {"status": "skipped", "reason": "already_sending", "period": period, "slot": slot}
    try:
        # Re-check inside the lock window.
        if not force and DigestDelivery.objects.filter(period=period, window_end=slot, status="SENT").exists():
            return {"status": "skipped", "reason": "already_sent", "period": period, "slot": slot}
        sent = send_mail(subject, text, None, [to], html_message=html, fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - a mail failure must not kill the daemon
        logger.warning("[Digest] send failed: %s", exc)
        cache.delete(lock_key)
        DigestDelivery.objects.create(
            period=period,
            window_end=slot,
            recipient=to,
            status="FAILED",
            subject=subject,
            detail=str(exc)[:500],
        )
        return {"status": "failed", "period": period, "error": str(exc), "recipient": to}

    try:
        DigestDelivery.objects.create(
            period=period,
            window_end=slot,
            recipient=to,
            status="SENT",
            subject=subject,
            detail=f"{sent} message(s)",
        )
    except IntegrityError:
        # Another tick won the race for this slot; the mail went out once.
        return {"status": "skipped", "reason": "already_sent", "period": period, "slot": slot}
    return {
        "status": "sent",
        "period": period,
        "subject": subject,
        "recipient": to,
        "slot": slot,
        "text": text,
    }


def tick(now: Optional[datetime] = None) -> Dict[str, Any]:
    """One scheduler pass: send the scheduled digest if it is due."""
    from trading.models import SystemSettings

    config = SystemSettings.get_settings()
    if not digest_due(now, config):
        return {"status": "not_due"}
    return send_digest(str(config.digest_frequency), now=now)


# ---------------------------------------------------------------------------
# Background worker (started by run_autotrader, like the backup thread)
# ---------------------------------------------------------------------------

_DIGEST_THREAD: Optional[threading.Thread] = None
_DIGEST_STOP = threading.Event()
_DIGEST_STARTED_LOCK = threading.Lock()


def start_digest_thread(interval_seconds: float = DIGEST_CHECK_SECONDS) -> threading.Thread:
    """Background worker that mails the digest when its slot comes round."""
    global _DIGEST_THREAD
    with _DIGEST_STARTED_LOCK:
        if _DIGEST_THREAD is not None and _DIGEST_THREAD.is_alive():
            return _DIGEST_THREAD
        _DIGEST_STOP.clear()

        def _worker():
            while not _DIGEST_STOP.is_set():
                try:
                    result = tick()
                    if result.get("status") not in (None, "not_due"):
                        logger.info("[Digest] %s", result.get("status"))
                except Exception as exc:  # noqa: BLE001 - must not kill the daemon
                    logger.debug("[Digest] background note: %s", exc)
                if _DIGEST_STOP.wait(max(0.05, float(interval_seconds))):
                    break

        thread = threading.Thread(target=_worker, daemon=True, name="DigestThread")
        thread.start()
        _DIGEST_THREAD = thread
        logger.info("[Digest] digest worker started.")
        return thread


def stop_digest_thread(timeout: float = 2.0) -> None:
    global _DIGEST_THREAD
    with _DIGEST_STARTED_LOCK:
        _DIGEST_STOP.set()
        if _DIGEST_THREAD is not None and _DIGEST_THREAD.is_alive():
            _DIGEST_THREAD.join(timeout=timeout)
        _DIGEST_THREAD = None


__all__ = [
    "DIGEST_CHECK_SECONDS",
    "PERIODS",
    "PERIOD_DAILY",
    "PERIOD_TEST",
    "PERIOD_WEEKLY",
    "WINDOW_HOURS",
    "build_digest",
    "default_recipient",
    "digest_due",
    "next_slot",
    "quiet_hours_active",
    "render_html",
    "render_text",
    "send_digest",
    "slot_for",
    "start_digest_thread",
    "stop_digest_thread",
    "subject_for",
    "tick",
]
