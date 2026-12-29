"""Django-backed views for the Instrument v12 UI, mounted at the site root.

Every page here renders real ORM state.  There is no mock data anywhere in this
module: an empty database renders an empty state, never an invented balance.
The design (``v12.css`` / ``v12.js``) is unchanged from the approved mockups in
``docs/ui-revamp/``; only the data source moved from hardcoded HTML to the
database.

Layout of the module:

* ``_shell()``      — the chrome every page shares (rail, topbar, statusbar).
* ``_money/_pct``   — the formatters the templates use.
* one view per page — ``desk``, ``accounts``, ``account``, ``signals``,
  ``universe``, ``how``, ``simulator``, ``settings``.
* ``prefs``         — persists the theme / ELI5 / developer switches in the
  session so the server can render the right attributes on first paint.
"""

from __future__ import annotations

import csv
import json
import math
import re
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlencode

from django.contrib.auth.decorators import login_not_required, login_required
from django.core.paginator import Paginator
from django.db.models import Count, Max, OuterRef, Subquery, Sum
from django.http import Http404, HttpResponse, HttpResponseNotFound, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.conf import settings as django_settings

from portfolio.models import (
    MAX_PAPER_CASH,
    EquitySnapshot,
    PerformanceMetric,
    Portfolio,
    Position,
    Trade,
    trim_portfolio_name,
    unique_portfolio_name,
)
from trading.dev_tools import (
    DEV_TOOLS,
    DEV_TOOL_KEYS,
    as_bool,
    dev_mode_on,
    dev_tool_enabled,
    dev_tool_prefs,
)
from trading.services.live_mode import LIVE_CONFIRM_PHRASE
from trading.models import (
    AutomationLog,
    MomentumScore,
    PriceData,
    SimulationRun,
    Stock,
    SystemSettings,
    TradingSignal,
)
from trading.services.active_account import (
    SESSION_KEY as ACTIVE_ACCOUNT_SESSION_KEY,
    clear_active_account,
    get_active_account,
    owned_portfolios,
    require_owned,
    set_active_account,
)
from trading.services.market_calendar import EASTERN_TZ, format_et, to_eastern_time

# ---------------------------------------------------------------------------
# formatting helpers
# ---------------------------------------------------------------------------

STRATEGY_LABELS = {
    # V10.1 was retired on 2026-12-25.  V8 is the production engine; V9 is
    # the paper candidate behind the v9_enabled flag.
    "v8": "V8",
    "v9": "V9",
}

REGIME_LABELS = {
    "CALM": "Calm",
    "ELEVATED": "Elevated",
    "CHOPPY": "Choppy",
    "RISK_OFF": "Risk off",
    "RISK_ON": "Risk on",
    "DIP": "Dip",
    "DATA_PENDING": "Data pending",
}


def _dec(value, default="0") -> Decimal:
    """Coerce anything numeric-ish to Decimal without raising.

    ``Decimal`` accepts ``NaN`` and ``Infinity``; those are not numbers a
    template or a money column can use, so they fall back to ``default``.
    """
    if value is None:
        return Decimal(default)
    if isinstance(value, Decimal):
        return value if value.is_finite() else Decimal(default)
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)
    return parsed if parsed.is_finite() else Decimal(default)


