"""Read-only data-integrity report for the live book.

Reconciles the app ledger against the broker snapshot, the audit log, the
stored V8 panel and the index-membership mask.  Every check returns
``{"name", "status", "detail", "data"}`` with ``status`` in ``OK/WARN/FAIL``;
nothing here writes a row.

The report is the evidence behind ``docs/data_integrity_report.md`` and the
``data_integrity_report`` management command.  It complements
``check_data_integrity`` (the fast pre-deploy gate) with the slower
cross-checks: broker equity vs app equity, fill completeness, audit-log
coverage, stale prints, universe coverage and adjusted-price scale jumps.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.db.models import F, Max, Q
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, IndexMembership, PriceData, SystemSettings
from trading.services.market_calendar import expected_decision_session
from trading.services.v8_panel import panel_last_session

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"

#: A ticker's adjusted/close ratio moving more than this between two sessions
#: means the adjusted series was re-based (split or dividend) without the
#: splice that keeps the stored panel on one scale.
SCALE_JUMP_TOLERANCE = 0.05
#: How many trailing sessions the scale-jump scan reads.
SCALE_SCAN_SESSIONS = 30
#: Coverage below this share of the active index mask is a warning.
COVERAGE_FLOOR = 0.95


def _check(name: str, status: str, detail: str, **data: Any) -> Dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "data": data}


def _worst(statuses: List[str]) -> str:
    if FAIL in statuses:
        return FAIL
    if WARN in statuses:
        return WARN
    return OK


def _app_vs_broker(now) -> List[Dict[str, Any]]:
    """App equity/cash vs the last broker snapshot, plus the ledger identity."""

    checks: List[Dict[str, Any]] = []
    equity_rows = []
    identity_rows = []
    for portfolio in Portfolio.objects.filter(is_active=True):
        if portfolio.broker_total_equity is None:
            continue
        diff = (portfolio.total_value or Decimal("0")) - portfolio.broker_total_equity
        tolerance = max(Decimal("1.00"), abs(portfolio.broker_total_equity) * Decimal("0.005"))
        equity_rows.append(
            {
                "portfolio": portfolio.id,
                "name": portfolio.name,
                "total_value": str(portfolio.total_value),
                "broker_total_equity": str(portfolio.broker_total_equity),
                "diff": str(diff),
                "ok": abs(diff) <= tolerance,
                "sync_status": portfolio.sync_status,
                "last_synced_at": portfolio.last_synced_at.isoformat()
                if portfolio.last_synced_at
                else None,
            }
        )
        positions_value = sum(
            (p.current_value or Decimal("0"))
            for p in portfolio.positions.filter(quantity__gt=0)
        )
        identity_diff = (portfolio.current_cash + positions_value) - (
            portfolio.total_value or Decimal("0")
        )
        identity_tol = max(Decimal("1.00"), abs(portfolio.total_value or Decimal("0")) * Decimal("0.01"))
        identity_rows.append(
            {
                "portfolio": portfolio.id,
                "name": portfolio.name,
                "cash": str(portfolio.current_cash),
                "positions_value": str(positions_value),
                "total_value": str(portfolio.total_value),
                "diff": str(identity_diff),
                "ok": abs(identity_diff) <= identity_tol,
            }
        )

    bad_equity = [r for r in equity_rows if not r["ok"]]
    checks.append(
        _check(
            "app_vs_broker_equity",
            OK if not bad_equity else WARN,
            "no synced broker equity to compare"
            if not equity_rows
            else (
                f"{len(equity_rows)} synced book(s) match the broker snapshot"
                if not bad_equity
                else "; ".join(
                    f"#{r['portfolio']} {r['name']} app={r['total_value']} "
                    f"broker={r['broker_total_equity']} diff={r['diff']}"
                    for r in bad_equity
                )
            ),
            rows=equity_rows,
        )
    )

    bad_identity = [r for r in identity_rows if not r["ok"]]
    checks.append(
        _check(
            "ledger_identity",
            OK if not bad_identity else WARN,
            "no synced book to check"
            if not identity_rows
            else (
                "cash + positions == total_value on every synced book"
                if not bad_identity
                else "; ".join(
                    f"#{r['portfolio']} {r['name']} cash+positions="
                    f"{Decimal(r['cash']) + Decimal(r['positions_value'])} "
                    f"total={r['total_value']} diff={r['diff']}"
                    for r in bad_identity
                )
            ),
            rows=identity_rows,
        )
    )
    return checks


def _fills(now) -> Dict[str, Any]:
    """Filled trades must carry a fill quantity and price; settled ones too."""

    filled = Trade.objects.filter(status="FILLED")
    missing_fill = filled.filter(filled_quantity__lte=0).count() + filled.filter(
        filled_price__isnull=True
    ).count()
    overfilled = filled.filter(filled_quantity__gt=F("quantity")).count()
    settled_unfilled = Trade.objects.filter(is_settled=True, filled_quantity__lte=0).count()
    since = now - timedelta(days=30)
    recent = filled.filter(filled_at__gte=since)
    recent_count = recent.count()
    with_slippage = recent.exclude(slippage_bps__isnull=True).count()
    status = OK if missing_fill == 0 and overfilled == 0 and settled_unfilled == 0 else WARN
    return _check(
        "fills",
        status,
        (
            f"{filled.count()} filled trade(s); missing fill data={missing_fill}, "
            f"overfilled={overfilled}, settled-without-fill={settled_unfilled}; "
            f"last 30d: {recent_count} fill(s), slippage measured on {with_slippage}"
        ),
        filled=filled.count(),
        missing_fill=missing_fill,
        overfilled=overfilled,
        settled_unfilled=settled_unfilled,
        recent_30d=recent_count,
        recent_30d_with_slippage=with_slippage,
    )


def _audit_log(now) -> Dict[str, Any]:
    """The audit log must show recent cycles and no unexplained errors."""

    last_cycle = AutomationLog.objects.filter(action="CYCLE_RUN").aggregate(
        last=Max("timestamp")
    )["last"]
    age_hours = None
    if last_cycle is not None:
        age_hours = round((now - last_cycle).total_seconds() / 3600.0, 2)
    errors_24h = AutomationLog.objects.filter(
        status="ERROR", timestamp__gte=now - timedelta(hours=24)
    ).count()
    since = now - timedelta(days=30)
    order_exec = AutomationLog.objects.filter(
        action="ORDER_EXEC", timestamp__gte=since
    ).count()
    filled_30d = Trade.objects.filter(status="FILLED", filled_at__gte=since).count()
    status = OK
    if errors_24h:
        status = WARN
    if age_hours is not None and age_hours > 72:
        status = WARN
    return _check(
        "audit_log",
        status,
        (
            f"last CYCLE_RUN {last_cycle.isoformat() if last_cycle else 'never'}"
            f" ({age_hours}h ago); ERROR rows in 24h={errors_24h}; "
            f"last 30d ORDER_EXEC={order_exec} vs filled trades={filled_30d}"
        ),
        last_cycle=last_cycle.isoformat() if last_cycle else None,
        age_hours=age_hours,
        errors_24h=errors_24h,
        order_exec_30d=order_exec,
        filled_30d=filled_30d,
    )


def _panel_freshness() -> Dict[str, Any]:
    last = panel_last_session()
    expected = expected_decision_session()
    stale = last is None or last < expected
    return _check(
        "panel_freshness",
        OK if not stale else WARN,
        f"last session {last}, expected {expected}" + (" (stale)" if stale else ""),
        last_session=last.isoformat() if last else None,
        expected_session=expected.isoformat() if expected else None,
        stale=stale,
    )


def _active_members(last_session: Optional[date]) -> set:
    """Tickers in the index mask on the panel's last session."""

    if last_session is None:
        return set()
    return set(
        IndexMembership.objects.filter(
            Q(end_date__isnull=True) | Q(end_date__gte=last_session)
        ).values_list("ticker", flat=True)
    )


