"""Backfill ``EquitySnapshot`` from the broker's own account-value history.

The desk hero chart reads ``EquitySnapshot`` (falling back to
``PerformanceMetric``).  Nothing wrote either table before auto-trading was
switched on, so the hero rendered its empty state even though the connected
brokerage already had real account value on record.

Two sources, tried in order:

1. SnapTrade ``get_account_balance_history`` — daily total account value for
   the connected account.  The endpoint is experimental and disabled on some
   plans, so a failure here is expected and not an error.
2. Alpaca ``/v2/account/portfolio/history`` — the broker's own daily equity
   curve, used when direct Alpaca keys are configured.

Backfilled rows carry ``source="backfill"`` and are exempt from the 90-day
snapshot retention prune (see ``EquitySnapshot.record_snapshot``), so the
curve survives the next trade fill.  When neither source returns at least two
dated points the hero keeps its empty state rather than showing a fabricated
line.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio

logger = logging.getLogger(__name__)

#: ``EquitySnapshot.source`` for rows written here.
BACKFILL_SOURCE = EquitySnapshot.BACKFILL_SOURCE
#: How far back to ask the broker for.  The hero's 1Y tab slices 252 sessions.
BACKFILL_DAYS = 365
#: Daily points are stamped at the close of the session they describe.
MARKET_TZ = ZoneInfo("America/New_York")
SESSION_CLOSE = time(16, 0)

Point = Tuple[date, Decimal]
Source = Tuple[str, Callable[[Portfolio], List[Point]]]


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _as_decimal(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        return Decimal(str(value).strip().replace("$", "").replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _clean(points: Sequence[Point], cutoff: date) -> List[Point]:
    """Drop pre-funding zeros, duplicates and anything older than ``cutoff``.

    The broker returns a full year of rows even for an account that was only
    funded in October, so the leading zeros are the norm, not an anomaly.  A
    zero point would also make ``_perf()`` refuse the whole series.
    """

    by_day: Dict[date, Decimal] = {}
    for day, value in points:
        if day is None or value is None:
            continue
        if day < cutoff or value <= 0:
            continue
        by_day[day] = value
    return sorted(by_day.items())


def fetch_snaptrade_balance_history(portfolio: Portfolio) -> List[Point]:
    """Daily total account value from SnapTrade's balance-history endpoint."""

    if not (
        getattr(portfolio, "snaptrade_user_id", "")
        and getattr(portfolio, "snaptrade_account_id", "")
        and getattr(portfolio, "snaptrade_user_secret", "")
    ):
        return []

    from trading.services.snaptrade_client import (
        _extract_snaptrade_val,
        get_trading_executor,
    )

    executor = get_trading_executor()
    response = executor.snaptrade.account_information.get_account_balance_history(
        user_id=portfolio.snaptrade_user_id,
        user_secret=portfolio.snaptrade_user_secret,
        account_id=portfolio.snaptrade_account_id,
    )
    body = getattr(response, "body", response)
    items = _extract_snaptrade_val(body, "data") or []
    points: List[Point] = []
    for item in items:
        day = _as_date(_extract_snaptrade_val(item, "date"))
        value = _as_decimal(_extract_snaptrade_val(item, "total_value"))
        if day is not None and value is not None:
            points.append((day, value))
    return points


def fetch_alpaca_portfolio_history(
    portfolio: Optional[Portfolio] = None,
    client: Any = None,
    period: str = "1y",
    timeframe: str = "1D",
) -> List[Point]:
    """Daily equity curve from Alpaca's own portfolio-history endpoint."""

    if client is None:
        from trading.services.alpaca_client import AlpacaClient

        client = AlpacaClient()
    if not (getattr(client, "api_key", "") and getattr(client, "secret_key", "")):
        return []

    payload = client.request(
        "GET",
        "account/portfolio/history",
        params={"period": period, "timeframe": timeframe},
    )
    stamps = payload.get("timestamp") or []
    equities = payload.get("equity") or []
    points: List[Point] = []
    for stamp, value in zip(stamps, equities):
        try:
            day = datetime.fromtimestamp(int(stamp), tz=dt_timezone.utc).date()
        except (TypeError, ValueError, OSError):
            continue
        equity = _as_decimal(value)
        if equity is not None:
            points.append((day, equity))
    return points


def default_sources() -> List[Source]:
    return [
        ("snaptrade_balance_history", fetch_snaptrade_balance_history),
        ("alpaca_portfolio_history", fetch_alpaca_portfolio_history),
    ]


