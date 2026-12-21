"""Decay monitoring and the written kill criteria for the live V8 book.

The live book is the research book (TOP_N=4, four beta caps, 3.50x gross
ceiling) run on the paper account.  The audit says what it should do; this
module says when to stop believing it.  Three questions, one report:

1. **Live vs backtest** -- is the live equity curve tracking the replay the
   audit published, after the friction the model says to expect?
2. **Slippage drift vs the cost model** -- are fills costing more than
   ``v8_friction.cost_bps_at(nav)`` says they should?
3. **Capacity ceiling** -- is the book still inside the $10M band the audit
   says the edge survives?

The thresholds are the written kill criteria in ``docs/v8_kill_criteria.md``.
They are deliberately wide: a criterion that fires on noise is worse than no
criterion.  Every criterion reports ``insufficient_data`` until its minimum
sample exists, and the report never invents a number it cannot measure.

The monitor is read-only.  It never trades, never writes a row, and never
changes a setting -- a ``kill`` verdict is a written instruction for the
operator, not an automatic liquidation.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from django.utils import timezone

from trading.services.market_calendar import EASTERN_TZ, to_eastern_time
from trading.services.v8_friction import (
    CAPACITY_CEILING,
    PLAN_REQUIRED_CAGR_PCT,
    cost_bps_at,
    friction_at,
)

logger = logging.getLogger(__name__)

#: First live V8 cycle: Monday 2026-12-21 09:30 ET.  The live window starts
#: here; equity snapshots before it belong to the previous (V10.1) book.
V8_LIVE_START = date(2026, 12, 21)

#: The backtest's own worst drawdown (headline, four caps, 3.50x): -25.85%.
BACKTEST_MAX_DD_PCT = -25.85

# -- written kill criteria (docs/v8_kill_criteria.md) ----------------------

#: K1 -- live peak-to-trough drawdown since go-live.
DRAWDOWN_WATCH_PCT = -28.0
DRAWDOWN_KILL_PCT = -35.0

#: K2 -- cumulative live return minus the replay's return over the same
#: dates, minus the gap the friction model predicts (``drag_pp`` per year).
MIN_TRACKING_SESSIONS = 20
TRACKING_GAP_WATCH_PP = -10.0
TRACKING_GAP_KILL_PP = -20.0

#: K3 -- realized execution cost per side (fill vs the session open) against
#: ``cost_bps_at(nav)``.
MIN_SLIPPAGE_FILLS = 8
SLIPPAGE_WATCH_MULTIPLE = 2.0
SLIPPAGE_KILL_MULTIPLE = 3.0
UNKNOWN_SLIPPAGE_WATCH_SHARE = 0.5

#: K4 -- equity against the audit's $10M capacity ceiling.
CAPACITY_WATCH_FRACTION = 0.8

STATUS_OK = "ok"
STATUS_WATCH = "watch"
STATUS_KILL = "kill"
STATUS_INSUFFICIENT = "insufficient_data"


def overall_status(statuses: Sequence[str]) -> str:
    """Worst status wins: kill > watch > ok > insufficient_data."""

    values = list(statuses)
    if STATUS_KILL in values:
        return STATUS_KILL
    if STATUS_WATCH in values:
        return STATUS_WATCH
    if STATUS_OK in values:
        return STATUS_OK
    return STATUS_INSUFFICIENT


def criteria_table() -> List[Dict[str, Any]]:
    """The written kill criteria as data (mirrors docs/v8_kill_criteria.md)."""

    return [
        {
            "key": "K1",
            "name": "Drawdown",
            "axis": "live vs backtest",
            "watch": f"live max drawdown <= {DRAWDOWN_WATCH_PCT:.0f}%",
            "kill": f"live max drawdown <= {DRAWDOWN_KILL_PCT:.0f}%",
            "minimum": "2 daily equity points",
        },
        {
            "key": "K2",
            "name": "Tracking gap",
            "axis": "live vs backtest",
            "watch": f"excess gap <= {TRACKING_GAP_WATCH_PP:.0f}pp",
            "kill": f"excess gap <= {TRACKING_GAP_KILL_PP:.0f}pp",
            "minimum": f"{MIN_TRACKING_SESSIONS} daily equity points",
        },
        {
            "key": "K3",
            "name": "Slippage drift",
            "axis": "vs the cost model",
            "watch": f"mean exec cost > {SLIPPAGE_WATCH_MULTIPLE:.0f}x model",
            "kill": f"mean exec cost > {SLIPPAGE_KILL_MULTIPLE:.0f}x model",
            "minimum": f"{MIN_SLIPPAGE_FILLS} measured fills",
        },
        {
            "key": "K4",
            "name": "Capacity ceiling",
            "axis": "capacity",
            "watch": f"equity >= {CAPACITY_WATCH_FRACTION:.0%} of ${CAPACITY_CEILING:,.0f}",
            "kill": f"equity > ${CAPACITY_CEILING:,.0f}",
            "minimum": "one equity point",
        },
    ]


# -- live equity -----------------------------------------------------------


def _et_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_eastern_time(value).date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def daily_equity(
    portfolio: Any,
    since: Optional[date] = None,
    until: Optional[date] = None,
) -> List[Tuple[date, float]]:
    """One equity point per ET session: the last snapshot of each day.

    ``EquitySnapshot`` is written every 60s while the daemon runs and once a
    day by the broker-history backfill.  Collapsing to the last snapshot per
    ET date gives the daily series the backtest can be compared against.
    """

    if portfolio is None:
        return []

    from portfolio.models import EquitySnapshot

    qs = EquitySnapshot.objects.filter(portfolio=portfolio).order_by("timestamp")
    if since is not None:
        start = datetime.combine(since - timedelta(days=1), time.min, tzinfo=EASTERN_TZ)
        qs = qs.filter(timestamp__gte=start)

    by_day: Dict[date, float] = {}
    for ts, value in qs.values_list("timestamp", "total_equity"):
        day = to_eastern_time(ts).date()
        if since is not None and day < since:
            continue
        if until is not None and day > until:
            continue
        by_day[day] = float(value)
    return sorted(by_day.items())


def max_drawdown_pct(values: Sequence[float]) -> float:
    """Peak-to-trough drawdown in percent (0.0 when the series only rises)."""

    peak: Optional[float] = None
    worst = 0.0
    for value in values:
        if value is None or value <= 0:
            continue
        peak = value if peak is None else max(peak, value)
        if peak > 0:
            worst = min(worst, (value - peak) / peak * 100.0)
    return worst


def drawdown_status(live_max_dd_pct: Optional[float]) -> str:
    if live_max_dd_pct is None:
        return STATUS_INSUFFICIENT
    if live_max_dd_pct <= DRAWDOWN_KILL_PCT:
        return STATUS_KILL
    if live_max_dd_pct <= DRAWDOWN_WATCH_PCT:
        return STATUS_WATCH
    return STATUS_OK


# -- live vs backtest ------------------------------------------------------


def _replay_value_on_or_before(equity: Any, day: date) -> Optional[float]:
    if equity is None or len(equity) == 0:
        return None
    try:
        upto = equity.loc[: pd.Timestamp(day)]
    except Exception:
        return None
    if len(upto) == 0:
        return None
    value = float(upto.iloc[-1])
    return value if value > 0 else None


def compare_live_to_backtest(
    live_points: Sequence[Tuple[date, float]],
    replay_equity: Any,
    nav: float,
) -> Dict[str, Any]:
    """Live equity vs the replay over the same dates, net of the friction model.

    ``live_points`` is ``[(date, equity), ...]`` oldest first (one point per
    ET session).  ``replay_equity`` is the ``V8Replay.equity`` series (daily,
    indexed by session).  The expected gap is the friction model's own drag:
    the live book pays realistic financing and the cost curve, the backtest
    paid 2.5% and 2.5bp/side.
    """

    result: Dict[str, Any] = {
        "sessions": len(live_points),
        "first_date": None,
        "last_date": None,
        "years": None,
        "live_return_pct": None,
        "backtest_return_pct": None,
        "gap_pp": None,
        "expected_gap_pp": None,
        "excess_gap_pp": None,
        "live_max_dd_pct": None,
        "backtest_max_dd_pct": None,
        "drawdown_status": STATUS_INSUFFICIENT,
        "tracking_status": STATUS_INSUFFICIENT,
        "status": STATUS_INSUFFICIENT,
        "reasons": [],
    }

    if len(live_points) < 2:
        result["reasons"].append("fewer than two daily equity points")
        return result

    first_day, first_eq = live_points[0]
    last_day, last_eq = live_points[-1]
    result["first_date"] = first_day.isoformat()
    result["last_date"] = last_day.isoformat()
    if first_eq <= 0:
        result["reasons"].append("first live equity point is not positive")
        return result

    live_values = [float(v) for _, v in live_points]
    live_dd = max_drawdown_pct(live_values)
    result["live_max_dd_pct"] = round(live_dd, 2)
    result["drawdown_status"] = drawdown_status(live_dd)

    days = (last_day - first_day).days
    years = days / 365.25 if days > 0 else 0.0
    result["years"] = round(years, 4)
    live_return = (last_eq / first_eq - 1.0) * 100.0
    result["live_return_pct"] = round(live_return, 2)

    b0 = _replay_value_on_or_before(replay_equity, first_day)
    b1 = _replay_value_on_or_before(replay_equity, last_day)
    if b0 is None or b1 is None:
        result["reasons"].append("backtest replay does not cover the live window")
        result["status"] = result["drawdown_status"]
        return result

    backtest_return = (b1 / b0 - 1.0) * 100.0
    result["backtest_return_pct"] = round(backtest_return, 2)

    gap = live_return - backtest_return
    drag_pp = float(friction_at(nav)["drag_pp"])
    expected_gap = -drag_pp * years
    excess = gap - expected_gap
    result["gap_pp"] = round(gap, 2)
    result["expected_gap_pp"] = round(expected_gap, 2)
    result["excess_gap_pp"] = round(excess, 2)

    try:
        window = replay_equity.loc[pd.Timestamp(first_day) : pd.Timestamp(last_day)]
        bt_values = [b0] + [float(v) for v in window.tolist()]
        result["backtest_max_dd_pct"] = round(max_drawdown_pct(bt_values), 2)
    except Exception:
        pass

    if len(live_points) < MIN_TRACKING_SESSIONS:
        result["tracking_status"] = STATUS_INSUFFICIENT
        result["reasons"].append(
            f"{len(live_points)} sessions < {MIN_TRACKING_SESSIONS} minimum for the tracking gap"
        )
    elif excess <= TRACKING_GAP_KILL_PP:
        result["tracking_status"] = STATUS_KILL
    elif excess <= TRACKING_GAP_WATCH_PP:
        result["tracking_status"] = STATUS_WATCH
    else:
        result["tracking_status"] = STATUS_OK

    result["status"] = overall_status(
        [result["drawdown_status"], result["tracking_status"]]
    )
    return result


# -- slippage drift vs the cost model --------------------------------------


def _empty_slippage(nav: float) -> Dict[str, Any]:
    model_bps = cost_bps_at(nav)
    return {
        "fills": 0,
        "measured": 0,
        "unknown": 0,
        "no_open": 0,
        "model_bps": round(model_bps, 2),
        "mean_exec_bps": None,
        "median_exec_bps": None,
        "mean_decision_bps": None,
        "ratio": None,
        "status": STATUS_INSUFFICIENT,
        "reasons": ["no V8 fills yet"],
    }


def _median(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def slippage_drift(
    portfolio: Any,
    since: Optional[date],
    nav: float,
) -> Dict[str, Any]:
    """Realized execution cost per side vs the cost model at this book size.

    The stored ``slippage_bps`` is measured against the decision close, which
    includes the overnight gap between the close and the next open -- that gap
    is exposure, not cost.  The like-for-like number is the fill against the
    session open (the arrival price): ``exec_bps = slippage_bps - gap_bps``.
    Fills without an open bar are counted as ``no_open`` and excluded from the
    mean, never folded in as zero.
    """

    from portfolio.models import Trade
    from trading.models import PriceData
    from trading.services.execution_quality import (
        FILLED_STATUSES,
        signed_slippage_bps,
    )

    if portfolio is None:
        return _empty_slippage(nav)

    qs = (
        Trade.objects.filter(
            portfolio=portfolio,
            source="v8",
            status__in=FILLED_STATUSES,
        )
        .select_related("stock")
        .order_by("created_at")
    )
    if since is not None:
        start = datetime.combine(since - timedelta(days=1), time.min, tzinfo=EASTERN_TZ)
        qs = qs.filter(created_at__gte=start)

    measured: List[float] = []
    decision_values: List[float] = []
    unknown = 0
    no_open = 0
    total = 0

    for trade in qs:
        day = _et_date(trade.filled_at or trade.created_at)
        if since is not None and day is not None and day < since:
            continue
        total += 1
        slip = trade.slippage_bps
        if slip is None:
            unknown += 1
            continue
        decision_values.append(float(slip))

        decision = trade.decision_reference_price
        fill = trade.filled_price
        if decision is None or fill is None or day is None:
            no_open += 1
            continue
        open_price = (
            PriceData.objects.filter(stock_id=trade.stock_id, date=day)
            .values_list("open_price", flat=True)
            .first()
        )
        if open_price is None or open_price <= 0:
            no_open += 1
            continue
        gap = signed_slippage_bps(decision, open_price, trade.trade_type)
        if gap is None:
            no_open += 1
            continue
        measured.append(float(slip) - float(gap))

    model_bps = cost_bps_at(nav)
    mean_exec = sum(measured) / len(measured) if measured else None
    ratio = (mean_exec / model_bps) if (mean_exec is not None and model_bps > 0) else None

    reasons: List[str] = []
    if len(measured) < MIN_SLIPPAGE_FILLS:
        status = STATUS_INSUFFICIENT
        reasons.append(
            f"{len(measured)} measured fills < {MIN_SLIPPAGE_FILLS} minimum"
        )
    elif ratio is not None and ratio > SLIPPAGE_KILL_MULTIPLE:
        status = STATUS_KILL
    elif ratio is not None and ratio > SLIPPAGE_WATCH_MULTIPLE:
        status = STATUS_WATCH
    else:
        status = STATUS_OK

    if total > 0 and (unknown / total) > UNKNOWN_SLIPPAGE_WATCH_SHARE:
        reasons.append(
            f"{unknown} of {total} fills have no usable reference; measurement is broken"
        )
        if status == STATUS_OK:
            status = STATUS_WATCH

    return {
        "fills": total,
        "measured": len(measured),
        "unknown": unknown,
        "no_open": no_open,
        "model_bps": round(model_bps, 2),
        "mean_exec_bps": round(mean_exec, 2) if mean_exec is not None else None,
        "median_exec_bps": (
            round(_median(measured), 2) if measured else None
        ),
        "mean_decision_bps": (
            round(sum(decision_values) / len(decision_values), 2)
            if decision_values
            else None
        ),
        "ratio": round(ratio, 2) if ratio is not None else None,
        "status": status,
        "reasons": reasons,
    }


# -- capacity ceiling ------------------------------------------------------


def capacity_check(nav: float) -> Dict[str, Any]:
    """Equity against the audit's $10M capacity ceiling."""

    nav = float(nav)
    row = friction_at(nav)
    ceiling = float(CAPACITY_CEILING)
    headroom = ceiling - nav
    if nav > ceiling:
        status = STATUS_KILL
    elif nav >= ceiling * CAPACITY_WATCH_FRACTION:
        status = STATUS_WATCH
    else:
        status = STATUS_OK
    return {
        "equity": round(nav, 2),
        "ceiling": ceiling,
        "headroom": round(headroom, 2),
        "headroom_pct": round(headroom / ceiling * 100.0, 2),
        "state": row["state"],
        "cost_bps": row["cost_bps"],
        "cost_drag_pct": row["cost_drag_pct"],
        "drag_pp": row["drag_pp"],
        "status": status,
    }