def _num(value):
    """A finite float, or ``None`` when the value is missing or unusable."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def money(value, dp: int = 2) -> str:
    """``$104,382.19`` — the only money format the UI uses."""
    v = _dec(value)
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.{dp}f}"


def money_compact(value) -> str:
    """``$104,382`` — for tight cells where cents are noise."""
    return money(value, 0)


def pct(value, dp: int = 2, signed: bool = True) -> str:
    """``+6.40%`` / ``−1.80%``.  Uses a real minus sign, not a hyphen."""
    v = _dec(value)
    body = f"{abs(v):.{dp}f}%"
    if v < 0:
        return "\u2212" + body
    return ("+" + body) if signed else body


def qty(value) -> str:
    """Share counts: whole numbers stay whole, fractions keep 4dp."""
    v = _dec(value)
    if v == v.to_integral_value():
        return f"{int(v):,}"
    return f"{v:,.4f}".rstrip("0").rstrip(".")


def _relative_time(dt, now=None) -> str:
    """``2 days ago`` / ``in 3 hours`` / ``just now`` for a stored datetime.

    The account page prints the absolute Eastern stamp next to this, so the
    reader gets both the wall-clock time and how long ago it was without
    doing the arithmetic.
    """
    if not dt:
        return ""
    now = now or timezone.now()
    seconds = (now - dt).total_seconds()
    future = seconds < 0
    seconds = abs(seconds)
    if seconds < 60:
        return "just now"
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            n = int(seconds // size)
            label = f"{n} {unit}{'' if n == 1 else 's'}"
            return f"in {label}" if future else f"{label} ago"
    return "just now"


def initials(name: str) -> str:
    """``Core`` -> ``C``; ``Momentum Book`` -> ``MB`` (max 2 chars)."""
    parts = [p for p in (name or "").replace("-", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][:1] + parts[1][:1]).upper()


# ---------------------------------------------------------------------------
# activity feed wording
# ---------------------------------------------------------------------------

# The security audit writes ``<event>: key=value key=value`` into
# AutomationLog.details (trading.auth_views._audit_security_event).  The desk
# feed is read by a person, not grepped, so the event key becomes a label and
# the counters become phrases.  The hashed address stays in the audit log.
ACTIVITY_EVENT_LABELS = {
    "login_lockout": "Login lockout",
    "login_failed": "Failed sign-in",
}
ACTIVITY_DETAIL_SKIP = frozenset({"hashed_address"})
ACTIVITY_DETAIL_MAX = 160


def _humanize_activity_details(details: str) -> str:
    """``login_lockout: hashed_address=ab12 account_attempts=5`` becomes
    ``Login lockout \u00b7 5 account attempts``.

    Only the ``event: key=value ...`` shape is rewritten; every other detail
    line is free text (broker errors, cycle summaries) and passes through
    untouched.
    """
    text = (details or "").strip()
    if not text:
        return ""
    head, sep, rest = text.partition(": ")
    if not sep or " " in head or "=" in head:
        return text
    label = ACTIVITY_EVENT_LABELS.get(head) or head.replace("_", " ").capitalize()
    parts = [label]
    for token in rest.split():
        key, eq, value = token.partition("=")
        if not eq or not key:
            return text
        if key in ACTIVITY_DETAIL_SKIP:
            continue
        words = key.replace("_", " ")
        if words.endswith("attempts") and value.isdigit() and int(value) == 1:
            words = words[:-1]
        parts.append(f"{value} {words}")
    return " \u00b7 ".join(parts)


def _activity_event_and_detail(action: str, details: str) -> tuple[str, str]:
    """Split one feed row into ``(event, detail)``.

    AUTH_SECURITY rows carry ``<event>: key=value ...`` in ``details``; the
    event key is the real headline, so it replaces the generic action label
    ("Authentication Security Event") in the feed's event column.
    """
    text = (details or "").strip()
    head, sep, _rest = text.partition(": ")
    if sep and " " not in head and "=" not in head and head in ACTIVITY_EVENT_LABELS:
        label = ACTIVITY_EVENT_LABELS[head]
        full = _humanize_activity_details(text)
        return label, full[len(label) :].lstrip(" \u00b7")
    return action or "\u2014", _humanize_activity_details(text)


def _strategy_label(strategy: str) -> str:
    return STRATEGY_LABELS.get((strategy or "").lower(), (strategy or "—").upper())


def _regime_label(status: str) -> str:
    return REGIME_LABELS.get((status or "").upper(), (status or "—").replace("_", " ").title())


# ---------------------------------------------------------------------------
# shell context
# ---------------------------------------------------------------------------

NAV_KEYS = ("desk", "signals", "universe", "how", "simulator")


def _hhmm(minute: int) -> str:
    """A minute-of-day as ``HH:MM``."""
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _market_clock() -> dict:
    """The topbar clock: session state, ET time, and the next deadline.

    The topbar names the deadline its countdown is heading to, so the label
    and the number always agree: ``Open 09:30 ET · 1h 15m`` before the bell,
    ``Close 16:00 ET · 5h 30m`` during the session, ``Evaluation 16:05 ET``
    for the five minutes after the close, then ``Next open 09:30 ET``.  The
    evaluation is the deadline the rest of the UI quotes ("Next evaluation
    16:05 ET"); the close is 16:00 (13:00 on an early-close day) and the
    evaluation runs five minutes later, once the daily bar is final.

    This is a snapshot taken at render time.  ``v12.js`` ticks the ET wall
    clock and the countdown locally and re-asks ``/ui/clock/`` whenever the
    session boundary is crossed, so a page left open across 09:30 or 16:00 ET
    does not keep showing the state it was rendered with.  ``open_minute`` and
    ``close_minute`` are the ET minutes the client needs for that countdown;
    the close is 13:00 on early-close days, which is why it is sent rather
    than assumed.
    """
    from trading.services.market_calendar import (
        get_eastern_time,
        get_market_close_minute,
        is_market_holiday,
        is_market_open,
    )

    now_et = get_eastern_time()
    open_now = is_market_open(now_et)
    minute = now_et.hour * 60 + now_et.minute
    open_minute = 9 * 60 + 30
    close_minute = get_market_close_minute(now_et.date(), "regular")
    eval_minute = close_minute + 5
    weekday = now_et.weekday() < 5 and not is_market_holiday(now_et.date())

    if open_now:
        state = "Open"
        remaining = close_minute - minute
        countdown = f"{remaining // 60}h {remaining % 60:02d}m"
        next_label, next_time = "Close", _hhmm(close_minute)
    elif weekday and minute < open_minute:
        state = "Pre-market"
        remaining = open_minute - minute
        countdown = f"{remaining // 60}h {remaining % 60:02d}m"
        next_label, next_time = "Open", _hhmm(open_minute)
    elif weekday and minute < eval_minute:
        state = "After hours"
        countdown = "—"
        next_label, next_time = "Evaluation", _hhmm(eval_minute)
    elif weekday:
        state = "After hours"
        countdown = "—"
        next_label, next_time = "Next open", _hhmm(open_minute)
    else:
        state = "Closed"
        countdown = "—"
        next_label, next_time = "Next open", _hhmm(open_minute)

    return {
        "state": state,
        "time": now_et.strftime("%H:%M"),
        "next_label": next_label,
        "next_time": next_time,
        "countdown": countdown,
        "is_open": open_now,
        "open_minute": open_minute,
        "close_minute": close_minute,
        "eval_minute": eval_minute,
    }


@login_required
@require_GET
def clock(request):
    """JSON snapshot of the topbar clock, polled when the session flips."""
    return JsonResponse(_market_clock())


def _live_snapshot(request) -> dict:
    """The small snapshot ``v12.js`` polls so an open page notices new events.

    A page is rendered once.  Fills, open orders, pending signals, the activity
    feed and the topbar status pill would otherwise stay frozen until a manual
    reload.  This is the cheapest read that answers "did anything change?":
    one row per source, a ticker join at most, and a ``fingerprint`` the client
    compares instead of diffing the payload.  Read-only — a poll must never
    write, and it is scoped to the account the page is showing.
    """
    from trading.services.order_router import OPEN_ORDER_STATUSES

    portfolio = get_active_account(request)
    settings_obj = SystemSettings.get_settings()
    status = _heartbeat_status(settings_obj)

    last_fill = None
    open_orders = 0
    if portfolio is not None:
        fill = (
            Trade.objects.filter(portfolio=portfolio, status="FILLED")
            .select_related("stock")
            .order_by("-created_at", "-id")
            .first()
        )
        if fill is not None:
            price = fill.filled_price or fill.price
            last_fill = {
                "id": fill.id,
                "ticker": fill.stock.ticker,
                "side": fill.trade_type,
                "text": (
                    f"{fill.trade_type.title()} {qty(fill.quantity)} "
                    f"{fill.stock.ticker} @ {money(price)}"
                ),
                "at": fill.created_at.isoformat(),
            }
        open_orders = Trade.objects.filter(
            portfolio=portfolio, status__in=OPEN_ORDER_STATUSES
        ).count()

    pending_signals = TradingSignal.objects.filter(is_executed=False).count()

    log = AutomationLog.objects.order_by("-timestamp", "-id").first()
    activity = None
    if log is not None:
        detail = _humanize_activity_details(log.details)
        if len(detail) > ACTIVITY_DETAIL_MAX:
            detail = detail[: ACTIVITY_DETAIL_MAX - 1].rstrip() + "\u2026"
        activity = {
            "id": log.id,
            "event": log.get_action_display(),
            "detail": detail,
            "status": log.status,
            "at": log.timestamp.isoformat(),
        }

    fingerprint = "|".join(
        (
            str(last_fill["id"]) if last_fill else "-",
            str(open_orders),
            str(pending_signals),
            str(activity["id"]) if activity else "-",
            status["label"],
        )
    )
    return {
        "fingerprint": fingerprint,
        "as_of": timezone.now().isoformat(),
        "account": (
            {"id": portfolio.id, "name": portfolio.name} if portfolio else None
        ),
        "last_fill": last_fill,
        "open_orders": open_orders,
        "pending_signals": pending_signals,
        "activity": activity,
        "status": status,
    }


@login_required
@require_GET
def live(request):
    """JSON snapshot polled by ``v12.js`` for fills, orders, signals, activity."""
    return JsonResponse(_live_snapshot(request))


@login_not_required
@require_GET
def robots_txt(request):
    """Every page sits behind the login wall, so crawlers are told to stay out.

    Without this ``/robots.txt`` fell through to the 404 handler and a crawler
    got an HTML error page where it expected rules.  ``login_not_required`` is
    what keeps LoginRequiredMiddleware from redirecting the crawler to the
    login page instead.
    """
    return HttpResponse(
        "User-agent: *\nDisallow: /\n",
        content_type="text/plain; charset=utf-8",
    )


def not_found(request, exception=None):
    """The styled 404, rendered without the shell's context.

    Django's default handler renders ``404.html`` through ``RequestContext``,
    which runs every context processor — ``market_status`` queries portfolios,
    signals, positions and settings.  A 404 should not touch the database, and
    a bot walking random paths should not be able to make it do so.  Rendering
    without ``request`` keeps the processors out; the only thing the template
    needs from the request is whether the visitor is signed in.
    """
    body = render_to_string(
        "404.html",
        {"request_path": quote(request.path), "user": request.user},
    )
    return HttpResponseNotFound(body)


def _cycle_control(settings_obj, clock: dict) -> dict:
    """State for the account page's manual "Run cycle" button.

    ``trigger_autotrade_cycle`` calls ``run_cycle(force=True)``, which bypasses
    both the auto-trading switch and the market-hours guard, so one click can
    place orders outside the session.  The button therefore asks for an
    explicit confirmation and is disabled — with the reason shown — while
    auto-trading is off or the market is closed.
    """
    auto_on = bool(settings_obj.auto_trading_enabled)
    market_open = bool(clock.get("is_open"))
    interval = max(1, int(settings_obj.execution_interval_minutes or 15))

    # Mirrors AutoTraderService.should_run: the macro cadence is the operator's
    # execution interval, floored at 60s, measured from the last cycle.
    last = settings_obj.last_autotrade_at
    if not market_open:
        # The daemon's market-hours guard holds cycles until the next regular
        # session, so "due now" would be misleading while the market is shut.
        from trading.services.market_calendar import (
            is_trading_day,
            next_trading_session,
        )

        now_et = to_eastern_time(timezone.now())
        today = now_et.date()
        if is_trading_day(today) and (now_et.hour * 60 + now_et.minute) < 9 * 60 + 30:
            open_dt = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        else:
            open_dt = datetime.combine(
                next_trading_session(today), time(9, 30), tzinfo=now_et.tzinfo
            )
        next_text = format_et(open_dt, "%a %H:%M")
    elif last is None:
        next_text = "due now"
    else:
        next_dt = to_eastern_time(last) + timedelta(minutes=interval)
        next_text = "due now" if next_dt <= timezone.now() else format_et(next_dt, "%H:%M")

    if not auto_on:
        reason = "Auto-trading is off — turn it on in Settings to run a cycle."
    elif not market_open:
        reason = "Cycles run in the regular session (09:30–16:00 ET)."
    else:
        reason = ""

    return {
        "enabled": auto_on and market_open,
        "reason": reason,
        "market_state": clock.get("state", "Closed"),
        "market_open": market_open,
        "next_text": next_text,
        "interval": interval,
    }


def _heartbeat_status(settings_obj) -> dict:
    """The topbar status pill, derived from the daemon's watchdog heartbeat.

    The production autotrader pulses the watchdog heartbeat file — the same
    telemetry ``/health/`` reads — and never writes ``StrategyHeartbeat`` rows,
    so the old DB-only read showed "Model offline" on every page while the
    daemon was healthy.  A daemon sleeping through a closed market is healthy,
    not offline.
    """
    if settings_obj.kill_switch_active:
        return {"label": "Halted", "tone": "bad"}
    if settings_obj.circuit_breaker_triggered:
        return {"label": "Circuit breaker", "tone": "bad"}

    try:
        from trading.services.watchdog import get_watchdog_status

        watchdog = get_watchdog_status(stale_threshold_seconds=60.0)
    except Exception:
        watchdog = {}

    status = str(watchdog.get("status") or "").upper()
    if status in ("STALLED", "DEAD"):
        return {"label": "Model stale", "tone": "warn"}
    if not watchdog.get("active"):
        return {"label": "Model offline", "tone": "warn"}
    if status not in ("HEALTHY", "RUNNING", "IDLE"):
        return {"label": f"Model {status.lower()}", "tone": "warn"}
    if str(watchdog.get("stage") or "") == "market_closed_sleep":
        return {"label": "Sleeping — market closed", "tone": "ok"}
    return {"label": "Model running", "tone": "ok"}


def _account_rows(portfolios, settings_obj, regime: dict, current_id=None) -> list[dict]:
    """Every owned portfolio as the rail popover / accounts page needs it.

    The switcher shows the three things that identify a book: its name, its
    environment (paper / live) and its cash balance.
    """
    rows = []
    for pf in portfolios:
        paper = _is_paper(pf)
        rows.append(
            {
                "id": pf.id,
                "name": pf.name,
                "initial": initials(pf.name),
                "env": "Paper" if paper else "Live",
                "cash": money(pf.current_cash),
                "subtitle": f"{'Paper' if paper else 'Live'} · {money(pf.current_cash)} cash",
                "value": money_compact(pf.total_value),
                "is_current": pf.id == current_id,
                "is_target": pf.id == settings_obj.target_portfolio_id,
                "is_active": pf.is_active,
            }
        )
    return rows


def _shell(request, *, page: str, title: str, chip: str, statusbar_left: str, statusbar_right: str) -> dict:
    """Chrome shared by every page.  Page views merge their own data on top."""
    settings_obj = SystemSettings.get_settings()
    try:
        from trading.services.market_regime import get_display_regime

        regime = get_display_regime(strategy=settings_obj.strategy)
    except Exception:  # a missing market-data key must not 500 the chrome
        regime = {"status": "DATA_PENDING", "label": "Data pending"}

    current = get_active_account(request)
    visible = list(owned_portfolios(request.user).order_by("name"))

    prefs = request.session.get("ui_prefs") or {}
    dev_tools = dev_tool_prefs(prefs)
    return {
        "page": page,
        "page_title": title,
        "chip": chip,
        "doc_title": f"Instrument — {title}",
        "accounts": _account_rows(visible, settings_obj, regime, current.id if current else None),
        "current_account": (
            {
                "id": current.id,
                "name": current.name,
                "initial": initials(current.name),
                "env": "Paper" if _is_paper(current) else "Live",
                "cash": money(current.current_cash),
                "subtitle": f"{'Paper' if _is_paper(current) else 'Live'} · {money(current.total_value)} equity",
                "is_target": current.id == settings_obj.target_portfolio_id,
            }
            if current
            else None
        ),
        "account_count": len(visible),
        "status": _heartbeat_status(settings_obj),
        "clock": _market_clock(),
        "regime": regime,
        "settings": settings_obj,
        "statusbar_left": statusbar_left,
        "statusbar_right": statusbar_right,
        "pref_theme": prefs.get("theme", "dark"),
        # ELI5 is a developer tool now: the switch is its own pref, and the CSS
        # only applies it while developer mode is on.
        "pref_eli5": dev_tools["eli5"],
        "pref_dev": "on" if dev_mode_on(prefs, settings_obj) else "off",
        "pref_dev_tools": " ".join(k for k in DEV_TOOL_KEYS if dev_tools[k]),
        "dev_tools": [{**tool, "on": dev_tools[tool["key"]]} for tool in DEV_TOOLS],
        # Where Settings goes back to: the page the link was on.  The settings
        # view replaces this with the validated ?next= it was opened with.
        "settings_next": (
            request.get_full_path() if page != "settings" else reverse("ui:desk")
        ),
        "is_authenticated": request.user.is_authenticated,
        "username": request.user.get_username(),
    }


# ---------------------------------------------------------------------------
# /prefs/ — the theme / ELI5 / developer switches, persisted server-side
# ---------------------------------------------------------------------------

PREF_KEYS = ("theme", "eli5", "dev", "dev_tools")


@login_required
@require_POST
def prefs(request):
    """Persist the three reading preferences so first paint is already correct.

    ``localStorage`` still wins on the client (it is instant and survives a
    logout), but the session copy is what the server renders into ``<html>``,
    which is what stops the flash of the wrong theme on a cold load.
    """
    try:
        payload = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return JsonResponse({"ok": False, "error": "invalid json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "expected an object"}, status=400)

    stored = dict(request.session.get("ui_prefs") or {})
    for key in PREF_KEYS:
        if key not in payload:
            continue
        value = payload[key]
        if key == "theme":
            if value not in ("light", "dark"):
                return JsonResponse({"ok": False, "error": "theme must be light or dark"}, status=400)
            stored["theme"] = value
        elif key == "eli5":
            stored["eli5"] = bool(value)
        elif key == "dev_tools":
            # Per-tool developer switches.  Unknown keys are ignored rather than
            # rejected: the gate only ever reads the registry, so a stale key
            # from an older client cannot switch anything on.
            if not isinstance(value, dict):
                return JsonResponse(
                    {"ok": False, "error": "dev_tools must be an object"}, status=400
                )
            tools = dict(stored.get("dev_tools") or {})
            for name, on in value.items():
                if name in DEV_TOOL_KEYS:
                    tools[name] = as_bool(on)
            stored["dev_tools"] = tools
        else:
            stored["dev"] = "on" if value in (True, "on", "1", 1) else "off"
    request.session["ui_prefs"] = stored
    request.session.modified = True
    return JsonResponse({"ok": True, "prefs": stored})


# ---------------------------------------------------------------------------
# /desk/ — the overview
# ---------------------------------------------------------------------------


# One trading year of sessions.  The desk hero's 1Y range tab needs a year of
# points to slice, and the annualised/max-drawdown figures read better over a
# full year than over the six months a 120-point cap allowed.
_EQUITY_SERIES_LIMIT = 252


def _iso_dates(dates):
    """Date-only ISO strings for the chart's ``data-dates`` attribute.

    ``_equity_series`` returns ``EquitySnapshot.timestamp`` datetimes when the
    book has snapshots and ``PerformanceMetric.date`` dates otherwise.  The
    chart script appends ``T00:00:00Z`` to whatever it gets, so a full
    timestamp became ``...T20:00:00+00:00T00:00:00Z`` and the x-axis rendered
    ``Invalid Date``.  Normalise to ``YYYY-MM-DD`` here.
    """
    out = []
    for d in dates:
        if hasattr(d, "date") and callable(d.date):
            d = d.date()
        out.append(d.isoformat() if hasattr(d, "isoformat") else str(d))
    return out


def _equity_series(portfolio, limit: int = _EQUITY_SERIES_LIMIT):
    """Real equity history for the hero chart, oldest first.

    ``EquitySnapshot`` is the broker-truth series; ``PerformanceMetric`` is the
    daily roll-up.  Prefer snapshots, fall back to metrics, and return an empty
    list when neither exists — the template renders an empty state rather than
    a synthetic curve.
    """
    if portfolio is None:
        return [], []
    snaps = list(
        EquitySnapshot.objects.filter(portfolio=portfolio)
        .order_by("-timestamp")
        .values_list("timestamp", "total_equity")[:limit]
    )
    if snaps:
        snaps.reverse()
        return [float(v) for _, v in snaps], [ts for ts, _ in snaps]

    metrics = list(
        PerformanceMetric.objects.filter(portfolio=portfolio)
        .order_by("-date")
        .values_list("date", "total_value")[:limit]
    )
    if metrics:
        metrics.reverse()
        return [float(v) for _, v in metrics], [d for d, _ in metrics]
    return [], []


def _perf(values, dates):
    """Annualised return and max drawdown from a real equity series.

    Returns ``(annualised_pct, max_dd_pct, ok)``.  ``ok`` is False when there
    are fewer than two dated points, in which case the template renders an em
    dash rather than a fabricated figure.
    """
    if not values or len(values) < 2 or not dates:
        return None, None, False
    first, last = values[0], values[-1]
    if first <= 0:
        return None, None, False
    try:
        days = (dates[-1] - dates[0]).days
    except (TypeError, AttributeError):
        return None, None, False
    if days <= 0:
        return None, None, False

    annualised = ((last / first) ** (365.0 / days) - 1.0) * 100.0
    peak = values[0]
    worst = 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            worst = min(worst, (v - peak) / peak * 100.0)
    return annualised, worst, True


def _split_unit(text):
    """Split a formatted figure into ``(number, unit)`` for the KPI markup.

    The KPI card renders the unit in a smaller ``<small>``, so ``74.95%`` has to
    arrive as two pieces rather than one string.
    """
    if text and text[-1] in "%\u00d7":
        return text[:-1], text[-1]
    return text, ""



def _parse_date(value):
    """A ``date`` from an ISO string (or a date already), else ``None``."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _v8_sizing_notes(
    vol_scale, cap_scale, ceiling, windows_up, window_total
):
    """The two vote thresholds that would move the book: re-risk and risk off.

    ``gross = min(vote * vol_scale, ceiling) * cap_scale`` capped at the
    ceiling, and ``vote = windows_up / window_total``.  So the vote needed to
    reach the ceiling is ``ceiling / (vol_scale * cap_scale)``, and the regime
    turns off below a 0.5 vote.  Returns ``(rerisk, derisk)`` dicts of the
    window counts and the vote they imply, or ``(None, None)`` when the
    payload has no sizing numbers yet.
    """
    if not window_total or vol_scale is None or cap_scale is None or ceiling is None:
        return None, None
    scale = vol_scale * cap_scale
    if scale <= 0:
        return None, None
    need_windows = int(math.ceil(ceiling / scale * window_total - 1e-9))
    if need_windows <= window_total:
        rerisk = {
            "windows": max(0, need_windows - windows_up),
            "vote_pct": round(need_windows / window_total * 100.0),
            "gross_text": f"{ceiling:.2f}\u00d7",
        }
    else:
        # Even a unanimous vote cannot reach the ceiling: the vol scale is the
        # limiter, so say what a full vote would buy instead.
        rerisk = {
            "windows": None,
            "vote_pct": 100,
            "gross_text": f"{scale:.2f}\u00d7",
        }
    min_on = int(math.ceil(0.5 * window_total - 1e-9))
    derisk = {
        "windows": max(0, windows_up - (min_on - 1)),
        "vote_pct": round((min_on - 1) / window_total * 100.0),
    }
    return rerisk, derisk