def _point_timestamp(day: date, now: datetime) -> datetime:
    stamp = datetime.combine(day, SESSION_CLOSE, tzinfo=MARKET_TZ)
    return min(stamp, now)


def _write_points(
    portfolio: Portfolio,
    points: Sequence[Point],
    source_label: str,
    dry_run: bool = False,
) -> int:
    """Replace the portfolio's backfilled rows with ``points`` (oldest first)."""

    now = timezone.now()
    peak = Decimal("0")
    rows: List[EquitySnapshot] = []
    for day, equity in points:
        peak = max(peak, equity)
        drawdown = Decimal("0.00")
        if peak > 0 and equity < peak:
            drawdown = ((peak - equity) / peak * Decimal("100")).quantize(
                Decimal("0.01")
            )
        rows.append(
            EquitySnapshot(
                portfolio=portfolio,
                timestamp=_point_timestamp(day, now),
                total_equity=equity.quantize(Decimal("0.01")),
                # The broker's history carries total account value only; the
                # cash/positions split is unknown, so it stays at zero rather
                # than inventing a plausible-looking number.
                cash_balance=Decimal("0.00"),
                positions_value=Decimal("0.00"),
                drawdown_pct=drawdown,
                source=BACKFILL_SOURCE,
                metadata={
                    "peak_equity": str(peak),
                    "backfill_source": source_label,
                    "split_known": False,
                },
            )
        )
    if dry_run:
        return len(rows)

    with transaction.atomic():
        EquitySnapshot.objects.filter(
            portfolio=portfolio, source=BACKFILL_SOURCE
        ).delete()
        EquitySnapshot.objects.bulk_create(rows, batch_size=200)
    return len(rows)


def backfill_equity_snapshots(
    portfolio: Portfolio,
    *,
    days: int = BACKFILL_DAYS,
    dry_run: bool = False,
    sources: Optional[Sequence[Source]] = None,
) -> Dict[str, Any]:
    """Write daily ``EquitySnapshot`` rows from the first source that answers."""

    cutoff = timezone.now().date() - timedelta(days=days)
    attempts: List[Dict[str, Any]] = []
    for name, fetch in sources if sources is not None else default_sources():
        try:
            raw = fetch(portfolio)
        except Exception as exc:  # noqa: BLE001 - a dead source must not stop the next
            attempts.append({"source": name, "error": str(exc)[:200]})
            logger.info("[EquityBackfill] %s unavailable: %s", name, exc)
            continue
        points = _clean(raw, cutoff)
        if len(points) < 2:
            attempts.append({"source": name, "points": len(points)})
            continue
        written = _write_points(portfolio, points, name, dry_run=dry_run)
        logger.info(
            "[EquityBackfill] %s wrote %s points for portfolio %s (%s..%s)",
            name,
            written,
            portfolio.pk,
            points[0][0],
            points[-1][0],
        )
        return {
            "ok": True,
            "source": name,
            "points": len(points),
            "written": written,
            "first": points[0][0].isoformat(),
            "last": points[-1][0].isoformat(),
            "attempts": attempts,
        }
    return {"ok": False, "written": 0, "attempts": attempts}


def target_portfolio() -> Optional[Portfolio]:
    """The book the engine trades, falling back to the first active one."""

    from trading.models import SystemSettings

    try:
        target = SystemSettings.get_settings().target_portfolio
    except Exception:  # noqa: BLE001 - settings row may not exist yet
        target = None
    if target is not None:
        return target
    return Portfolio.objects.filter(is_active=True).order_by("id").first()


def backfill_equity_if_empty(portfolio: Optional[Portfolio] = None) -> Dict[str, Any]:
    """Backfill only when the desk hero has no curve yet.

    Called once at ``run_autotrader`` boot.  A portfolio that already has two
    dated snapshots is left alone, so a restart never rewrites the curve.
    """

    portfolio = portfolio or target_portfolio()
    if portfolio is None:
        return {"ok": False, "reason": "no_portfolio", "written": 0}
    if EquitySnapshot.objects.filter(portfolio=portfolio).count() >= 2:
        return {"ok": True, "reason": "already_populated", "written": 0}
    result = backfill_equity_snapshots(portfolio)
    result.setdefault("reason", "backfilled" if result.get("ok") else "no_source")
    return result


__all__ = [
    "BACKFILL_DAYS",
    "BACKFILL_SOURCE",
    "backfill_equity_if_empty",
    "backfill_equity_snapshots",
    "default_sources",
    "fetch_alpaca_portfolio_history",
    "fetch_snaptrade_balance_history",
    "target_portfolio",
]