def _stale_prints(last_session: Optional[date], active: set) -> Dict[str, Any]:
    """Active index members whose newest stored bar is behind the last session."""

    if last_session is None:
        return _check("stale_prints", WARN, "no stored panel", stale=0, examples=[])
    newest = dict(
        PriceData.objects.filter(stock__ticker__in=active)
        .values("stock__ticker")
        .annotate(last=Max("date"))
        .values_list("stock__ticker", "last")
    )
    stale = sorted(
        t for t in active if newest.get(t) is not None and newest[t] < last_session
    )
    return _check(
        "stale_prints",
        OK if not stale else WARN,
        f"{len(stale)} active member(s) behind {last_session}"
        + (f": {', '.join(stale[:10])}" if stale else ""),
        stale=len(stale),
        examples=stale[:10],
    )


def _universe_coverage(last_session: Optional[date], active: set) -> Dict[str, Any]:
    """Active index members must have a bar on the panel's last session."""

    if last_session is None:
        return _check("universe_coverage", WARN, "no stored panel", coverage=None)
    present = set(
        PriceData.objects.filter(date=last_session).values_list(
            "stock__ticker", flat=True
        )
    )
    missing = sorted(active - present)
    coverage = (len(active) - len(missing)) / len(active) if active else None
    status = OK if coverage is not None and coverage >= COVERAGE_FLOOR else WARN
    return _check(
        "universe_coverage",
        status,
        (
            f"{len(active) - len(missing)}/{len(active)} active members have a bar on "
            f"{last_session}"
            + (f" ({coverage:.1%})" if coverage is not None else "")
            + (f"; missing: {', '.join(missing[:10])}" if missing else "")
        ),
        active=len(active),
        present=len(present),
        missing=len(missing),
        coverage=round(coverage, 4) if coverage is not None else None,
        examples=missing[:10],
    )