def _v8_regime_context(regime: dict) -> dict:
    """Template-ready numbers for the V8 regime panel.

    Everything comes from the cached ``_v8_display_regime`` payload, which is
    built from the same ``V8Engine.selection`` the execution host acts on.
    """
    vote = _num(regime.get("regime_vote"))
    gross = _num(regime.get("gross"))
    vol_scale = _num(regime.get("vol_scale"))
    cap_scale = _num(regime.get("cap_scale"))
    realised = _num(regime.get("realised_vol"))
    risk_on = bool(regime.get("risk_on"))
    windows = regime.get("windows") or []
    picks = regime.get("picks") or []
    config = regime.get("config") or {}
    age_since = _parse_date(regime.get("age_since"))

    vote_rows = [
        {
            "window": w.get("window"),
            "state": "Up" if w.get("above") else "Down",
            "diff": bool(w.get("above")) != risk_on,
        }
        for w in windows
    ]
    pick_rows = []
    for pick in picks:
        weight = _num(pick.get("weight")) or 0.0
        pick_rows.append(
            {
                "ticker": pick.get("ticker") or "\u2014",
                "weight": weight,
                "weight_text": f"{weight * 100:.1f}%",
            }
        )
    rebalance_log = []
    for row in regime.get("rebalance_log") or []:
        rebalance_log.append(
            {
                "date": _parse_date(row.get("date")),
                "gross": _num(row.get("gross")) or 0.0,
                "names": list(row.get("names") or []),
            }
        )
    window_list = [int(w) for w in (config.get("windows") or [])]
    ceiling = _num(config.get("gross_ceiling"))
    cash = _num(regime.get("cash_weight"))
    next_rebalance = _parse_date(regime.get("next_rebalance"))
    sessions_to = regime.get("sessions_to_rebalance")
    windows_up = sum(1 for w in windows if w.get("above"))
    rerisk, derisk = _v8_sizing_notes(
        vol_scale, cap_scale, ceiling, windows_up, len(windows)
    )
    return {
        "vote": vote,
        "vote_text": f"{vote * 100:.0f}%" if vote is not None else "\u2014",
        "vote_left": (
            f"{min(max(vote * 100.0, 0.0), 100.0):.1f}%" if vote is not None else "0%"
        ),
        "gross": gross,
        "gross_text": f"{gross:.2f}\u00d7" if gross is not None else "\u2014",
        "vol_scale_text": (
            f"{vol_scale:.2f}\u00d7" if vol_scale is not None else "\u2014"
        ),
        "cap_scale_text": (
            f"{cap_scale:.2f}\u00d7" if cap_scale is not None else "\u2014"
        ),
        "realised_text": f"{realised:.3f}" if realised is not None else "\u2014",
        "risk_on": risk_on,
        "windows": vote_rows,
        "agree": sum(1 for w in windows if w.get("above")),
        "window_count": len(windows),
        "picks": pick_rows,
        "universe": regime.get("universe") or 0,
        "ranked": regime.get("ranked") or [],
        "age_sessions": regime.get("age_sessions"),
        "age_since": age_since,
        "age_since_text": (
            f"{age_since.day} {age_since.strftime('%b')}" if age_since else None
        ),
        "rebalances": regime.get("rebalances") or 0,
        "rebalance_log": rebalance_log,
        "config": config,
        "ceiling_text": f"{ceiling:.2f}\u00d7" if ceiling is not None else "\u2014",
        "vol_look": config.get("vol_look"),
        "target_vol": _num(config.get("target_vol")),
        "top_n": config.get("top_n"),
        "rebal": config.get("rebal"),
        "caps": config.get("caps") or [],
        "window_min": window_list[0] if window_list else None,
        "window_max": window_list[-1] if window_list else None,
        # The live sizing story: how much NAV is not invested, when the book
        # may trade again, and the vote that would move it either way.
        "windows_up": windows_up,
        "cash_text": (
            f"{cash * 100:.0f}% of NAV" if cash is not None else "\u2014"
        ),
        "next_rebalance": next_rebalance,
        "next_rebalance_text": (
            f"{next_rebalance.day} {next_rebalance.strftime('%b')}"
            if next_rebalance
            else "\u2014"
        ),
        "sessions_to_rebalance": sessions_to,
        "sessions_to_rebalance_text": (
            "today"
            if sessions_to == 0
            else f"{sessions_to} session{'s' if sessions_to != 1 else ''}"
            if sessions_to is not None
            else "\u2014"
        ),
        "rerisk": rerisk,
        "derisk": derisk,
    }


@login_required
def desk(request):
    """Overview: equity, the open position, the regime ladder, activity."""
    from trading.views import _dashboard_context

    ctx = _dashboard_context(request, portfolio=get_active_account(request))
    main_portfolio = ctx["main_portfolio"]
    settings_obj = ctx["system_settings"]
    regime = ctx["market_regime_data"]

    # The regime snapshot is computed from the last completed session.  When
    # that session is older than the one the engine expects, the numbers are
    # still shown but labelled stale and the live-decision copy is toned down:
    # the execution host will not trade until the missing session is ingested.
    regime_stale = bool(regime.get("data_stale"))
    regime_as_of_date = _parse_date(regime.get("as_of"))
    regime_as_of_text = (
        f"{regime_as_of_date.day} {regime_as_of_date.strftime('%b')}"
        if regime_as_of_date is not None
        else ""
    )
    regime_expected_date = _parse_date(regime.get("expected_session"))
    regime_expected = (
        f"{regime_expected_date.day} {regime_expected_date.strftime('%b')}"
        if regime_expected_date is not None
        else str(regime.get("expected_session") or "")
    )

    values, dates = _equity_series(main_portfolio)
    base = float(main_portfolio.initial_cash) if main_portfolio else None
    annualised, max_dd, perf_ok = _perf(values, dates)

    qqq_close = regime.get("qqq_close")
    qqq_sma200 = regime.get("qqq_sma200")
    sma_distance = None
    if qqq_close and qqq_sma200:
        sma_distance = (Decimal(str(qqq_close)) / Decimal(str(qqq_sma200)) - 1) * 100
    vol20 = regime.get("qqq_vol20")

    equity = _dec(main_portfolio.total_value) if main_portfolio else Decimal("0")
    initial = _dec(main_portfolio.initial_cash) if main_portfolio else Decimal("0")
    change = equity - initial
    change_pct = (change / initial * 100) if initial else Decimal("0")

    positions = ctx["active_positions"]
    gross = Decimal("0")
    if equity:
        gross = (ctx["total_positions_val"] / equity) if equity else Decimal("0")

    # The single largest holding drives the Position card; the rest are listed
    # under it.  A book with no positions renders the empty state.
    top = positions[0] if positions else None
    top_weight = None
    top_dash = "0 87.96"
    if top is not None and equity:
        top_weight = (Decimal(str(top.current_value)) / equity) * 100
        arc = float(top_weight) / 100.0 * 87.96
        top_dash = f"{min(arc, 87.96):.2f} 87.96"

    shell = _shell(
        request,
        page="desk",
        title="Overview",
        chip=f"{'Paper' if _is_paper(main_portfolio) else 'Live'} · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{len(positions)}</b> position{'s' if len(positions) != 1 else ''} · "
            f"gross <b>{gross:.2f}×</b> · "
            f"{'paper' if _is_paper(main_portfolio) else 'live'} · "
            f"{_strategy_label(settings_obj.strategy)}"
        ),
        statusbar_right=(
            "Evaluation paused · <b>stale data</b>"
            if regime_stale
            else f"Next evaluation <b>{shell_decision_time()}</b>"
        ),
    )
    # With no books the dashboard is not rendered at all (desk.html shows the
    # onboarding panel), so the chrome must not claim a paper book is running.
    if not shell["account_count"]:
        shell["chip"] = "No accounts yet"
        shell["statusbar_left"] = "No accounts yet · create a paper book to start"
        shell["statusbar_right"] = "No evaluation scheduled"
    # --- figures the KPI cards and the hero need as (number, unit) pairs ------
    annualised_text = pct(annualised, signed=False) if perf_ok else "\u2014"
    max_dd_text = pct(max_dd) if perf_ok else "\u2014"
    annualised_num, annualised_unit = _split_unit(annualised_text)
    max_dd_num, max_dd_unit = _split_unit(max_dd_text)

    # Today's move is the last two equity points; one point has no delta.
    equity_today = None
    if len(values) >= 2:
        equity_today = Decimal(str(values[-1])) - Decimal(str(values[-2]))

    def _day_month(stamp):
        return f"{stamp.day} {stamp.strftime('%b')}" if stamp else "\u2014"

    # The hero delta is measured from ``initial_cash``, which is the account's
    # starting value — the first point of the equity curve when one exists.
    # Fall back to the portfolio's creation date for a book with no curve.
    since_stamp = dates[0] if dates else None
    if since_stamp is None and main_portfolio is not None:
        since_stamp = getattr(main_portfolio, "created_at", None)
    since_label = _day_month(since_stamp)

    # --- regime vote ---------------------------------------------------------
    # V8 has no rungs: its regime is an 11-window SPY vote that scales gross.
    regime_status = (regime.get("status") or "DATA_PENDING").upper()
    v8 = _v8_regime_context(regime)

    # --- activity feed -------------------------------------------------------
    activity = []
    for index, event in enumerate(ctx["activity_timeline"][:5]):
        event_name, detail = _activity_event_and_detail(
            event.get("action") or "", event.get("details") or ""
        )
        if len(detail) > ACTIVITY_DETAIL_MAX:
            detail = detail[: ACTIVITY_DETAIL_MAX - 1].rstrip() + "\u2026"
        activity.append(
            {
                "d": _day_month(event.get("timestamp")),
                "e": event_name,
                "v": detail,
                "hot": index == 0,
            }
        )

    pos_sub = ""
    if top is not None:
        pos_sub = (top.stock.name or top.stock.sector or "").strip()

    # --- position card figures ----------------------------------------------
    top_value = money(top.current_value) if top is not None else "\u2014"
    top_pnl = money(top.unrealized_pnl) if top is not None else "\u2014"
    top_pnl_pct = pct(top.unrealized_pnl_percent) if top is not None else ""
    top_pnl_up = top is not None and (top.unrealized_pnl or Decimal("0")) >= 0
    top_shares = qty(top.quantity) if top is not None else "\u2014"
    top_last = (
        money(top.current_price)
        if top is not None and top.current_price
        else "\u2014"
    )

    # The card shows the lead holding in full; the rest of the book is a
    # compact list under it so a 4-name V8 book is visible without leaving
    # the page.  ``positions`` is already sorted by value, largest first.
    other_positions = []
    for pos in positions[1:]:
        pnl = pos.unrealized_pnl or Decimal("0")
        other_positions.append(
            {
                "ticker": pos.stock.ticker,
                "value": money(pos.current_value),
                "pnl": money(pnl),
                "pnl_pct": pct(pos.unrealized_pnl_percent),
                "up": pnl >= 0,
            }
        )

    # --- open order rows -----------------------------------------------------
    order_rows = []
    for order in ctx["open_orders"]:
        limit = order.price or order.filled_price or Decimal("0")
        side = (order.trade_type or "").upper()
        order_rows.append(
            {
                "pk": order.pk,
                "ticker": order.stock.ticker,
                "initials": order.stock.ticker[:2],
                "name": order.stock.name or "\u2014",
                "side": side.title(),
                "buy": side == "BUY",
                "qty": qty(order.quantity),
                "limit": money(limit),
                "est_value": money((order.quantity or Decimal("0")) * limit),
                "status": (order.status or "").replace("_", " ").title(),
            }
        )

    from django.urls import reverse

    account_url = (
        reverse("ui:account", args=[main_portfolio.pk])
        if main_portfolio is not None
        else reverse("ui:desk")
    )

    err = request.GET.get("err")
    flash_help_url, flash_help_label = _flash_help(err)
    # The first-run checklist is for a reader who already has a book: with no
    # accounts the empty-desk panel is the onboarding, and two checklists on
    # one page would just compete.
    tour_open = bool(shell["account_count"]) and not _tour_done(request)

    shell.update(
        {
            "equity": money(equity),
            "equity_change": money(change),
            "equity_change_pct": pct(change_pct),
            "equity_up": change >= 0,
            "equity_base": base,
            "equity_values": values,
            "equity_dates": _iso_dates(dates),
            "equity_empty": not values,
            "equity_n": len(values),
            "equity_today": money(equity_today) if equity_today is not None else "\u2014",
            "equity_today_up": (equity_today or Decimal("0")) >= 0,
            "equity_since": since_label,
            "annualised": annualised_text,
            "annualised_num": annualised_num,
            "annualised_unit": annualised_unit,
            "max_dd": max_dd_text,
            "max_dd_num": max_dd_num,
            "max_dd_unit": max_dd_unit,
            "max_dd_neg": (max_dd or 0) < 0,
            "perf_ok": perf_ok,
            "gross": f"{gross:.2f}",
            "open_orders": ctx["open_orders"],
            "open_orders_count": ctx["open_orders_count"],
            "positions": positions,
            "position_count": len(positions),
            "top_position": top,
            "top_sub": pos_sub,
            "top_value": top_value,
            "top_pnl": top_pnl,
            "top_pnl_pct": top_pnl_pct,
            "top_pnl_up": top_pnl_up,
            "top_shares": top_shares,
            "top_last": top_last,
            "other_positions": other_positions,
            "order_rows": order_rows,
            "account_url": account_url,
            "top_weight": f"{top_weight:.1f}" if top_weight is not None else "0.0",
            "top_dash": top_dash,
            "recent_logs": ctx["recent_logs"],
            "recent_trades": ctx["recent_trades"],
            "activity": activity,
            "regime": regime,
            "v8": v8,
            "regime_label": _regime_label(regime.get("status")),
            "regime_status": regime_status,
            "regime_stale": regime_stale,
            "next_eval": shell_decision_time(),
            "regime_as_of": regime.get("as_of"),
            "regime_as_of_text": regime_as_of_text,
            "regime_expected": regime_expected,
            "qqq_close": regime.get("qqq_close"),
            "qqq_sma200": regime.get("qqq_sma200"),
            "qqq_vol20": regime.get("qqq_vol20"),
            "sma_distance": pct(sma_distance) if sma_distance is not None else "\u2014",
            "sma_above": (sma_distance or Decimal("0")) >= 0,
            "vol20": f"{Decimal(str(vol20)):.1%}" if vol20 else "\u2014",
            "regime_description": regime.get("description") or "",
            "regime_target": regime.get("target"),
            "main_portfolio": main_portfolio,
            "win_rate": ctx["win_rate"],
            "session_alpha": pct(ctx["session_alpha"]),
            "total_positions_val": money(ctx["total_positions_val"]),
            "total_unrealized_pnl": money(ctx["total_unrealized_pnl"]),
            "flash_ok": _switched_flash(request) or _created_flash(request),
            "flash_error": _FLASH_ERRORS.get(err, ""),
            "flash_help_url": flash_help_url,
            "flash_help_label": flash_help_label,
            "tour_open": tour_open,
        }
    )
    return render(request, "ui/desk.html", shell)


