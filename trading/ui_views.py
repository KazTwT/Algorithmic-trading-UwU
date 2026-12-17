"""Django-backed views for the Instrument v12 UI, mounted at ``/ui/``.

Every page here renders real ORM state.  There is no mock data anywhere in this
module: an empty database renders an empty state, never an invented balance.
The design (``v12.css`` / ``v12.js``) is unchanged from the approved mockups in
``docs/ui-revamp/``; only the data source moved from hardcoded HTML to the
database.

Layout of the module:

* ``_shell()``      — the chrome every page shares (rail, topbar, statusbar).
* ``_money/_pct``   — the formatters the templates use.
* one view per page — ``desk``, ``accounts``, ``account``, ``signals``,
  ``universe``, ``how``, ``simulator``, ``settings``, ``states``.
* ``prefs``         — persists the theme / ELI5 / developer switches in the
  session so the server can render the right attributes on first paint.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Max, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from portfolio.models import (
    EquitySnapshot,
    PerformanceMetric,
    Portfolio,
    Position,
    Trade,
)
from trading.models import (
    AutomationLog,
    MomentumScore,
    PriceData,
    SimulationRun,
    Stock,
    StrategyHeartbeat,
    SystemSettings,
    TradingSignal,
)

# ---------------------------------------------------------------------------
# formatting helpers
# ---------------------------------------------------------------------------

STRATEGY_LABELS = {
    "v10": "V10.1",
    "v8": "V8",
    "v7": "V7",
    "v6": "V6",
}

REGIME_LABELS = {
    "CALM": "Calm",
    "ELEVATED": "Elevated",
    "CHOPPY": "Choppy",
    "RISK_OFF": "Risk off",
    "DIP": "Dip",
    "DATA_PENDING": "Data pending",
}


def _dec(value, default="0") -> Decimal:
    """Coerce anything numeric-ish to Decimal without raising."""
    if value is None:
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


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


def initials(name: str) -> str:
    """``Core`` -> ``C``; ``Momentum Book`` -> ``MB`` (max 2 chars)."""
    parts = [p for p in (name or "").replace("-", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][:1] + parts[1][:1]).upper()


def _strategy_label(strategy: str) -> str:
    return STRATEGY_LABELS.get((strategy or "").lower(), (strategy or "—").upper())


def _regime_label(status: str) -> str:
    return REGIME_LABELS.get((status or "").upper(), (status or "—").replace("_", " ").title())


# ---------------------------------------------------------------------------
# shell context
# ---------------------------------------------------------------------------

NAV_KEYS = ("desk", "signals", "universe", "how", "simulator")


def _market_clock() -> dict:
    """The topbar clock: session state, ET time, and the next decision."""
    from trading.services.market_calendar import (
        get_eastern_time,
        get_market_close_minute,
        is_market_holiday,
        is_market_open,
    )

    now_et = get_eastern_time()
    open_now = is_market_open(now_et)
    minute = now_et.hour * 60 + now_et.minute
    close_minute = get_market_close_minute(now_et.date(), "regular")
    weekday = now_et.weekday() < 5 and not is_market_holiday(now_et.date())

    if open_now:
        state = "Open"
        remaining = close_minute - minute
        countdown = f"{remaining // 60}h {remaining % 60:02d}m"
    elif weekday and minute < 9 * 60 + 30:
        state = "Pre-market"
        remaining = (9 * 60 + 30) - minute
        countdown = f"{remaining // 60}h {remaining % 60:02d}m"
    elif weekday:
        state = "After hours"
        countdown = "—"
    else:
        state = "Closed"
        countdown = "—"

    return {
        "state": state,
        "time": now_et.strftime("%H:%M"),
        "decision": "16:00",
        "countdown": countdown,
        "is_open": open_now,
    }


def _heartbeat_status(settings_obj) -> dict:
    """The topbar status pill, derived from the real daemon heartbeat."""
    if settings_obj.kill_switch_active:
        return {"label": "Halted", "tone": "bad"}
    if settings_obj.circuit_breaker_triggered:
        return {"label": "Circuit breaker", "tone": "bad"}

    beat = StrategyHeartbeat.objects.order_by("-timestamp").first()
    if beat is None:
        return {"label": "Model offline", "tone": "warn"}

    age = (timezone.now() - beat.timestamp).total_seconds()
    if age > 300:
        return {"label": f"Model idle · {int(age // 60)}m", "tone": "warn"}
    if (beat.status or "").upper() != "HEALTHY":
        return {"label": f"Model {beat.status.lower()}", "tone": "warn"}
    return {"label": "Model running", "tone": "ok"}


def _account_rows(settings_obj, regime: dict, current_id=None) -> list[dict]:
    """Every portfolio as the rail popover / accounts page needs it."""
    strategy = _strategy_label(settings_obj.strategy)
    regime_label = _regime_label(regime.get("status"))
    rows = []
    for pf in Portfolio.objects.all().order_by("-is_active", "name"):
        rows.append(
            {
                "id": pf.id,
                "name": pf.name,
                "initial": initials(pf.name),
                "subtitle": f"{strategy} · {regime_label}",
                "value": money_compact(pf.total_value),
                "is_current": pf.id == current_id,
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

    current = settings_obj.target_portfolio
    if current is None:
        current = Portfolio.objects.filter(is_active=True).order_by("id").first()

    prefs = request.session.get("ui_prefs") or {}
    return {
        "page": page,
        "page_title": title,
        "chip": chip,
        "doc_title": f"Instrument — {title}",
        "accounts": _account_rows(settings_obj, regime, current.id if current else None),
        "current_account": (
            {
                "id": current.id,
                "name": current.name,
                "initial": initials(current.name),
                "subtitle": f"{_strategy_label(settings_obj.strategy)} · {_regime_label(regime.get('status'))}",
            }
            if current
            else None
        ),
        "account_count": Portfolio.objects.count(),
        "status": _heartbeat_status(settings_obj),
        "clock": _market_clock(),
        "regime": regime,
        "settings": settings_obj,
        "statusbar_left": statusbar_left,
        "statusbar_right": statusbar_right,
        "pref_theme": prefs.get("theme", "dark"),
        "pref_eli5": bool(prefs.get("eli5")),
        "pref_dev": prefs.get("dev", "on" if settings_obj.developer_mode else "off"),
        "is_authenticated": request.user.is_authenticated,
        "username": request.user.get_username(),
    }


# ---------------------------------------------------------------------------
# /ui/prefs/ — the theme / ELI5 / developer switches, persisted server-side
# ---------------------------------------------------------------------------

PREF_KEYS = ("theme", "eli5", "dev")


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
        else:
            stored["dev"] = "on" if value in (True, "on", "1", 1) else "off"
    request.session["ui_prefs"] = stored
    request.session.modified = True
    return JsonResponse({"ok": True, "prefs": stored})


# ---------------------------------------------------------------------------
# /ui/desk/ — the overview
# ---------------------------------------------------------------------------


def _equity_series(portfolio, limit: int = 120):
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


# The five rungs V10.1 can occupy, in ladder order, with the asset each one
# holds.  This is the same mapping ``market_regime.get_display_regime`` labels.
REGIME_LADDER = (
    ("RISK_OFF", "Risk off", "BIL"),
    ("DIP", "Dip", "QLD"),
    ("CALM", "Calm", "TQQQ"),
    ("ELEVATED", "Elevated", "QLD"),
    ("CHOPPY", "Choppy", "QQQ"),
)

# The zone bar runs 0 -> the panic threshold, so the right edge is 0.60 vol.
GAUGE_MAX_VOL = 0.60


def _regime_age():
    """How long the current rung has held, from the engine's own replay.

    Replays the V10 state machine over stored history and counts the trailing
    run of identical rungs, so the age can never disagree with the decision the
    execution host acts on.  Returns ``(sessions, since_date, below_count)``;
    every element is ``None`` when there is no history to replay.
    """
    try:
        from trading.services.engine_v10 import REGIME_TICKER, V10Engine, V10Feed
        from trading.services.strategy_v10 import V10State, generate_v10_decision

        engine = V10Engine()
        bars = engine.load_bars()
        if not bars.get(REGIME_TICKER):
            return None, None, None
        feed = V10Feed(bars, engine.config)
        state = V10State()
        rungs = []
        decision = None
        for day in feed.regime_series.dates:
            decision = generate_v10_decision(feed.frame(day), state, engine.config)
            state = decision.state
            rungs.append((day, decision.regime))
    except Exception:
        return None, None, None
    if not rungs or decision is None:
        return None, None, None

    current = rungs[-1][1]
    sessions = 0
    since = rungs[-1][0]
    for day, rung in reversed(rungs):
        if rung != current:
            break
        sessions += 1
        since = day
    return sessions, since, getattr(decision.state, "below_count", None)


@login_required
def desk(request):
    """Overview: equity, the open position, the regime ladder, activity."""
    from trading.views import _dashboard_context

    ctx = _dashboard_context(request)
    main_portfolio = ctx["main_portfolio"]
    settings_obj = ctx["system_settings"]
    regime = ctx["market_regime_data"]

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
        statusbar_right=f"Next evaluation <b>{shell_decision_time()}</b>",
    )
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

    since_label = _day_month(
        getattr(main_portfolio, "created_at", None) if main_portfolio else None
    )

    # --- regime ladder, gauge and age ---------------------------------------
    regime_status = (regime.get("status") or "DATA_PENDING").upper()
    regime_steps = [
        {"name": name, "ticker": ticker, "on": status == regime_status}
        for status, name, ticker in REGIME_LADDER
    ]
    age_sessions, age_since, below_count = _regime_age()
    vol_float = float(vol20) if vol20 else None
    gauge_now = f"{vol_float:.3f}" if vol_float is not None else "\u2014"
    gauge_left = (
        f"{min(max(vol_float / GAUGE_MAX_VOL * 100.0, 0.0), 100.0):.1f}%"
        if vol_float is not None
        else "0%"
    )
    below_text = f"{below_count} of 5" if below_count is not None else "\u2014"

    # --- activity feed -------------------------------------------------------
    activity = []
    for index, event in enumerate(ctx["activity_timeline"][:5]):
        activity.append(
            {
                "d": _day_month(event.get("timestamp")),
                "e": event.get("action") or "\u2014",
                "v": (event.get("details") or "")[:38],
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
        else reverse("ui:accounts")
    )

    shell.update(
        {
            "equity": money(equity),
            "equity_change": money(change),
            "equity_change_pct": pct(change_pct),
            "equity_up": change >= 0,
            "equity_base": base,
            "equity_values": values,
            "equity_dates": [d.isoformat() if hasattr(d, "isoformat") else str(d) for d in dates],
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
            "order_rows": order_rows,
            "account_url": account_url,
            "top_weight": f"{top_weight:.1f}" if top_weight is not None else "0.0",
            "top_dash": top_dash,
            "recent_logs": ctx["recent_logs"],
            "recent_trades": ctx["recent_trades"],
            "activity": activity,
            "regime": regime,
            "regime_label": _regime_label(regime.get("status")),
            "regime_status": regime_status,
            "regime_steps": regime_steps,
            "regime_age_sessions": age_sessions,
            "regime_age_since": _day_month(age_since),
            "regime_stale": bool(regime.get("data_stale")),
            "regime_as_of": regime.get("as_of"),
            "qqq_close": regime.get("qqq_close"),
            "qqq_sma200": regime.get("qqq_sma200"),
            "qqq_vol20": regime.get("qqq_vol20"),
            "sma_distance": pct(sma_distance) if sma_distance is not None else "\u2014",
            "sma_above": (sma_distance or Decimal("0")) >= 0,
            "vol20": f"{Decimal(str(vol20)):.1%}" if vol20 else "\u2014",
            "gauge_now": gauge_now,
            "gauge_left": gauge_left,
            "below_text": below_text,
            "regime_description": regime.get("description") or "",
            "regime_target": regime.get("target"),
            "main_portfolio": main_portfolio,
            "win_rate": ctx["win_rate"],
            "session_alpha": pct(ctx["session_alpha"]),
            "total_positions_val": money(ctx["total_positions_val"]),
            "total_unrealized_pnl": money(ctx["total_unrealized_pnl"]),
        }
    )
    return render(request, "ui/desk.html", shell)


def shell_decision_time() -> str:
    """The close the next cycle acts on, as ``16:05 ET``."""
    return "16:05 ET"


def _is_paper(portfolio) -> bool:
    if portfolio is None:
        return True
    if portfolio.broker_is_paper is None:
        return True
    return bool(portfolio.broker_is_paper)


# ---------------------------------------------------------------------------
# /ui/accounts/ and /ui/accounts/<id>/
# ---------------------------------------------------------------------------


@login_required
def accounts(request):
    """Every book, side by side, plus the recent cycle history."""
    settings_obj = SystemSettings.get_settings()
    rows = []
    for pf in Portfolio.objects.all().order_by("-is_active", "name"):
        positions = pf.positions.filter(quantity__gt=0)
        pos_count = positions.count()
        pos_value = positions.aggregate(total=Sum("current_value"))["total"] or Decimal("0")
        equity = _dec(pf.total_value)
        initial = _dec(pf.initial_cash)
        change = equity - initial
        values, _dates = _equity_series(pf, limit=40)
        rows.append(
            {
                "id": pf.id,
                "name": pf.name,
                "initial": initials(pf.name),
                "subtitle": f"{_strategy_label(settings_obj.strategy)} · {_regime_label((_shell_regime() or {}).get('status'))}",
                "equity": money(equity),
                "change": money(change),
                "change_pct": pct((change / initial * 100) if initial else Decimal("0")),
                "up": change >= 0,
                "positions": pos_count,
                "gross": f"{(pos_value / equity):.2f}" if equity else "0.00",
                "is_active": pf.is_active,
                "spark": _spark_path(values),
            }
        )

    runs = list(
        AutomationLog.objects.filter(action__in=("CYCLE_RUN", "STRATEGY_V5", "BROKER_SYNC"))
        .order_by("-timestamp")[:20]
    )

    shell = _shell(
        request,
        page="accounts",
        title="Accounts",
        chip=f"{'Paper' if all(_is_paper(p) for p in Portfolio.objects.all()) else 'Mixed'} · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{len(rows)}</b> account{'s' if len(rows) != 1 else ''} · "
            f"<b>{sum(r['positions'] for r in rows)}</b> positions"
        ),
        statusbar_right=(
            f"Last run <b>{runs[0].timestamp.strftime('%H:%M')} ET</b>" if runs else "No runs yet"
        ),
    )
    shell.update(
        {
            "rows": rows,
            "row_count": len(rows),
            "running_count": sum(1 for r in rows if r["is_active"]),
            "cash_count": sum(1 for r in rows if r["positions"] == 0),
            "runs": runs,
        }
    )
    return render(request, "ui/accounts.html", shell)


@login_required
@require_POST
def create_account(request):
    """Create a paper book from the accounts page, staying inside the v12 shell.

    The rail's "New account" button used to point at ``trading:create_portfolio``,
    which renders a legacy template and drops the user out of the new UI.  This is
    the same creation path with the same safety default: a brand-new book is never
    handed to the background engine until the user turns auto-trading on.
    """
    name = (request.POST.get("name") or "").strip()
    if not name:
        name = f"Paper {timezone.localtime():%b %d %H:%M}"
    if Portfolio.objects.filter(name=name).exists():
        name = f"{name} ({uuid.uuid4().hex[:4].upper()})"

    cash = _dec(request.POST.get("initial_cash") or "100000")
    if cash <= 0:
        cash = Decimal("100000.00")

    portfolio = Portfolio.objects.create(
        name=name,
        description=(request.POST.get("description") or "").strip(),
        initial_cash=cash,
        current_cash=cash,
        total_value=cash,
        is_active=True,
    )

    # Same rule as the legacy view: creating a book disables auto-trading and
    # makes the new book the target, so the engine cannot dump cash into it
    # before the user has seen it.
    settings_obj = SystemSettings.get_settings()
    settings_obj.auto_trading_enabled = False
    settings_obj.target_portfolio = portfolio
    settings_obj.save(
        update_fields=["auto_trading_enabled", "target_portfolio"]
    )

    return redirect("ui:accounts")


def _shell_regime() -> dict:
    try:
        from trading.services.market_regime import get_display_regime

        return get_display_regime(strategy=SystemSettings.get_settings().strategy)
    except Exception:
        return {"status": "DATA_PENDING"}


def _spark_path(values, width: int = 200, height: int = 38) -> str:
    """A 26-point sparkline path, or ``""`` when there is no history."""
    if not values or len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = width / (len(values) - 1)
    pts = []
    for i, v in enumerate(values):
        x = i * step
        y = height - ((v - lo) / span) * (height - 4) - 2
        pts.append(f"{x:.1f} {y:.1f}")
    return "M" + " L".join(pts)


@login_required
def account(request, portfolio_id: int):
    """One book in detail: equity, holdings, orders, fills."""
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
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
    recent_trades = list(
        portfolio.trades.filter(quantity__gt=0)
        .select_related("stock")
        .order_by("-created_at")[:20]
    )

    equity = _dec(portfolio.total_value)
    initial = _dec(portfolio.initial_cash)
    change = equity - initial
    values, dates = _equity_series(portfolio)
    annualised, max_dd, perf_ok = _perf(values, dates)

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
            f"Last sync <b>{portfolio.last_synced_at.strftime('%H:%M')} ET</b>"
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
            "equity_dates": [d.isoformat() if hasattr(d, "isoformat") else str(d) for d in dates],
            "equity_empty": not values,
            "annualised": pct(annualised, signed=False) if perf_ok else "\u2014",
            "max_dd": pct(max_dd) if perf_ok else "\u2014",
            "perf_ok": perf_ok,
            "cash": money(portfolio.current_cash),
            "positions": positions,
            "position_count": len(positions),
            "open_orders": open_orders,
            "open_orders_count": len(open_orders),
            "recent_trades": recent_trades,
            "is_paper": _is_paper(portfolio),
        }
    )
    return render(request, "ui/account.html", shell)


# ---------------------------------------------------------------------------
# /ui/signals/
# ---------------------------------------------------------------------------


@login_required
def signals(request):
    """Pending signals and the momentum ranking that produced them."""
    settings_obj = SystemSettings.get_settings()
    pending = list(
        TradingSignal.objects.filter(is_executed=False)
        .select_related("stock")
        .order_by("-created_at")[:50]
    )
    executed = list(
        TradingSignal.objects.filter(is_executed=True)
        .select_related("stock")
        .order_by("-executed_at")[:20]
    )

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
        chip=f"{len(pending)} pending · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{len(pending)}</b> pending · <b>{len(executed)}</b> executed"
        ),
        statusbar_right=(
            f"Ranking as of <b>{latest_date}</b>" if latest_date else "No ranking yet"
        ),
    )
    shell.update(
        {
            "pending": pending,
            "pending_count": len(pending),
            "executed": executed,
            "ranking": ranking,
            "ranking_date": latest_date,
            "buy_count": sum(1 for s in pending if s.signal_type == "BUY"),
            "sell_count": sum(1 for s in pending if s.signal_type == "SELL"),
        }
    )
    return render(request, "ui/signals.html", shell)


# ---------------------------------------------------------------------------
# /ui/universe/
# ---------------------------------------------------------------------------


@login_required
def universe(request):
    """The tradable universe with real price freshness per ticker."""
    settings_obj = SystemSettings.get_settings()
    stocks = list(Stock.objects.all().order_by("-is_active", "ticker"))

    latest = dict(
        PriceData.objects.values("stock_id")
        .annotate(last=Max("date"))
        .values_list("stock_id", "last")
    )
    closes = {}
    for stock in stocks:
        row = (
            PriceData.objects.filter(stock=stock).order_by("-date").values("close", "date").first()
        )
        if row:
            closes[stock.id] = row

    rows = []
    for stock in stocks:
        row = closes.get(stock.id)
        rows.append(
            {
                "id": stock.id,
                "ticker": stock.ticker,
                "name": stock.name or stock.ticker,
                "sector": stock.sector or "—",
                "is_active": stock.is_active,
                "close": money(row["close"]) if row else "—",
                "as_of": row["date"].isoformat() if row else None,
                "stale": (row["date"] < timezone.now().date() - timedelta(days=4)) if row else True,
            }
        )

    shell = _shell(
        request,
        page="universe",
        title="Universe",
        chip=f"{len(rows)} tickers · {_strategy_label(settings_obj.strategy)}",
        statusbar_left=(
            f"<b>{sum(1 for r in rows if r['is_active'])}</b> active · "
            f"<b>{sum(1 for r in rows if r['stale'])}</b> stale"
        ),
        statusbar_right=f"<b>{len(rows)}</b> tracked",
    )
    shell.update(
        {
            "rows": rows,
            "row_count": len(rows),
            "active_count": sum(1 for r in rows if r["is_active"]),
            "stale_count": sum(1 for r in rows if r["stale"]),
        }
    )
    return render(request, "ui/universe.html", shell)


# ---------------------------------------------------------------------------
# /ui/how/ — the mechanism, no data
# ---------------------------------------------------------------------------


@login_required
def how(request):
    settings_obj = SystemSettings.get_settings()
    shell = _shell(
        request,
        page="how",
        title="How it works",
        chip=f"{_strategy_label(settings_obj.strategy)} · the mechanism",
        statusbar_left=f"{_strategy_label(settings_obj.strategy)} · 5-state regime ladder",
        statusbar_right="Evaluated at the close",
    )
    return render(request, "ui/how.html", shell)


# ---------------------------------------------------------------------------
# /ui/simulator/
# ---------------------------------------------------------------------------


@login_required
def simulator(request):
    settings_obj = SystemSettings.get_settings()
    runs = list(SimulationRun.objects.order_by("-created_at")[:25])
    shell = _shell(
        request,
        page="simulator",
        title="Simulator",
        chip="backtest · replay",
        statusbar_left=f"<b>{len(runs)}</b> saved run{'s' if len(runs) != 1 else ''}",
        statusbar_right="Replays stored price history",
    )
    shell.update({"runs": runs, "run_count": len(runs)})
    from .views import _v10_sim_bounds

    bounds = _v10_sim_bounds()
    shell["default_start"] = (bounds["max"] - timedelta(days=90)).isoformat()
    shell["bounds"] = bounds
    return render(request, "ui/simulator.html", shell)


# ---------------------------------------------------------------------------
# /ui/settings/
# ---------------------------------------------------------------------------


@login_required
def settings(request):
    settings_obj = SystemSettings.get_settings()
    shell = _shell(
        request,
        page="settings",
        title="Settings",
        chip="paper · single operator",
        statusbar_left=(
            f"auto-trading <b>{'on' if settings_obj.auto_trading_enabled else 'off'}</b> · "
            f"kill switch <b>{'armed' if settings_obj.kill_switch_active else 'clear'}</b>"
        ),
        statusbar_right=f"Updated <b>{settings_obj.updated_at.strftime('%d %b %H:%M')} ET</b>",
    )
    shell.update({"settings": settings_obj})
    return render(request, "ui/settings.html", shell)


# ---------------------------------------------------------------------------
# /ui/states/ — the design-system gallery, no data
# ---------------------------------------------------------------------------


@login_required
def states(request):
    shell = _shell(
        request,
        page="states",
        title="States",
        chip="design system",
        statusbar_left="Component states · dark and light",
        statusbar_right="Reference page",
    )
    return render(request, "ui/states.html", shell)