def _adjusted_prices(last_session: Optional[date]) -> Dict[str, Any]:
    """Adjusted closes must exist and stay on one scale across sessions."""

    if last_session is None:
        return _check("adjusted_prices", WARN, "no stored panel")
    null_adj = PriceData.objects.filter(
        date=last_session, adjusted_close__isnull=True
    ).count()
    non_positive = PriceData.objects.filter(adjusted_close__lte=0).count()
    since = last_session - timedelta(days=SCALE_SCAN_SESSIONS * 2)
    rows = (
        PriceData.objects.filter(date__gte=since)
        .exclude(adjusted_close__isnull=True)
        .exclude(close=0)
        .order_by("stock__ticker", "date")
        .values_list("stock__ticker", "date", "close", "adjusted_close")
    )
    jumps: List[str] = []
    prev_ticker = None
    prev_ratio: Optional[Decimal] = None
    for ticker, _day, close, adjusted in rows:
        ratio = Decimal(adjusted) / Decimal(close)
        if ticker == prev_ticker and prev_ratio is not None and prev_ratio > 0:
            change = abs(ratio / prev_ratio - Decimal("1"))
            if change > Decimal(str(SCALE_JUMP_TOLERANCE)):
                jumps.append(f"{ticker} {change:.1%}")
        prev_ticker = ticker
        prev_ratio = ratio
    status = OK
    if null_adj or jumps:
        status = WARN
    if non_positive:
        status = FAIL
    return _check(
        "adjusted_prices",
        status,
        (
            f"last session null adjusted_close={null_adj}; non-positive={non_positive}; "
            f"scale jumps >{SCALE_JUMP_TOLERANCE:.0%} in the last "
            f"{SCALE_SCAN_SESSIONS} sessions={len(jumps)}"
            + (f": {', '.join(jumps[:10])}" if jumps else "")
        ),
        null_adjusted=null_adj,
        non_positive=non_positive,
        scale_jumps=len(jumps),
        examples=jumps[:10],
    )


def _positions() -> List[Dict[str, Any]]:
    """Flat rows and the V8 leverage ceiling."""

    checks: List[Dict[str, Any]] = []
    zero = Position.objects.filter(quantity=0).count()
    checks.append(
        _check(
            "zero_quantity_positions",
            OK if zero == 0 else WARN,
            f"{zero} row(s) still store a flat position",
            zero=zero,
        )
    )
    settings_row = SystemSettings.objects.first()
    target_id = settings_row.target_portfolio_id if settings_row else None
    if target_id is None:
        checks.append(_check("leverage", OK, "no V8 target book configured"))
        return checks
    from trading.services.strategy_v8 import V8Config

    ceiling = Decimal(str(V8Config().gross_ceiling))
    portfolio = Portfolio.objects.filter(pk=target_id).first()
    if portfolio is None:
        checks.append(_check("leverage", WARN, f"target book #{target_id} is missing"))
        return checks
    equity = portfolio.total_value or Decimal("0")
    gross = sum(
        (p.current_value or Decimal("0"))
        for p in portfolio.positions.filter(quantity__gt=0)
    )
    leverage = (gross / equity) if equity > 0 else None
    ok = leverage is not None and leverage <= ceiling
    checks.append(
        _check(
            "leverage",
            OK if ok else FAIL,
            (
                f"#{portfolio.id} {portfolio.name}: gross {leverage:.2f}x vs "
                f"{ceiling:.2f}x ceiling (cash {portfolio.current_cash})"
                if leverage is not None
                else f"#{portfolio.id} {portfolio.name}: equity is not positive"
            ),
            leverage=round(float(leverage), 4) if leverage is not None else None,
            ceiling=float(ceiling),
        )
    )
    return checks


def build_report(now=None) -> Dict[str, Any]:
    """Run every check and return the report dict (read-only)."""

    now = now or timezone.now()
    last_session = panel_last_session()
    active = _active_members(last_session)
    checks: List[Dict[str, Any]] = []
    checks.extend(_app_vs_broker(now))
    checks.append(_fills(now))
    checks.append(_audit_log(now))
    checks.append(_panel_freshness())
    checks.append(_stale_prints(last_session, active))
    checks.append(_universe_coverage(last_session, active))
    checks.append(_adjusted_prices(last_session))
    checks.extend(_positions())
    statuses = [c["status"] for c in checks]
    return {
        "generated_at": now.isoformat(),
        "status": _worst(statuses),
        "counts": {s: statuses.count(s) for s in (OK, WARN, FAIL)},
        "checks": checks,
    }