def shell_decision_time(now_et: datetime | None = None) -> str:
    """The evaluation time the next cycle acts on, as ``16:05 ET``.

    Five minutes after the regular close — 13:05 on a 13:00 early-close day —
    so the daily bar is final before the model reads it.
    """
    from trading.services.market_calendar import (
        get_eastern_time,
        get_market_close_minute,
    )

    now_et = now_et or get_eastern_time()
    eval_minute = get_market_close_minute(now_et.date(), "regular") + 5
    return f"{_hhmm(eval_minute)} ET"


def _is_paper(portfolio) -> bool:
    if portfolio is None:
        return True
    if portfolio.broker_is_paper is None:
        return True
    return bool(portfolio.broker_is_paper)


# ---------------------------------------------------------------------------
# /accounts/ and /accounts/<id>/
# ---------------------------------------------------------------------------

# ``?err=<code>`` is how a redirect back into the v12 UI carries a failure
# message (the v12 templates do not render Django messages).  The SnapTrade
# callback and a failed delete both land on the desk with one of these codes.
_FLASH_ERRORS = {
    "revoke": (
        "That account was not deleted: the brokerage authorization could not "
        "be revoked. Retry, or revoke the connection in SnapTrade first."
    ),
    "broker_state": (
        "The brokerage connection expired before it completed. Start the "
        "connection again."
    ),
    "broker_no_accounts": (
        "No accounts were found in that brokerage authorization. Reconnect "
        "and grant account access."
    ),
    "broker_error": (
        "The brokerage connection failed. The details were written to the "
        "server log."
    ),
}

#: Where each ``?err=`` code sends the reader for the long version.  The help
#: page carries one anchor per failure mode (``#broker``, ``#accounts``,
#: ``#promotion``) so a flash line can link straight to the explanation.
_FLASH_HELP = {
    "revoke": ("accounts", "How accounts work"),
    "broker_state": ("broker", "Broker connection help"),
    "broker_no_accounts": ("broker", "Broker connection help"),
    "broker_error": ("broker", "Broker connection help"),
    "blocked": ("promotion", "Why the gate is closed"),
    "phrase": ("promotion", "Why the gate is closed"),
    "override": ("promotion", "Why the gate is closed"),
}


def _flash_help(code: str | None) -> tuple[str, str]:
    """``(url, label)`` for the help anchor behind an ``?err=`` code."""
    anchor, label = _FLASH_HELP.get(code or "", ("", ""))
    if not anchor:
        return "", ""
    return f"{reverse('ui:help')}#{anchor}", label


def _tour_done(request) -> bool:
    """True once the reader dismissed the first-run checklist on the desk."""
    return (request.session.get("ui_prefs") or {}).get("tour") == "done"


def _created_flash(request) -> str:
    """Success line for ``?created=<id>`` after ``create_account``.

    Creating a book turns auto-trading off globally, so the flash has to say
    both things: the new book is the target, and the engine is parked until
    the operator turns it back on.
    """
    try:
        created_id = int(request.GET.get("created") or "")
    except (TypeError, ValueError):
        return ""
    portfolio = owned_portfolios(request.user).filter(pk=created_id).first()
    if portfolio is None:
        return ""
    return (
        f"\u201c{portfolio.name}\u201d was created and is now the target portfolio. "
        "Auto-trading was turned off \u2014 turn it on in Settings when you are ready."
    )


def _switched_flash(request) -> str:
    """Success line for ``?switched=<id>`` after ``switch_account`` lands on the desk."""
    try:
        switched_id = int(request.GET.get("switched") or "")
    except (TypeError, ValueError):
        return ""
    portfolio = owned_portfolios(request.user).filter(pk=switched_id).first()
    if portfolio is None:
        return ""
    if SystemSettings.get_settings().auto_trading_enabled:
        return (
            f"Now viewing \u201c{portfolio.name}\u201d. Auto-trading is ON \u2014 this book "
            "is the engine target, so the next cycle may trade it."
        )
    return (
        f"Now viewing \u201c{portfolio.name}\u201d. It is the engine target; "
        "auto-trading is off."
    )


# ---------------------------------------------------------------------------
# CSV exports (UI-C13)
# ---------------------------------------------------------------------------
#
# Every export is a plain GET that returns ``text/csv`` as an attachment.  The
# filename carries the book and the date window, and the same window is echoed
# in the ``X-Export-Range`` response header, so a downloaded file still says
# which slice of history it holds once it is out of the browser.


def _csv_slug(text: str) -> str:
    """A filename-safe slug: ``Book A`` -> ``book-a``."""
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:40] or "book"


def _today_et() -> date:
    """Today's US Eastern calendar day (the day the operator is reading)."""
    return to_eastern_time(timezone.now()).date()


def _et_day_start(day: date) -> datetime:
    """The UTC instant at which ``day`` starts in US Eastern time."""
    return datetime.combine(day, time.min, tzinfo=EASTERN_TZ).astimezone(dt_timezone.utc)


def _export_window(request):
    """``?from=``/``?to=`` as Eastern calendar days; either end may be None."""
    start = _parse_date(request.GET.get("from"))
    end = _parse_date(request.GET.get("to"))
    if start and end and start > end:
        start, end = end, start
    return start, end


def _window_filter(qs, field: str, start, end):
    """Restrict ``qs`` to the Eastern-day window, inclusive of both ends."""
    if start:
        qs = qs.filter(**{f"{field}__gte": _et_day_start(start)})
    if end:
        qs = qs.filter(**{f"{field}__lt": _et_day_start(end + timedelta(days=1))})
    return qs


def _window_label(start, end) -> str:
    """``2026-01-01..2026-12-24`` for the X-Export-Range header."""
    if start and end:
        return f"{start.isoformat()}..{end.isoformat()}"
    if start:
        return f"{start.isoformat()}.."
    if end:
        return f"..{end.isoformat()}"
    return "all"


def _window_suffix(start, end) -> str:
    """The window as a filename suffix (empty when the export is unbounded)."""
    if start and end:
        return f"-{start.isoformat()}_{end.isoformat()}"
    if start:
        return f"-from-{start.isoformat()}"
    if end:
        return f"-to-{end.isoformat()}"
    return ""


#: Leading characters a spreadsheet reads as a formula.  A text cell that
#: starts with one of these is prefixed with a single quote so the export
#: cannot execute when opened in Excel / Sheets (CSV injection, #344).
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe_cell(value):
    """Neutralise a spreadsheet formula in a text cell.

    Numbers are left alone so a negative P&L stays numeric; only strings can
    carry a formula.
    """
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def _csv_response(filename: str, header, rows, *, window: str = "") -> HttpResponse:
    """A ``text/csv`` attachment: one header row, then ``rows``."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    if window:
        response["X-Export-Range"] = window
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_safe_cell(cell) for cell in row])
    return response


#: The actions the accounts page's run history lists.
RUN_HISTORY_ACTIONS = ("CYCLE_RUN", "STRATEGY_V5", "BROKER_SYNC")

#: Columns shared by the run-history and activity exports.
LOG_CSV_COLUMNS = (
    "timestamp_et",
    "action",
    "action_label",
    "status",
    "signals",
    "trades",
    "total_value",
    "details",
)


def _log_csv_row(log) -> list:
    return [
        format_et(log.timestamp, "%Y-%m-%d %H:%M:%S"),
        log.action,
        log.get_action_display(),
        log.status,
        log.signals_count,
        log.trades_count,
        log.total_value,
        log.redacted_details,
    ]


@login_required
def accounts_export_runs(request):
    """The accounts page's run history as CSV, honouring a ?from/?to window."""
    start, end = _export_window(request)
    qs = AutomationLog.objects.filter(action__in=RUN_HISTORY_ACTIONS)
    qs = _window_filter(qs, "timestamp", start, end).order_by("-timestamp", "-id")
    return _csv_response(
        f"run-history{_window_suffix(start, end)}.csv",
        LOG_CSV_COLUMNS,
        (_log_csv_row(log) for log in qs.iterator()),
        window=_window_label(start, end),
    )


@login_required
def accounts(request):
    """Accounts page removed; account switching lives in the rail profile modal."""
    return redirect("ui:desk")

@login_required
@require_POST
def create_account(request):
    """Create a paper book from the accounts page, staying inside the v12 shell.

    The rail's "New account" button used to point at ``trading:create_portfolio``,
    which renders a legacy template and drops the user out of the new UI.  This is
    the same creation path with the same safety default: a brand-new book is never
    handed to the background engine until the user turns auto-trading on.
    """
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Staff only.")
    name = trim_portfolio_name(request.POST.get("name") or "")
    if not name:
        name = f"Paper {to_eastern_time(timezone.now()):%b %d %H:%M}"
    name = unique_portfolio_name(name)

    cash = _dec(request.POST.get("initial_cash") or "100000")
    if cash <= 0 or cash > MAX_PAPER_CASH:
        cash = Decimal("100000.00")
    cash = cash.quantize(Decimal("0.01"))
    if cash <= 0:
        # A sub-cent amount rounds to zero; a book with no cash is unusable.
        cash = Decimal("100000.00")

    portfolio = Portfolio.objects.create(
        name=name,
        description=(request.POST.get("description") or "").strip(),
        initial_cash=cash,
        current_cash=cash,
        total_value=cash,
        is_active=True,
        owner=request.user,
    )

    # Same rule as the legacy view: creating a book disables auto-trading and
    # makes the new book the target, so the engine cannot dump cash into it
    # before the user has seen it.
    settings_obj = SystemSettings.get_settings()
    settings_obj.auto_trading_enabled = False
    settings_obj.save(update_fields=["auto_trading_enabled"])
    set_active_account(request, portfolio)

    return redirect(f"{reverse('ui:desk')}?created={portfolio.id}")


@login_required
@require_POST
def switch_account(request, portfolio_id):
    """Make ``portfolio`` the active account and land on the desk.

    Switching is the only thing that retargets the engine: the session pointer
    and ``SystemSettings.target_portfolio`` move together, and the dashboard
    caches are dropped so the next render is the new book's numbers.
    """
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Staff only.")
    portfolio = require_owned(request, portfolio_id)
    if not portfolio.is_active:
        # A soft-deleted book must not become the engine's target again.
        raise Http404("No such account")
    set_active_account(request, portfolio)
    return redirect(f"{reverse('ui:desk')}?switched={portfolio.id}")


@login_required
@require_POST
def rename_account(request, portfolio_id):
    """Edit a book's name and description in place.

    A blank name keeps the current one (the form marks it required, but a
    hand-rolled POST must not rename a book to "").  The description is only
    touched when the field is present, so a caller that posts just ``name``
    cannot wipe it; both are capped at the 200 characters the create form
    allows.
    """
    portfolio = require_owned(request, portfolio_id)
    changed = []
    name = (request.POST.get("name") or "").strip()
    if name and name != portfolio.name:
        name = unique_portfolio_name(name, exclude_pk=portfolio.pk)
        portfolio.name = name
        changed.append("name")
    if "description" in request.POST:
        description = (request.POST.get("description") or "").strip()[:200]
        if description != portfolio.description:
            portfolio.description = description
            changed.append("description")
    if changed:
        portfolio.save(update_fields=changed)
    return redirect("ui:account", portfolio_id=portfolio.id)


@login_required
@require_POST
def delete_account(request, portfolio_id):
    """Remove a book from the accounts page.

    The brokerage link is revoked before anything local is touched: a failed
    revoke aborts the delete rather than hiding a live connection behind a
    deleted row.  The card disappearing is the success signal; a failure comes
    back as ``?err=revoke`` so the page can say why.
    """
    from trading.services.portfolio_cleanup import delete_book

    portfolio = require_owned(request, portfolio_id)
    ok, _error = delete_book(portfolio)
    if not ok:
        return redirect(f"{reverse('ui:desk')}?err=revoke")
    if request.session.get(ACTIVE_ACCOUNT_SESSION_KEY) == portfolio.pk:
        clear_active_account(request)
    return redirect("ui:desk")