# -- the report ------------------------------------------------------------


def _drawdown_detail(tracking: Dict[str, Any]) -> str:
    dd = tracking.get("live_max_dd_pct")
    if dd is None:
        return "no live equity series yet"
    return (
        f"live max drawdown {dd:.2f}% "
        f"(backtest {BACKTEST_MAX_DD_PCT:.2f}%)"
    )


def _tracking_detail(tracking: Dict[str, Any]) -> str:
    if tracking.get("excess_gap_pp") is None:
        return "; ".join(tracking.get("reasons") or ["no backtest comparison yet"])
    return (
        f"live {tracking['live_return_pct']:.2f}% vs backtest "
        f"{tracking['backtest_return_pct']:.2f}% over {tracking['sessions']} sessions; "
        f"gap {tracking['gap_pp']:.2f}pp vs expected {tracking['expected_gap_pp']:.2f}pp "
        f"= excess {tracking['excess_gap_pp']:.2f}pp"
    )


def _slippage_detail(slippage: Dict[str, Any]) -> str:
    if slippage.get("mean_exec_bps") is None:
        return "; ".join(slippage.get("reasons") or ["no measured fills yet"])
    return (
        f"mean exec cost {slippage['mean_exec_bps']:.2f}bp/side vs model "
        f"{slippage['model_bps']:.2f}bp ({slippage['ratio']:.2f}x) over "
        f"{slippage['measured']} fills"
    )