@login_required
def account(request, portfolio_id: int):
    """One book in detail: equity, holdings, orders, fills."""
    portfolio = require_owned(request, portfolio_id)
    settings_obj = SystemSettings.get_settings()

    positions = list(portfolio.positions.exclude(quantity=0).select_related("stock"))
    for pos in positions:
        if pos.current_price:
            pos.update_current_value(pos.current_price)
    portfolio.calculate_total_value(positions)

    from trading.services.order_router import OPEN_ORDER_STATUSES

    open_orders = list(
        portfolio.trades.filter(status__in=OPEN_ORDER_STATUSES)
        .select_related("stock")
        .order_by("-created_at")[:20]
    )
    # The Fills tab takes an optional ?from/?to window (Eastern calendar days).
    # The CSV export applies the same window, so what is on screen is what the
    # download holds.
    fills_from, fills_to = _export_window(request)
    fills_qs = portfolio.trades.filter(quantity__gt=0).select_related("stock")
    fills_qs = _window_filter(fills_qs, "created_at", fills_from, fills_to)
    fills_total = fills_qs.count()
    recent_trades = list(fills_qs.order_by("-created_at")[:20])
    fills_params = {}
    if fills_from:
        fills_params["from"] = fills_from.isoformat()
    if fills_to:
        fills_params["to"] = fills_to.isoformat()
    fills_query = urlencode(fills_params)

    equity = _dec(portfolio.total_value)
    initial = _dec(portfolio.initial_cash)
    change = equity - initial
    values, dates = _equity_series(portfolio)
    annualised, max_dd, perf_ok = _perf(values, dates)

    # "data through 23 Dec 2026" — the newest point's Eastern calendar day.
    through = dates[-1] if dates else None
    if isinstance(through, datetime):
        through = to_eastern_time(through).date()
    equity_through = (
        f"{through.day} {through.strftime('%b %Y')}" if through is not None else ""
    )
    last_sync_ago = _relative_time(portfolio.last_synced_at)

    # Deep link from the desk's "All orders" card: ?tab=orders opens that panel.
    tab = request.GET.get("tab", "holdings")
    if tab not in ("holdings", "orders", "trades"):
        tab = "holdings"

    shell = _shell(
        request,
        page="accounts",
        title=portfolio.name,
        chip=f"{_strategy_label(settings_obj.strategy)} · {'paper' if _is_paper(portfolio) else 'live'}",
        statusbar_left=(
            f"<b>{len(positions)}</b> position{'s' if len(positions) != 1 else ''} · "
            f"cash <b>{money(portfolio.current_cash)}</b>"
        ),
        statusbar_right=(
            f"Last sync <b>{format_et(portfolio.last_synced_at, '%H:%M')}</b>"
            f" · {last_sync_ago}"
            if portfolio.last_synced_at
            else "Never synced"
        ),
    )
    shell.update(
        {
            "portfolio": portfolio,
            "equity": money(equity),
            "equity_change": money(change),
            "equity_change_pct": pct((change / initial * 100) if initial else Decimal("0")),
            "equity_up": change >= 0,
            "equity_base": float(initial),
            "equity_values": values,
            "equity_dates": _iso_dates(dates),
            "equity_empty": not values,
            "equity_n": len(values),
            "equity_through": equity_through,
            "last_sync_ago": last_sync_ago,
            "holdings_value": money(portfolio.total_holdings_value),
            "annualised": pct(annualised, signed=False) if perf_ok else "\u2014",
            "max_dd": pct(max_dd) if perf_ok else "\u2014",
            "perf_ok": perf_ok,
            "cash": money(portfolio.current_cash),
            "buying_power": (
                money(portfolio.broker_buying_power)
                if portfolio.broker_buying_power is not None
                else "\u2014"
            ),
            "margin_debit": money(portfolio.margin_debit),
            "positions": positions,
            "position_count": len(positions),
            "open_orders": open_orders,
            "open_orders_count": len(open_orders),
            "recent_trades": recent_trades,
            "fills_total": fills_total,
            "fills_from": fills_from.isoformat() if fills_from else "",
            "fills_to": fills_to.isoformat() if fills_to else "",
            "fills_windowed": bool(fills_from or fills_to),
            "fills_query": fills_query,
            "is_paper": _is_paper(portfolio),
            "is_target": portfolio.id == settings_obj.target_portfolio_id,
            "tab": tab,
            "cycle": _cycle_control(settings_obj, shell["clock"]),
            "flash_ok": (
                "Brokerage connected. This book is now the target portfolio; "
                "auto-trading stays off until you turn it on."
                if request.GET.get("connected") == "1"
                and request.GET.get("unconfirmed") != "1"
                else ""
            ),
            "flash_warn": (
                "Brokerage connected, but the broker balance could not be read. "
                "This book was created at $0 and is not the target portfolio \u2014 "
                "reconnect or sync it before trading."
                if request.GET.get("unconfirmed") == "1"
                else ""
            ),
        }
    )
    return render(request, "ui/account.html", shell)


# ---------------------------------------------------------------------------
# /accounts/<id>/export/*.csv — the three tables on the account page
# ---------------------------------------------------------------------------


@login_required
def account_export_holdings(request, portfolio_id: int):
    """The book's open positions as CSV (a snapshot, dated today in ET)."""
    portfolio = require_owned(request, portfolio_id)
    positions = (
        portfolio.positions.exclude(quantity=0)
        .select_related("stock")
        .order_by("-current_value")
    )
    rows = (
        [
            pos.stock.ticker,
            pos.stock.name,
            pos.quantity,
            pos.average_cost,
            pos.current_price if pos.current_price is not None else "",
            pos.current_value,
            pos.unrealized_pnl,
            pos.unrealized_pnl_percent,
        ]
        for pos in positions
    )
    today = _today_et().isoformat()
    return _csv_response(
        f"holdings-{_csv_slug(portfolio.name)}-{today}.csv",
        (
            "ticker",
            "name",
            "shares",
            "avg_cost",
            "last_price",
            "market_value",
            "unrealized_pnl",
            "unrealized_pnl_pct",
        ),
        rows,
        window=today,
    )


@login_required
def account_export_orders(request, portfolio_id: int):
    """Every working order in the book as CSV (not just the 20 on screen)."""
    portfolio = require_owned(request, portfolio_id)
    from trading.services.order_router import OPEN_ORDER_STATUSES

    orders = (
        portfolio.trades.filter(status__in=OPEN_ORDER_STATUSES)
        .select_related("stock")
        .order_by("-created_at")
    )
    rows = (
        [
            format_et(order.created_at, "%Y-%m-%d %H:%M:%S"),
            order.stock.ticker,
            order.trade_type,
            order.order_type,
            order.quantity,
            order.limit_price if order.limit_price is not None else "",
            order.stop_price if order.stop_price is not None else "",
            order.order_value if order.order_value is not None else "",
            order.time_in_force,
            order.status,
            order.source,
        ]
        for order in orders
    )
    today = _today_et().isoformat()
    return _csv_response(
        f"open-orders-{_csv_slug(portfolio.name)}-{today}.csv",
        (
            "placed_at_et",
            "ticker",
            "side",
            "order_type",
            "quantity",
            "limit_price",
            "stop_price",
            "order_value",
            "time_in_force",
            "status",
            "source",
        ),
        rows,
        window=today,
    )


@login_required
def account_export_fills(request, portfolio_id: int):
    """Every fill in the book as CSV, optionally bounded by ?from/?to."""
    portfolio = require_owned(request, portfolio_id)
    start, end = _export_window(request)
    trades = portfolio.trades.filter(quantity__gt=0).select_related("stock")
    trades = _window_filter(trades, "created_at", start, end).order_by("-created_at")
    rows = (
        [
            format_et(t.filled_at or t.created_at, "%Y-%m-%d %H:%M:%S"),
            t.stock.ticker,
            t.trade_type,
            t.order_type,
            t.quantity,
            t.filled_quantity,
            t.price if t.price is not None else "",
            t.filled_price if t.filled_price is not None else "",
            t.order_value if t.order_value is not None else "",
            t.commission,
            t.slippage_bps if t.slippage_bps is not None else "",
            t.status,
            t.source,
        ]
        for t in trades
    )
    return _csv_response(
        f"fills-{_csv_slug(portfolio.name)}{_window_suffix(start, end)}.csv",
        (
            "filled_at_et",
            "ticker",
            "side",
            "order_type",
            "quantity",
            "filled_quantity",
            "price",
            "filled_price",
            "order_value",
            "commission",
            "slippage_bps",
            "status",
            "source",
        ),
        rows,
        window=_window_label(start, end),
    )


# ---------------------------------------------------------------------------
# /signals/
# ---------------------------------------------------------------------------


#: Rows rendered per signals table before the "show more" link.  The page
#: used to slice 50 pending / 20 executed with no way to reach the rest.
SIGNALS_PENDING_PAGE = 50
SIGNALS_EXECUTED_PAGE = 20
SIGNALS_MAX_ROWS = 500


def _row_limit(request, name: str, default: int) -> int:
    """A bounded ``?pending_limit=`` page size; junk falls back to the default."""
    try:
        value = int(request.GET.get(name) or default)
    except (TypeError, ValueError):
        return default
    return max(default, min(value, SIGNALS_MAX_ROWS))


@login_required
def signals(request):
    """Pending signals and the momentum ranking that produced them."""
    settings_obj = SystemSettings.get_settings()
    pending_qs = TradingSignal.objects.filter(is_executed=False)
    executed_qs = TradingSignal.objects.filter(is_executed=True)
    pending_total = pending_qs.count()
    executed_total = executed_qs.count()
    pending_limit = _row_limit(request, "pending_limit", SIGNALS_PENDING_PAGE)
    executed_limit = _row_limit(request, "executed_limit", SIGNALS_EXECUTED_PAGE)
    pending = list(
        pending_qs.select_related("stock").order_by("-created_at")[:pending_limit]
    )
    executed = list(
        executed_qs.select_related("stock").order_by("-executed_at")[:executed_limit]
    )
    # The batch buttons act on the whole queue, not on the rows on screen, so
    # their counts come from the database rather than from the sliced list.
    buy_total = pending_qs.filter(signal_type="BUY").count()
    sell_total = pending_qs.filter(signal_type="SELL").count()

    latest_date = MomentumScore.objects.order_by("-calculation_date").values_list(
        "calculation_date", flat=True
    ).first()
    ranking = []
    if latest_date:
        ranking = list(
            MomentumScore.objects.filter(calculation_date=latest_date)
            .select_related("stock")
            .order_by("-momentum_score")[:20]
        )

    shell = _shell(
        request,
        page="signals",
        title="Signals",
        chip=f"{pending_total} pending · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{pending_total}</b> pending · <b>{executed_total}</b> executed"
        ),
        statusbar_right=(
            f"Ranking as of <b>{latest_date}</b>" if latest_date else "No ranking yet"
        ),
    )
    buy_count = sum(1 for s in pending if s.signal_type == "BUY")
    sell_count = sum(1 for s in pending if s.signal_type == "SELL")
    # "Generate signals" runs a full cycle with force=True, which bypasses the
    # auto-trading switch and the interval gate — it can place orders even when
    # auto-trading is off.  The confirm says so and counts what is queued.
    book_name = (shell.get("current_account") or {}).get("name") or "the active book"
    queued = (
        f"{pending_total} pending signal{'s' if pending_total != 1 else ''} "
        f"({buy_total} buy, {sell_total} sell)"
    )
    generate_confirm = (
        f"Generate signals now? This runs a full strategy cycle and may place orders in "
        f"{book_name}. "
        + (
            f"{queued} will be replaced."
            if settings_obj.auto_unpend_signals
            else f"{queued} stay queued."
        )
    )
    pending_more = max(0, pending_total - len(pending))
    executed_more = max(0, executed_total - len(executed))
    pending_next = min(pending_limit + SIGNALS_PENDING_PAGE, SIGNALS_MAX_ROWS)
    executed_next = min(executed_limit + SIGNALS_EXECUTED_PAGE, SIGNALS_MAX_ROWS)
    # The recalculate confirm names how many tickers the run will score, so the
    # operator knows the size of the job before it starts.
    active_stock_count = Stock.objects.filter(is_active=True).count()
    shell.update(
        {
            "pending": pending,
            "pending_count": len(pending),
            "pending_total": pending_total,
            "executed": executed,
            "executed_count": len(executed),
            "executed_total": executed_total,
            "ranking": ranking,
            "ranking_date": latest_date,
            "buy_count": buy_count,
            "sell_count": sell_count,
            "buy_total": buy_total,
            "sell_total": sell_total,
            "pending_more": pending_more,
            "executed_more": executed_more,
            "pending_more_url": (
                f"?pending_limit={pending_next}&executed_limit={executed_limit}"
            ),
            "executed_more_url": (
                f"?pending_limit={pending_limit}&executed_limit={executed_next}"
            ),
            "generate_confirm": generate_confirm,
            "active_stock_count": active_stock_count,
        }
    )
    return render(request, "ui/signals.html", shell)


# ---------------------------------------------------------------------------
# /universe/
# ---------------------------------------------------------------------------

#: Rows per page on /universe/.  The page used to render every ticker at once
#: (551 rows, 882 KB of HTML, 1,692 buttons), so the filter chips and the
#: search box moved server-side and the table is paged like /activity/.
UNIVERSE_PAGE_SIZE = 100
UNIVERSE_STATES = ("all", "active", "stale", "inactive")


@login_required
def universe(request):
    """The tradable universe with real price freshness per ticker."""
    settings_obj = SystemSettings.get_settings()
    # One query for the stock list plus each ticker's last bar.  The old shape
    # ran three: the stock list, a GROUP BY MAX(date) over the whole PriceData
    # table, and a second pass that pulled ~9 rows per ticker to find the one
    # that matched.  A correlated subquery per stock is an index lookup on
    # (stock, date) and returns exactly one row per ticker.
    last_bar = PriceData.objects.filter(stock=OuterRef("pk")).order_by("-date")
    stocks = list(
        Stock.objects.annotate(
            last_date=Subquery(last_bar.values("date")[:1]),
            last_close=Subquery(last_bar.values("close")[:1]),
        ).order_by("-is_active", "ticker")
    )

    rows = []
    # V8's reference tickers are a production input: ``delete_stock`` refuses
    # them, so the row must not offer a Remove button that can only fail.
    from trading.services.strategy_v8 import REFERENCE_TICKERS

    for stock in stocks:
        row = (
            {"close": stock.last_close, "date": stock.last_date}
            if stock.last_date is not None
            else None
        )
        stale = (row["date"] < timezone.now().date() - timedelta(days=4)) if row else True
        # One state per ticker, shared by the badge, the data-state filter and
        # the chip counts.  They used to disagree: the badge said Inactive for
        # a stale inactive name while data-state said stale, and the chips
        # counted is_active and stale independently so they summed past the
        # total.
        if not stock.is_active:
            state = "inactive"
        elif stale:
            state = "stale"
        else:
            state = "active"
        rows.append(
            {
                "id": stock.id,
                "ticker": stock.ticker,
                "name": stock.name or stock.ticker,
                "name_short": (
                    (stock.name or stock.ticker)[:29] + "\u2026"
                    if len(stock.name or stock.ticker) > 30
                    else (stock.name or stock.ticker)
                ),
                "sector": stock.sector or "—",
                "is_active": stock.is_active,
                "close": money(row["close"]) if row else "—",
                "as_of": row["date"].isoformat() if row else None,
                "stale": stale,
                "state": state,
                # The filter text is the same for every render of a row;
                # computing it here keeps the 627-row loop from re-running
                # filters per request.  The three action URLs are only needed
                # for the page that is actually rendered, so they are added
                # after pagination (551 rows × 3 reverses was ~100 ms).
                "data_name": f"{stock.ticker} {stock.name or stock.ticker} {stock.sector or '\u2014'}".lower(),
                "locked": stock.ticker in REFERENCE_TICKERS,
            }
        )

    counts = {"active": 0, "stale": 0, "inactive": 0}
    for r in rows:
        counts[r["state"]] += 1

    # The chips and the search box are links/GET params now: a chip's count is
    # the number of rows that filter returns, and the table only renders one
    # page of them.  ``rows`` stays the full list so the counts, the status bar
    # and the discover panel's tracked-ticker list still cover the universe.
    state = request.GET.get("state", "all")
    if state not in UNIVERSE_STATES:
        state = "all"
    q = (request.GET.get("q") or "").strip()
    needle = q.lower()
    filtered = [
        r
        for r in rows
        if (state == "all" or r["state"] == state)
        and (not needle or needle in r["data_name"])
    ]
    paginator = Paginator(filtered, UNIVERSE_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    for r in page_obj.object_list:
        r["refresh_url"] = reverse("trading:refresh_stock", args=[r["ticker"]])
        r["toggle_url"] = reverse("trading:toggle_stock_status", args=[r["ticker"]])
        r["delete_url"] = reverse("trading:delete_stock", args=[r["ticker"]])

    def _state_url(value: str) -> str:
        params = {}
        if value != "all":
            params["state"] = value
        if q:
            params["q"] = q
        return "?" + urlencode(params) if params else "?"

    # The pager carries the filters, minus the page number and minus the empty
    # fields (a bare ?state=active reads better than ?state=active&q=).
    query_base = urlencode(
        {
            key: value
            for key, value in (("state", state if state != "all" else ""), ("q", q))
            if value
        }
    )

    shell = _shell(
        request,
        page="universe",
        title="Universe",
        chip=f"{len(rows)} tickers · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{counts['active']}</b> active · "
            f"<b>{counts['stale']}</b> stale · "
            f"<b>{counts['inactive']}</b> inactive"
        ),
        statusbar_right=f"<b>{len(rows)}</b> tracked",
    )
    shell.update(
        {
            "rows": page_obj.object_list,
            "row_count": len(rows),
            "active_count": counts["active"],
            "stale_count": counts["stale"],
            "inactive_count": counts["inactive"],
            "state": state,
            "q": q,
            "state_chips": [
                {
                    "value": value,
                    "label": label,
                    "count": count,
                    "url": _state_url(value),
                }
                for value, label, count in (
                    ("all", "All", len(rows)),
                    ("active", "Active", counts["active"]),
                    ("stale", "Stale", counts["stale"]),
                    ("inactive", "Inactive", counts["inactive"]),
                )
            ],
            "page_obj": page_obj,
            "page_start": page_obj.start_index(),
            "page_end": page_obj.end_index(),
            "total": len(filtered),
            "query_base": query_base,
            "filtered": bool(state != "all" or q),
            # refresh_all_stocks walks every is_active stock, stale or fresh, so
            # the confirm counts that flag rather than the Active filter chip.
            "enabled_count": sum(1 for r in rows if r["is_active"]),
            "add_url": reverse("trading:add_custom_stock"),
            "discover_url": reverse("trading:discover_market_momentum"),
            # The discover panel pre-unticks names already tracked.
            "tracked_tickers": [r["ticker"] for r in rows],
        }
    )
    return render(request, "ui/universe.html", shell)


# ---------------------------------------------------------------------------
# /how/ — the mechanism, rendered from the live replay
# ---------------------------------------------------------------------------

@login_required
def how(request):
    """The mechanism, rendered from the live V8 regime and the published audits.

    Nothing on this page is a literal: the vote, the vol scale, the gross
    ceiling and the rebalance log come from ``_v8_regime_context`` (the same
    display regime the desk reads) and the friction ladder from the published
    audit table in ``services/v8_friction.py``.
    """
    from trading.services import v8_flat, v8_friction, v8_opportunity
    from trading.views import _dashboard_context

    ctx = _dashboard_context(request)
    main_portfolio = ctx["main_portfolio"]
    settings_obj = ctx["system_settings"]
    display_regime = ctx["market_regime_data"]

    # V8 has no rungs and no vol ladder: its regime is an 11-window SPY vote
    # that scales gross.
    v8 = _v8_regime_context(display_regime)

    status = (display_regime.get("status") or "DATA_PENDING").upper()
    regime_name = REGIME_LABELS.get(status, "Data pending")

    vol20 = _num(display_regime.get("qqq_vol20"))
    close = _num(display_regime.get("qqq_close"))
    slow = _num(display_regime.get("qqq_sma200"))

    sma_distance = None
    if close is not None and slow:
        sma_distance = (close / slow - 1.0) * 100.0

    # --- the book ------------------------------------------------------------
    equity = _dec(main_portfolio.total_value) if main_portfolio else Decimal("0")
    positions = ctx["active_positions"]
    gross = Decimal("0")
    if equity:
        gross = ctx["total_positions_val"] / equity
    top = positions[0] if positions else None
    top_weight = None
    if top is not None and equity:
        top_weight = Decimal(str(top.current_value)) / equity * 100

    portfolio_name = (getattr(main_portfolio, "name", "") or "Core").strip()
    next_eval = shell_decision_time()
    # The signal is the completed session's close, but the order is a MARKET
    # order sent by the daemon's next cycle while the regular session is open:
    # ``AutoTraderService.should_run`` gates on ``market_hours_only`` and
    # ``execution_interval_minutes``, and ``OrderRouterService.rebalance``
    # submits ``order_type="MARKET"``.  The page must not promise a next-open
    # limit fill that the execution path never places.
    fill_interval = max(1, int(settings_obj.execution_interval_minutes or 15))
    fill_when = _cycle_control(settings_obj, _market_clock())["next_text"]
    top_qty = qty(top.quantity) if top is not None else None
    top_ticker = top.stock.ticker if top is not None else None
    top_weight_text = f"{top_weight:.1f}%" if top_weight is not None else None
    gross_text = f"{gross:.2f}\u00d7" if equity else None

    # --- the four steps of the loop -----------------------------------------
    as_of = _parse_date(display_regime.get("as_of"))
    as_of_text = (
        f"{as_of.day} {as_of.strftime('%b')}" if as_of is not None else "\u2014"
    )

    flow = [
        {
            "n": 1,
            "title": "Read",
            "question": (
                f"Every close in the universe, and SPY's {v8['window_count']} averages."
            ),
            "value": as_of_text,
        },
        {
            "n": 2,
            "title": "Decide",
            "question": (
                f"How many of SPY's {v8['window_count']} windows is the index above?"
            ),
            "value": v8["vote_text"],
        },
        {
            "n": 3,
            "title": "Target",
            "question": "The top names by momentum, scaled by vote and vol.",
            "value": v8["gross_text"],
        },
        {
            "n": 4,
            "title": "Fill",
            "question": "When it actually happens.",
            "value": fill_when,
        },
    ]

    distance_text = (
        f"{sma_distance:+.2f}%" if sma_distance is not None else "\u2014"
    )

    shell = _shell(
        request,
        page="how",
        title="How it works",
        chip=f"{_strategy_label(settings_obj.strategy)} \u00b7 the mechanism",
        statusbar_left=(
            f"{_strategy_label(settings_obj.strategy)} \u00b7 "
            f"<b>{regime_name}</b> \u00b7 {len(positions)} "
            f"position{'s' if len(positions) != 1 else ''}"
        ),
        statusbar_right=f"Next evaluation <b>{next_eval}</b>",
    )
    shell.update(
        {
            "portfolio_name": portfolio_name,
            "top": top,
            "top_qty": top_qty,
            "top_ticker": top_ticker,
            "top_weight_text": top_weight_text,
            "gross": gross,
            "gross_text": gross_text,
            "next_eval": next_eval,
            "fill_interval": fill_interval,
            "fill_when": fill_when,
            "flow": flow,
            "v8": v8,
            "regime_name": regime_name,
            "regime_status": status,
            "vol20": vol20,
            "distance_text": distance_text,
            "sma_distance": sma_distance,
            "friction": v8_friction.FRICTION_SCENARIOS,
            "flat": v8_flat,
            "opportunity": v8_opportunity,
            "plan_bar": v8_friction.PLAN_REQUIRED_CAGR_PCT,
            "replay_sessions": v8_friction.REPLAY_SESSIONS,
            "turnover": v8_friction.TURNOVER_X_NAV,
        }
    )
    return render(request, "ui/how.html", shell)


# ---------------------------------------------------------------------------
# /help/ — the first-run checklist, the glossary and the FAQ
# ---------------------------------------------------------------------------


@login_required
def help_page(request):
    """Plain-language help: first run, glossary, FAQ, do / don't.

    Every term here is one the UI actually prints (vote, gross, rebalance
    grid, kill switch, promotion gate).  The simplified ELI5 copy stays inside
    ``.e5-simp`` spans, which the stylesheet only shows while developer mode
    and ELI5 are both on.  The anchors (``#start``, ``#glossary``, ``#faq``,
    ``#rules``, ``#broker``, ``#accounts``, ``#promotion``) are what the
    ``?err=`` flash lines link to.
    """
    settings_obj = SystemSettings.get_settings()
    shell = _shell(
        request,
        page="help",
        title="Help",
        chip="First run \u00b7 glossary \u00b7 FAQ",
        statusbar_left="Help <b>glossary</b> \u00b7 <b>FAQ</b> \u00b7 <b>first run</b>",
        statusbar_right="ELI5 copy is <b>developer-only</b>",
    )
    shell.update(
        {
            "strategy_label": _strategy_label(settings_obj.strategy),
            "paper": _is_paper(get_active_account(request)),
        }
    )
    return render(request, "ui/help.html", shell)


@login_required
@require_POST
def tour_done(request):
    """Dismiss the first-run checklist on the desk (session pref)."""
    stored = dict(request.session.get("ui_prefs") or {})
    stored["tour"] = "done"
    request.session["ui_prefs"] = stored
    request.session.modified = True
    return redirect("ui:desk")


# ---------------------------------------------------------------------------
# /digest/ — the scheduled digest: preview, schedule and delivery log (E12)
# ---------------------------------------------------------------------------

#: ``?err=<code>`` on /digest/ — why the test send did not go out.
_DIGEST_ERRORS = {
    "failed": "The test digest could not be sent. The delivery log below has the error.",
    "no_recipient": (
        "No recipient: set one in Settings, or give a superuser an email address."
    ),
    "skipped": (
        "Nothing was sent: the digest is disabled, in quiet hours, or already "
        "sent for this slot."
    ),
}

#: Weekday names for the weekly digest (0 = Monday, matching ``date.weekday``).
_DIGEST_WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


@login_required
def changelog_page(request):
    """What's new: the release notes for each shipped version.

    The notes live in ``CHANGELOG.md`` at the repo root and are rendered as
    plain text so the page never depends on a markdown library being present.
    """
    from pathlib import Path

    notes = ""
    changelog_path = Path(django_settings.BASE_DIR) / "CHANGELOG.md"
    if changelog_path.exists():
        notes = changelog_path.read_text(encoding="utf-8")
    else:
        notes = "No changelog found."

    shell = _shell(
        request,
        page="changelog",
        title="What's new",
        chip="Release notes",
        statusbar_left="Changelog · release notes",
        statusbar_right="",
    )
    shell.update({"changelog": notes})
    return render(request, "ui/changelog.html", shell)