def _capacity_detail(capacity: Dict[str, Any]) -> str:
    return (
        f"${capacity['equity']:,.0f} of ${capacity['ceiling']:,.0f} ceiling "
        f"({capacity['headroom_pct']:.1f}% headroom, state {capacity['state']})"
    )


def evaluate_decay(
    portfolio: Any = None,
    since: Optional[date] = None,
    engine: Any = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate the four written kill criteria and return the report dict.

    ``engine`` is optional: pass a ``V8Engine`` (or a stub with ``replay()``)
    to reuse a cached replay; when omitted the target portfolio's engine is
    built and its replay is read.  A missing replay leaves the tracking
    criterion at ``insufficient_data`` -- it never guesses.
    """

    from portfolio.models import Portfolio
    from trading.models import SystemSettings

    if portfolio is None:
        try:
            settings_obj = SystemSettings.get_settings()
            portfolio = (
                settings_obj.target_portfolio
                or Portfolio.objects.filter(is_active=True).first()
            )
        except Exception:
            portfolio = None

    since = since or V8_LIVE_START
    live_points = daily_equity(portfolio, since=since) if portfolio is not None else []
    if live_points:
        nav = float(live_points[-1][1])
    else:
        nav = float(getattr(portfolio, "total_value", 0) or 0)

    replay_equity = None
    replay_error = None
    if engine is None and portfolio is not None:
        try:
            from trading.services.engine_v8 import V8Engine

            engine = V8Engine(portfolio=portfolio)
        except Exception as exc:  # pragma: no cover - defensive
            replay_error = str(exc)
    if engine is not None:
        try:
            replay = engine.replay()
            replay_equity = getattr(replay, "equity", None) if replay is not None else None
            if replay_equity is None:
                replay_error = getattr(engine, "last_error", None) or "replay unavailable"
        except Exception as exc:  # pragma: no cover - defensive
            replay_error = str(exc)

    tracking = compare_live_to_backtest(live_points, replay_equity, nav)
    if replay_error and replay_equity is None:
        tracking["reasons"].append(f"replay: {replay_error}")

    slippage = (
        slippage_drift(portfolio, since, nav)
        if portfolio is not None
        else _empty_slippage(nav)
    )
    capacity = capacity_check(nav)

    criteria = [
        {
            "key": "K1",
            "name": "Drawdown",
            "status": tracking["drawdown_status"],
            "detail": _drawdown_detail(tracking),
        },
        {
            "key": "K2",
            "name": "Tracking gap",
            "status": tracking["tracking_status"],
            "detail": _tracking_detail(tracking),
        },
        {
            "key": "K3",
            "name": "Slippage drift",
            "status": slippage["status"],
            "detail": _slippage_detail(slippage),
        },
        {
            "key": "K4",
            "name": "Capacity ceiling",
            "status": capacity["status"],
            "detail": _capacity_detail(capacity),
        },
    ]

    return {
        "as_of": (now or timezone.now()).isoformat(),
        "portfolio": getattr(portfolio, "name", None),
        "since": since.isoformat(),
        "equity": round(nav, 2),
        "status": overall_status([c["status"] for c in criteria]),
        "criteria": criteria,
        "live_vs_backtest": tracking,
        "slippage": slippage,
        "capacity": capacity,
        "plan_required_cagr_pct": PLAN_REQUIRED_CAGR_PCT,
    }


__all__ = [
    "BACKTEST_MAX_DD_PCT",
    "CAPACITY_WATCH_FRACTION",
    "DRAWDOWN_KILL_PCT",
    "DRAWDOWN_WATCH_PCT",
    "MIN_SLIPPAGE_FILLS",
    "MIN_TRACKING_SESSIONS",
    "SLIPPAGE_KILL_MULTIPLE",
    "SLIPPAGE_WATCH_MULTIPLE",
    "STATUS_INSUFFICIENT",
    "STATUS_KILL",
    "STATUS_OK",
    "STATUS_WATCH",
    "TRACKING_GAP_KILL_PP",
    "TRACKING_GAP_WATCH_PP",
    "UNKNOWN_SLIPPAGE_WATCH_SHARE",
    "V8_LIVE_START",
    "capacity_check",
    "compare_live_to_backtest",
    "criteria_table",
    "daily_equity",
    "drawdown_status",
    "evaluate_decay",
    "max_drawdown_pct",
    "overall_status",
    "slippage_drift",
]