@login_required
def digest_page(request):
    """The digest preview, the schedule and the delivery log.

    The preview is the exact text the email carries — built from the same
    ``build_digest`` payload the sender uses — so what is on screen is what
    lands in the inbox.  Nothing here sends on its own: the scheduled send is
    the daemon's worker, and the button below is an explicit test.
    """
    from trading.models import DigestDelivery
    from trading.services import digest

    settings_obj = SystemSettings.get_settings()
    period = (request.GET.get("period") or "").strip().lower()
    if period not in (digest.PERIOD_DAILY, digest.PERIOD_WEEKLY):
        period = str(settings_obj.digest_frequency or digest.PERIOD_DAILY)
    now = timezone.now()
    payload = digest.build_digest(period, now=now)
    recipient = digest.default_recipient()
    quiet_start = int(settings_obj.digest_quiet_start_hour) % 24
    quiet_end = int(settings_obj.digest_quiet_end_hour) % 24
    next_slot = digest.next_slot(now, settings_obj)
    weekday = int(settings_obj.digest_weekday) % 7
    deliveries = list(DigestDelivery.objects.order_by("-created_at", "-id")[:20])
    err = (request.GET.get("err") or "").strip()
    shell = _shell(
        request,
        page="digest",
        title="Digest",
        chip="Scheduled email · preview",
        statusbar_left=(
            f"digest <b>{'on' if settings_obj.digest_enabled else 'off'}</b> · "
            f"next <b>{format_et(next_slot, '%a %d %b %H:%M')}</b>"
        ),
        statusbar_right=f"recipient <b>{recipient or '—'}</b>",
    )
    shell.update(
        {
            "digest_enabled": bool(settings_obj.digest_enabled),
            "digest_period": period,
            "digest_frequency": str(
                settings_obj.digest_frequency or digest.PERIOD_DAILY
            ),
            "digest_hour_et": int(settings_obj.digest_hour_et) % 24,
            "digest_weekday": weekday,
            "digest_weekday_name": _DIGEST_WEEKDAYS[weekday],
            "digest_recipient": recipient,
            "digest_recipient_configured": bool(
                (settings_obj.digest_recipient or "").strip()
            ),
            "quiet_start": quiet_start,
            "quiet_end": quiet_end,
            "quiet_active": digest.quiet_hours_active(now, settings_obj),
            "digest_due": digest.digest_due(now, settings_obj),
            "next_slot": next_slot,
            "preview_subject": digest.subject_for(payload),
            "preview_text": digest.render_text(payload),
            "deliveries": deliveries,
            "flash_sent": bool(request.GET.get("sent")),
            "flash_error": _DIGEST_ERRORS.get(err, ""),
        }
    )
    return render(request, "ui/digest.html", shell)


@login_required
@require_POST
def digest_send_test(request):
    """Send one test digest now — the only send the page can trigger."""
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Staff only.")
    from trading.services import digest

    result = digest.send_digest(digest.PERIOD_TEST, force=True)
    status = result.get("status")
    if status == "sent":
        return redirect(f"{reverse('ui:digest')}?sent=1")
    if status == "skipped":
        reason = result.get("reason") or "skipped"
        return redirect(f"{reverse('ui:digest')}?err={reason}")
    return redirect(f"{reverse('ui:digest')}?err=failed")


# ---------------------------------------------------------------------------
# /compare/ — V8 vs V9: the published comparison and the promotion gate
# ---------------------------------------------------------------------------

#: ``?err=<code>`` on /compare/ — the promotion gate's refusals.
_COMPARE_ERRORS = {
    "blocked": (
        "V9 was not promoted: the promotion gate is closed. Fix the blockers "
        "listed below first."
    ),
    "phrase": "V9 was not promoted: type the confirmation phrase exactly as shown.",
    "override": (
        "V9 was not promoted: the pre-registered forward test has not reached "
        "its decision point. Tick the override to promote anyway."
    ),
}


def _compare_flash(request) -> str:
    """Success line for ``?promoted=1`` / ``?rolledback=1`` on /compare/."""
    if request.GET.get("promoted"):
        return (
            "V9 is now the live strategy. It trades its own isolated paper book; "
            "roll back to V8 at any time from this page."
        )
    if request.GET.get("rolledback"):
        return "V9 was rolled back to V8. V8 is the production book again."
    return ""


@login_required
def compare(request):
    """V8 vs V9 — the published backtest, the binding bar and the promotion gate.

    Every number is the published research (``services/v9_compare``), not a
    live recomputation, and the page says so.  The promotion controls read
    ``v9_compare.promotion_state`` — the same blockers the autotrader enforces
    at cycle time.
    """
    from trading.services import v9_compare

    settings_obj = SystemSettings.get_settings()
    state = v9_compare.promotion_state(settings_obj)
    gate = state["forward"]
    shell = _shell(
        request,
        page="compare",
        title="V8 vs V9",
        chip=f"{_strategy_label(settings_obj.strategy)} \u00b7 the comparison",
        statusbar_left=(
            f"V8 <b>production</b> \u00b7 V9 <b>candidate \u00b7 paper</b> \u00b7 "
            f"V9 flag <b>{'on' if settings_obj.v9_enabled else 'off'}</b>"
        ),
        statusbar_right=(
            f"Forward test <b>{gate['sessions']} / {gate['decision_sessions']} "
            "sessions</b>"
        ),
    )
    shell.update(
        {
            "v8": v9_compare.V8_HEADLINE,
            "v9": v9_compare.V9_HEADLINE,
            "bar": v9_compare.BAR,
            "knobs": v9_compare.KNOBS,
            "state": state,
            "flash_ok": _compare_flash(request),
            "flash_error": _COMPARE_ERRORS.get(request.GET.get("err"), ""),
            "flash_help_url": _flash_help(request.GET.get("err"))[0],
            "flash_help_label": _flash_help(request.GET.get("err"))[1],
        }
    )
    return render(request, "ui/compare.html", shell)


@login_required
@require_POST
def compare_promote(request):
    """Promote V9 to the live strategy — only on an explicit operator decision.

    Three locks, all required: the promotion gate is open (flag on, isolated
    paper book, not broker-connected), the operator typed the exact phrase,
    and — while the pre-registered forward test has not reached its decision
    point — the override box is ticked.  Nothing here is automatic.
    """
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Staff only.")
    from trading.services import v9_compare

    settings_obj = SystemSettings.get_settings()
    state = v9_compare.promotion_state(settings_obj)
    if state["blockers"]:
        return redirect(f"{reverse('ui:compare')}?err=blocked")
    if (request.POST.get("phrase") or "").strip() != v9_compare.PROMOTE_PHRASE:
        return redirect(f"{reverse('ui:compare')}?err=phrase")
    if state["needs_override"] and request.POST.get("override") != "on":
        return redirect(f"{reverse('ui:compare')}?err=override")
    if settings_obj.strategy != "v9":
        settings_obj.strategy = "v9"
        settings_obj.save(update_fields=["strategy", "updated_at"])
        AutomationLog.objects.create(
            action="STRATEGY_SWITCH",
            status="SUCCESS",
            details=(
                "V9 promoted to the live strategy by the operator on /compare/ "
                f"(forward test {state['forward']['sessions']} sessions in)."
            ),
        )
    return redirect(f"{reverse('ui:compare')}?promoted=1")


@login_required
@require_POST
def compare_rollback(request):
    """One-click rollback: V9 -> V8.  Always allowed, never gated."""
    if not request.user.is_staff:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Staff only.")
    settings_obj = SystemSettings.get_settings()
    if settings_obj.strategy != "v8":
        settings_obj.strategy = "v8"
        settings_obj.save(update_fields=["strategy", "updated_at"])
        AutomationLog.objects.create(
            action="STRATEGY_SWITCH",
            status="SUCCESS",
            details="V9 rolled back to V8 by the operator on /compare/.",
        )
    return redirect(f"{reverse('ui:compare')}?rolledback=1")


# ---------------------------------------------------------------------------
# /simulator/
# ---------------------------------------------------------------------------


def _require_dev_tool(request, name: str) -> None:
    """404 a page whose developer tool is switched off.

    Hiding the sidebar link is not a gate: a bookmark, a history entry or a
    pasted URL still reaches the route.  Developer mode is the master switch
    and each tool has its own toggle, so both have to be on.
    """
    if not dev_tool_enabled(request, name):
        raise Http404(f"{name} is a developer tool and is switched off")


@login_required
def simulator(request):
    _require_dev_tool(request, "simulator")
    settings_obj = SystemSettings.get_settings()
    runs = list(SimulationRun.visible_to(request.user).order_by("-created_at")[:25])
    # V10.1 was retired on 2026-12-25, so the simulator replays V8 (the live
    # book) and, behind the v9_enabled flag, the V9 paper candidate.  The
    # panel is the research CSV when it is staged, else the live book's own
    # DB panel; ``panel_source()`` says which one was read.
    from .services import v8_simulator

    v8_source = v8_simulator.panel_source()
    v8_available = v8_source is not None
    v8_bounds = None
    if v8_available:
        try:
            v8_bounds = v8_simulator.bounds()
        except ValueError:
            v8_available = False
            v8_source = None
    engines = "V8" if v8_available else "V8 (panel unavailable)"
    shell = _shell(
        request,
        page="simulator",
        title="Simulator",
        chip=f"{engines} simulator · replay",
        statusbar_left=f"<b>{len(runs)}</b> saved run{'s' if len(runs) != 1 else ''}",
        statusbar_right=f"{engines} replay · stored price history",
    )
    shell.update(
        {
            "runs": runs,
            "run_count": len(runs),
            "strategy_label": _strategy_label(settings_obj.strategy),
        }
    )
    from .views import _stored_price_bounds

    # The date inputs and the note follow the V8 panel when it is available;
    # the stored-bar bounds are only a fallback so the page still renders.
    bounds = v8_bounds or _stored_price_bounds()
    # The form's default duration is 60 calendar days, so the default start has
    # to sit 59 days before the last stored bar: the window then ends on
    # bounds["max"] instead of stopping 30 days short of the newest data.
    default_start = bounds["max"] - timedelta(days=59)
    if default_start < bounds["min"]:
        default_start = bounds["min"]
    default_days = 60
    default_capital = 250000
    # "Re-run" on a saved row links back here with that run's window, so the
    # form opens prefilled instead of making the operator retype the dates.
    raw_start = (request.GET.get("start") or "").strip()
    if raw_start:
        try:
            picked = date.fromisoformat(raw_start)
        except ValueError:
            picked = None
        if picked and bounds["min"] <= picked <= bounds["max"]:
            default_start = picked
    raw_days = (request.GET.get("days") or "").strip()
    if raw_days.isdigit():
        default_days = max(1, min(3650, int(raw_days)))
    raw_capital = (request.GET.get("capital") or "").strip()
    if raw_capital.isdigit():
        default_capital = max(1000, min(100_000_000, int(raw_capital)))
    shell["default_start"] = default_start.isoformat()
    shell["default_days"] = default_days
    shell["default_capital"] = default_capital
    shell["bounds"] = bounds
    # V8 replays the research CSV panel, not the DB price table, so its window
    # bounds come from the panel's own dates.  The panel is ~10 s to read, so
    # only the date columns are scanned (cached) and only when it is staged.
    shell["v8_available"] = v8_available
    shell["v8_source"] = v8_source
    shell["v8_bounds"] = v8_bounds
    # The four V8 stress scenarios are windows on the published 2017-2025
    # curve, so they are only offered when the research CSV panel is staged.
    shell["v8_scenarios"] = (
        v8_simulator.scenario_list() if v8_simulator.scenarios_available() else []
    )
    # V9 is the paper candidate: the selector only offers it while the flag is on.
    shell["v9_enabled"] = bool(settings_obj.v9_enabled)
    # "Re-run" on a saved V9 row carries the strategy so the form opens on it.
    raw_strategy = (request.GET.get("strategy") or "").strip().lower()
    shell["default_strategy"] = (
        "v9" if raw_strategy == "v9" and shell["v9_enabled"] else "v8"
    )
    return render(request, "ui/simulator.html", shell)


def _saved_run_payload(run) -> dict:
    """Rebuild the simulator result shape from a stored ``SimulationRun``.

    The run row keeps the curve and the trade log but not the derived ratios,
    so CAGR is recomputed from the stored dates and Sharpe/Sortino come back as
    ``None`` (the page prints a dash rather than inventing a number).
    """
    try:
        curve = json.loads(run.equity_curve_json or "[]")
    except (TypeError, ValueError):
        curve = []
    try:
        trades = json.loads(run.trade_log_json or "[]")
    except (TypeError, ValueError):
        trades = []
    initial = float(run.initial_capital or 0)
    final = float(run.final_equity or 0)
    total_return = float(run.total_return_pct or 0)
    benchmark = float(run.benchmark_return_pct or 0)
    days = (run.end_date - run.start_date).days if run.start_date and run.end_date else 0
    cagr = None
    if days > 0 and initial > 0 and final > 0:
        cagr = round(((final / initial) ** (365.25 / days) - 1) * 100, 2)
    return {
        "simulation_id": run.id,
        "name": run.name,
        "strategy": run.strategy,
        "initial_capital": initial,
        "final_equity": final,
        "total_return_pct": total_return,
        "total_return_usd": round(final - initial, 2),
        "benchmark_return_pct": benchmark,
        "alpha_pct": round(total_return - benchmark, 2),
        "win_rate_pct": float(run.win_rate_pct or 0),
        "total_trades": run.total_trades,
        "winning_trades": run.winning_trades,
        "losing_trades": run.losing_trades,
        "max_drawdown_pct": float(run.max_drawdown_pct or 0),
        "cagr_pct": cagr,
        "sharpe": None,
        "sortino_ratio": None,
        "duration_days": run.duration_days,
        "end_date": run.end_date.isoformat() if run.end_date else "",
        "equity_curve": curve,
        "trade_log": trades,
    }


@login_required
def simulator_run(request, run_id: int):
    """One saved simulation in the shape the simulator result panel renders."""
    _require_dev_tool(request, "simulator")
    run = get_object_or_404(SimulationRun.visible_to(request.user), pk=run_id)
    return JsonResponse({"success": True, "result": _saved_run_payload(run)})


@login_required
@require_POST
def simulator_run_delete(request, run_id: int):
    """Delete one saved simulation run (the saved-runs table's Delete button)."""
    _require_dev_tool(request, "simulator")
    run = get_object_or_404(SimulationRun.visible_to(request.user), pk=run_id)
    name = run.name
    run.delete()
    return JsonResponse({"success": True, "message": f"Deleted {name}."})


#: Columns of the saved-run CSV, in the order the result table shows them.
SIM_TRADE_CSV_COLUMNS = (
    "exit_date",
    "entry_date",
    "ticker",
    "shares",
    "buy_price",
    "sell_price",
    "pnl",
    "pnl_pct",
    "reason",
)


@login_required
def simulator_run_export(request, run_id: int):
    """Download a saved run's trade log as CSV."""
    _require_dev_tool(request, "simulator")
    run = get_object_or_404(SimulationRun.visible_to(request.user), pk=run_id)
    payload = _saved_run_payload(run)
    rows = (
        [
            trade.get("exit_date") or trade.get("date") or "",
            trade.get("entry_date") or "",
            trade.get("ticker") or "",
            trade.get("shares") or trade.get("quantity") or 0,
            trade.get("buy_price") or 0,
            trade.get("sell_price") or 0,
            trade.get("pnl") or 0,
            trade.get("pnl_pct") or 0,
            trade.get("reason") or "",
        ]
        for trade in payload["trade_log"]
    )
    return _csv_response(f"sim-{run.id}-trades.csv", SIM_TRADE_CSV_COLUMNS, rows)


@login_required
def simulator_export(request):
    """Every saved simulation run as one CSV row (the per-run trade log is
    ``simulator_run_export``)."""
    _require_dev_tool(request, "simulator")
    runs = SimulationRun.visible_to(request.user).order_by("-created_at")
    rows = (
        [
            run.id,
            run.name,
            run.strategy,
            run.start_date.isoformat() if run.start_date else "",
            run.end_date.isoformat() if run.end_date else "",
            run.duration_days,
            run.initial_capital,
            run.final_equity,
            run.total_return_pct,
            run.benchmark_return_pct,
            run.win_rate_pct,
            run.total_trades,
            run.winning_trades,
            run.losing_trades,
            run.max_drawdown_pct,
            format_et(run.created_at, "%Y-%m-%d %H:%M:%S"),
        ]
        for run in runs
    )
    today = _today_et().isoformat()
    return _csv_response(
        f"simulator-runs-{today}.csv",
        (
            "run_id",
            "name",
            "strategy",
            "start_date",
            "end_date",
            "duration_days",
            "initial_capital",
            "final_equity",
            "total_return_pct",
            "benchmark_return_pct",
            "win_rate_pct",
            "total_trades",
            "winning_trades",
            "losing_trades",
            "max_drawdown_pct",
            "created_at_et",
        ),
        rows,
        window=today,
    )


# ---------------------------------------------------------------------------
# /settings/
# ---------------------------------------------------------------------------


def _effective_risk_limits(settings_obj) -> list[dict]:
    """The limits the risk gate will actually enforce for the active strategy.

    ``RiskGatekeeper`` never reads the settings row verbatim: V8 raises the
    margin ceiling and both per-name caps to its own engine limits (3.50x
    gross, 3.50x / top_n per name) when the stored settings are lower.
    Settings shows the raw numbers, so this spells out the numbers that
    actually bind.
    """
    margin = _dec(getattr(settings_obj, "max_portfolio_margin_ratio", None), "1.00")
    weight = _dec(getattr(settings_obj, "max_position_pct_portfolio", None), "30")
    cap = _dec(getattr(settings_obj, "max_capital_per_stock", None), "0")

    from trading.services.strategy_v8 import V8Config

    cfg = V8Config()
    if str(getattr(settings_obj, "strategy", "v8")).strip().lower() == "v9":
        from trading.services.strategy_v9 import DEFAULT_V9_CONFIG

        engine = "V9"
        ceiling = _dec(DEFAULT_V9_CONFIG.lev, "3.85")
        top_n = max(int(DEFAULT_V9_CONFIG.base.top_n or 1), 1)
    else:
        engine = "V8"
        ceiling = _dec(cfg.gross_ceiling, "3.50")
        top_n = max(int(cfg.top_n or 1), 1)
    per_name = ceiling / Decimal(top_n)
    gross = max(margin, ceiling)
    name_pct = max(weight, per_name * Decimal("100"))
    return [
        {
            "label": "Gross exposure ceiling",
            "value": f"{gross:.2f}\u00d7",
            "note": (
                f"{engine} engine cap is {ceiling:.2f}\u00d7 \u2014 Max margin ratio "
                f"({margin:.2f}\u00d7) only raises it when set higher."
            ),
        },
        {
            "label": "Per-name weight",
            "value": f"{name_pct:.1f}% of equity",
            "note": (
                f"{engine} engine cap is {per_name * 100:.1f}% "
                f"({ceiling:.2f}\u00d7 \u00f7 {top_n} names) \u2014 Max position weight "
                f"({weight:.1f}%) only raises it when set higher."
            ),
        },
        {
            "label": "Per-name dollar cap",
            "value": f"{per_name * 100:.1f}% of equity",
            "note": (
                f"{engine} engine cap \u2014 Max capital per stock ({money(cap)}) only "
                "raises it when set higher."
            ),
        },
    ]


@login_required
def settings(request):
    settings_obj = SystemSettings.get_settings()
    # The chrome used to say "paper" no matter what execution_mode was set to.
    mode_label = "Broker" if settings_obj.execution_mode == "broker" else "Paper"
    shell = _shell(
        request,
        page="settings",
        title="Settings",
        chip=f"{mode_label.lower()} · single operator",
        statusbar_left=(
            f"auto-trading <b>{'on' if settings_obj.auto_trading_enabled else 'off'}</b> · "
            f"kill switch <b>{'armed' if settings_obj.kill_switch_active else 'clear'}</b>"
        ),
        statusbar_right=f"Updated <b>{format_et(settings_obj.updated_at, '%d %b %H:%M')}</b>",
    )
    shell.update(
        {
            "settings": settings_obj,
            "execution_mode_label": mode_label,
            "strategy_label": _strategy_label(settings_obj.strategy),
            "effective_limits": _effective_risk_limits(settings_obj),
            "short_active": bool(settings_obj.short_selling_enabled),
            # V8 has no overnight book and is long-only; the overnight and short
            # controls are inert, so the template flags them as such.
            "settings_next": _settings_return(request),
            # E13: the typed phrase the Paper -> Broker switch requires.
            "live_confirm_phrase": LIVE_CONFIRM_PHRASE,
            # The V9 paper book picker: only isolated paper books are offered --
            # never the V8 target and never a broker-connected account.
            "v9_portfolios": _v9_book_choices(request, settings_obj),
        }
    )
    return render(request, "ui/settings.html", shell)


def _v9_book_choices(request, settings_obj) -> list:
    """Active, visible, non-broker portfolios that may host the V9 paper book."""
    from trading.services.order_router import _is_broker_connected

    books = owned_portfolios(request.user).filter(is_active=True).order_by("name")
    return [
        book
        for book in books
        if book.pk != settings_obj.target_portfolio_id
        and not _is_broker_connected(book)
    ]


def _settings_return(request) -> str:
    """Where Settings goes back to: the page it was opened from, else the desk.

    The account-menu link carries ``?next=``.  Anything that is not a same-host
    path, or that points back at Settings itself, falls back to the desk, so a
    pasted or hand-edited URL cannot bounce the user off-site or loop.
    """
    from django.utils.http import url_has_allowed_host_and_scheme

    nxt = (request.GET.get("next") or "").strip()
    if not nxt or not url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return reverse("ui:desk")
    if nxt.split("?", 1)[0].rstrip("/") == reverse("ui:settings").rstrip("/"):
        return reverse("ui:desk")
    return nxt


# ---------------------------------------------------------------------------
# /activity/ — the full audit trail (UI-C13)
# ---------------------------------------------------------------------------

#: Rows per page on /activity/.
ACTIVITY_PAGE_SIZE = 50

#: The statuses AutomationLog rows actually carry.
ACTIVITY_STATUSES = ("SUCCESS", "WARNING", "ERROR", "INFO")

#: Named action groups the page can filter to.  ``runs`` is what the accounts
#: page's run-history card lists, so its "Full history" link lands on the same
#: rows instead of the whole log.
ACTIVITY_GROUPS = {"runs": RUN_HISTORY_ACTIONS}


def _activity_filters(request) -> dict:
    """The /activity/ filter set, sanitised: junk falls back to "all"."""
    action = (request.GET.get("action") or "").strip()
    if action not in dict(AutomationLog.ACTION_CHOICES):
        action = ""
    status = (request.GET.get("status") or "").strip().upper()
    if status not in ACTIVITY_STATUSES:
        status = ""
    group = (request.GET.get("group") or "").strip()
    if group not in ACTIVITY_GROUPS:
        group = ""
    start, end = _export_window(request)
    q = (request.GET.get("q") or "").strip()[:100]
    return {
        "action": action,
        "status": status,
        "group": group,
        "from": start,
        "to": end,
        "q": q,
    }


def _activity_queryset(filters: dict):
    qs = AutomationLog.objects.all()
    if filters["action"]:
        qs = qs.filter(action=filters["action"])
    if filters["group"]:
        qs = qs.filter(action__in=ACTIVITY_GROUPS[filters["group"]])
    if filters["status"]:
        qs = qs.filter(status=filters["status"])
    qs = _window_filter(qs, "timestamp", filters["from"], filters["to"])
    if filters["q"]:
        qs = qs.filter(details__icontains=filters["q"])
    return qs.order_by("-timestamp", "-id")


@login_required
def activity(request):
    """The full audit trail: every AutomationLog row, filterable and paged."""
    filters = _activity_filters(request)
    qs = _activity_queryset(filters)
    paginator = Paginator(qs, ACTIVITY_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    rows = [
        {
            "id": log.id,
            "when": format_et(log.timestamp, "%d %b %Y %H:%M"),
            "action": log.get_action_display(),
            "action_key": log.action,
            "status": log.status.title(),
            "status_key": log.status,
            "details": log.redacted_details,
            "signals": log.signals_count,
            "trades": log.trades_count,
            "total_value": money(log.total_value),
        }
        for log in page_obj.object_list
    ]

    # The pager and the CSV link both carry the filters, minus the page number
    # and minus the empty form fields (a bare ?action=KILL_SWITCH reads better
    # than ?action=KILL_SWITCH&status=&from=&to=&q=).
    params = request.GET.copy()
    params.pop("page", None)
    query_base = urlencode(
        {key: value for key, value in params.items() if value}
    )
    export_url = reverse("ui:activity_export") + (f"?{query_base}" if query_base else "")
    # The run-history CSV (cycles, syncs, strategy runs) used to hang off the
    # accounts page's run-history panel; that page is gone, so the link lives
    # here next to the audit export and carries the same date window.
    window_params = urlencode(
        {
            key: value.isoformat()
            for key, value in (("from", filters["from"]), ("to", filters["to"]))
            if value
        }
    )
    runs_export_url = reverse("ui:accounts_export_runs") + (
        f"?{window_params}" if window_params else ""
    )

    filtered = any(
        (
            filters["action"],
            filters["status"],
            filters["group"],
            filters["from"],
            filters["to"],
            filters["q"],
        )
    )
    total = paginator.count

    shell = _shell(
        request,
        page="activity",
        title="Activity",
        chip=f"{total} event{'s' if total != 1 else ''}",
        statusbar_left=(
            f"<b>{total}</b> event{'s' if total != 1 else ''}"
            + (" · filtered" if filtered else "")
        ),
        statusbar_right=(
            f"Showing <b>{page_obj.start_index()}\u2013{page_obj.end_index()}</b>"
            if total
            else "No events"
        ),
    )
    shell.update(
        {
            "rows": rows,
            "total": total,
            "page_obj": page_obj,
            "page_start": page_obj.start_index(),
            "page_end": page_obj.end_index(),
            "page_size": ACTIVITY_PAGE_SIZE,
            "query_base": query_base,
            "filters": filters,
            "action_choices": AutomationLog.ACTION_CHOICES,
            "status_choices": ACTIVITY_STATUSES,
            "from_value": filters["from"].isoformat() if filters["from"] else "",
            "to_value": filters["to"].isoformat() if filters["to"] else "",
            "filtered": filtered,
            "export_url": export_url,
            "runs_export_url": runs_export_url,
        }
    )
    return render(request, "ui/activity.html", shell)


@login_required
def activity_export(request):
    """The audit log as CSV, with the page's filters applied."""
    filters = _activity_filters(request)
    qs = _activity_queryset(filters)
    parts = ["activity"]
    if filters["group"]:
        parts.append(filters["group"])
    if filters["action"]:
        parts.append(filters["action"].lower())
    if filters["status"]:
        parts.append(filters["status"].lower())
    filename = "-".join(parts) + _window_suffix(filters["from"], filters["to"]) + ".csv"
    return _csv_response(
        filename,
        LOG_CSV_COLUMNS,
        (_log_csv_row(log) for log in qs.iterator()),
        window=_window_label(filters["from"], filters["to"]),
    )
