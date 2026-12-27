"""Keep the stored V8 universe panel current.

V8 reads its cross-section out of ``PriceData``.  The staged CSV panel
(``data/stage_a``) is a snapshot cut on one date, so the live book needs the
missing tail fetched and spliced onto the stored scale before the engine can
decide.

The splice is the whole point.  Yahoo re-bases its adjusted prices for every
dividend, so a bar fetched today is on a different scale than the history that
was staged months ago; appending it raw prints a fake return on the join date.
The tail is rescaled so the last date both series share matches the stored
close exactly, and only the bars after it are kept.

The refresh is a no-op when the previous completed session is already stored,
so the background worker can call it as often as it likes.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Max, Window
from django.db.models.functions import RowNumber

from trading.models import PriceData, Stock
from trading.services.market_calendar import expected_decision_session

logger = logging.getLogger(__name__)

#: How far back to re-fetch.  The splice needs at least one shared session to
#: measure the scale ratio, and a weekend or a holiday can eat several days.
REFRESH_LOOKBACK_DAYS = 10
#: How many trailing stored sessions to read per ticker as splice anchors.
ANCHOR_ROWS = 15
#: How far back to look for the session the cross-section is actually on.
CROSS_SECTION_LOOKBACK_DAYS = 30
#: A session only counts as the panel's last session when at least this share
#: of the busiest recent session's tickers carry a bar on it.  High enough that
#: a half-written cross-section (a refresh that died mid-run) still reads as
#: stale and gets retried, low enough to tolerate index churn.
CROSS_SECTION_QUORUM = 0.9
#: A failed fetch must not turn every cycle into another 600-request burst.
REFRESH_COOLDOWN_SECONDS = 600.0
#: How often the background worker checks whether the panel is stale.
REFRESH_INTERVAL_SECONDS = 900.0

BATCH = 5000

#: ``PriceData`` stores prices as ``DecimalField(max_digits=12, decimal_places=4)``.
MAX_PRICE = 99999999.9999

Bar = Tuple[date, float, float, float, float, float, str, Optional[int]]


def _dec(value: float) -> Decimal:
    return Decimal(str(round(float(value), 4)))


def universe_tickers() -> List[str]:
    """Every ticker the stored V8 panel reads (cross-section + references)."""

    return sorted(
        Stock.objects.filter(price_data__isnull=False)
        .values_list("ticker", flat=True)
        .distinct()
    )


def panel_last_session() -> Optional[date]:
    """Newest stored session the V8 cross-section is actually on.

    ``MAX(date)`` alone is not the cross-section's session.  The V10.1 history
    tickers share ``trading_pricedata`` and are refreshed by another job, so a
    handful of names can sit a session ahead of the book: on the live database
    2026-12-23 held 3 non-reference tickers against 598 on 2026-12-22.  Taking
    the global max made ``panel_is_stale`` report False while the engine failed
    closed on an incomplete cross-section, so the refresh never ran.

    A session only counts when a quorum of the busiest recent session's tickers
    carry a bar on it.  The window is bounded so this stays a cheap aggregate
    for the /healthz probe.
    """

    from trading.services.strategy_v8 import REFERENCE_TICKERS

    newest = PriceData.objects.aggregate(last=Max("date"))["last"]
    if newest is None:
        return None
    rows = list(
        PriceData.objects.filter(
            date__gte=newest - timedelta(days=CROSS_SECTION_LOOKBACK_DAYS)
        )
        .exclude(stock__ticker__in=REFERENCE_TICKERS)
        .values("date")
        .annotate(n=Count("id"))
        .order_by("-date")
    )
    if not rows:
        # No non-reference bar inside the window: a reference ticker is far
        # ahead of the book.  Report the newest cross-section date we do have
        # so the probe stays informative; it is stale either way.
        return (
            PriceData.objects.exclude(stock__ticker__in=REFERENCE_TICKERS)
            .aggregate(last=Max("date"))["last"]
        )
    threshold = max(row["n"] for row in rows) * CROSS_SECTION_QUORUM
    for row in rows:
        if row["n"] >= threshold:
            return row["date"]
    return rows[-1]["date"]


def panel_is_stale(expected: Optional[date] = None) -> bool:
    """True when the previous completed session is not stored yet."""

    expected = expected or expected_decision_session()
    last = panel_last_session()
    return last is None or last < expected


def _stored_closes(
    tickers: Optional[Sequence[str]] = None,
) -> Dict[str, Dict[date, float]]:
    """The last ``ANCHOR_ROWS`` stored closes per ticker -- the splice anchor.

    Anchored on ``adjusted_close``: that is the scale ``fetch_adjusted`` returns
    and ``V8Engine.load_panel`` marks the book at.  The Yahoo downloader stores
    the raw ``close`` beside it, so anchoring on ``close`` measured the ratio as
    ``adj / raw`` and put every appended bar on the wrong scale.

    The window is per ticker, not a global lookback: a name whose newest bar is
    older than a fixed window would have no anchor and be skipped forever.
    """

    qs = PriceData.objects.annotate(
        rn=Window(
            expression=RowNumber(),
            partition_by=[F("stock_id")],
            order_by=F("date").desc(),
        )
    ).filter(rn__lte=ANCHOR_ROWS)
    if tickers is not None:
        qs = qs.filter(stock__ticker__in=list(tickers))
    out: Dict[str, Dict[date, float]] = {}
    for ticker, day, adjusted in qs.values_list(
        "stock__ticker", "date", "adjusted_close"
    ):
        if adjusted is None or float(adjusted) <= 0:
            continue
        out.setdefault(ticker, {})[day] = float(adjusted)
    return out


def fetch_adjusted(
    ticker: str, start: date, end: date
) -> List[Bar]:
    """Yahoo bars on the adjusted scale, with their provenance.

    ``trading.services.yahoo_bars.fetch`` returns raw OHLC plus the adjusted
    close.  The V8 panel is stored on the adjusted scale (``close ==
    adjusted_close``), so the raw fields are multiplied by ``adj / close`` and
    the volume divided by the same factor -- the same conversion
    ``V8Engine.load_panel`` applies.
    """

    from trading.services.yahoo_bars import fetch

    out: List[Bar] = []
    for day, o, h, l, c, v, adj, kind, minute in fetch(ticker, start, end):
        if adj is None or adj <= 0 or c <= 0:
            continue
        factor = adj / c
        out.append(
            (
                day,
                o * factor,
                h * factor,
                l * factor,
                adj,
                v / factor if factor else v,
                kind,
                minute,
            )
        )
    return out


#: Private alias kept for the existing tests and callers.
_fetch_adjusted = fetch_adjusted


def splice(
    stored: Dict[date, float], bars: List[Bar]
) -> Tuple[List[Bar], Optional[float]]:
    """Rescale ``bars`` onto the stored scale and keep only the new sessions.

    Returns the new bars and the scale ratio (``None`` when the two series
    share no date, in which case nothing is appended).
    """

    if not bars or not stored:
        return [], None
    common = [bar[0] for bar in bars if bar[0] in stored]
    if not common:
        return [], None
    last = max(common)
    anchor = next(bar for bar in bars if bar[0] == last)
    stored_close = stored[last]
    if anchor[4] <= 0 or stored_close <= 0:
        return [], None
    ratio = anchor[4] / stored_close
    out = [
        (
            day,
            o / ratio,
            h / ratio,
            l / ratio,
            c / ratio,
            v,
            kind,
            minute,
        )
        for day, o, h, l, c, v, kind, minute in bars
        if day > last
    ]
    return out, ratio


def _upsert(ticker: str, rows: List[Bar]) -> int:
    """Write ``rows`` for ``ticker``; returns the number of bars written."""

    if not rows:
        return 0
    stock, _ = Stock.objects.get_or_create(
        ticker=ticker, defaults={"name": ticker, "is_active": True}
    )
    objs = []
    for day, o, h, l, c, v, kind, minute in rows:
        if max(o, h, l, c) > MAX_PRICE:
            continue
        objs.append(
            PriceData(
                stock=stock,
                date=day,
                open_price=_dec(o),
                high=_dec(h),
                low=_dec(l),
                close=_dec(c),
                volume=int(v),
                adjusted_close=_dec(c),
                session_kind=kind,
                close_minute_et=minute,
            )
        )
    for start in range(0, len(objs), BATCH):
        PriceData.objects.bulk_create(
            objs[start : start + BATCH],
            update_conflicts=True,
            unique_fields=["stock", "date"],
            update_fields=[
                "open_price",
                "high",
                "low",
                "close",
                "volume",
                "adjusted_close",
                "session_kind",
                "close_minute_et",
            ],
        )
    if objs:
        # New bars must be visible immediately: the dashboard's latest-close
        # cache (60 s TTL) and the simulator's in-process panel (300 s TTL)
        # would otherwise keep serving the previous session after a refresh.
        from trading.services.price_cache import invalidate_latest_close_cache

        invalidate_latest_close_cache(tickers=[ticker])
        try:
            from trading.services.v8_simulator import invalidate_db_panel_cache

            invalidate_db_panel_cache()
        except Exception as exc:  # noqa: BLE001 - cache hint only
            logger.debug("[V8Panel] simulator cache note: %s", exc)
    return len(objs)


def refresh_v8_panel(
    *,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
    expected: Optional[date] = None,
    tickers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Fetch the missing tail for every universe ticker and splice it in.

    ``fetcher`` is injectable so tests can prove the path without a network
    call.  A ticker that fails is reported and does not abort the others.
    """

    expected = expected or expected_decision_session()
    names = tickers if tickers is not None else universe_tickers()
    stored = _stored_closes(names)

    if fetcher is None:
        fetcher = fetch_adjusted

    written = 0
    updated = 0
    failed: List[str] = []
    skipped = 0
    for ticker in names:
        anchor = stored.get(ticker)
        if not anchor:
            skipped += 1
            continue
        last = max(anchor)
        if last >= expected:
            continue
        since = last - timedelta(days=REFRESH_LOOKBACK_DAYS)
        try:
            bars = fetcher(ticker, since, expected)
        except Exception as exc:  # noqa: BLE001 - one ticker must not kill the run
            logger.warning("[V8Panel] %s fetch failed: %s", ticker, exc)
            failed.append(ticker)
            continue
        new_rows, _ = splice(anchor, bars)
        if not new_rows:
            continue
        with transaction.atomic():
            written += _upsert(ticker, new_rows)
        updated += 1

    return {
        "attempted": True,
        "expected": expected.isoformat(),
        "tickers": len(names),
        "updated": updated,
        "written": written,
        "failed": failed,
        "skipped": skipped,
    }


_REFRESH_LOCK = threading.Lock()
_REFRESH_THREAD: Optional[threading.Thread] = None
_REFRESH_STOP = threading.Event()
_REFRESH_STARTED_LOCK = threading.Lock()
_LAST_REFRESH_ATTEMPT: Optional[float] = None
_LAST_REFRESH_RESULT: Optional[Dict[str, Any]] = None

#: A stale panel blocks every V8 decision, so it is alerted once per expected
#: session instead of on every 15-minute refresh attempt.
STALE_ALERT_CACHE_PREFIX = "v8_panel_stale_alert_"
_LAST_STALE_ALERT: Optional[str] = None


def alert_stale_panel(
    expected: date, result: Optional[Dict[str, Any]] = None
) -> bool:
    """Publish one alert per expected session while the panel stays stale.

    Returns True when an alert was published.  The dedupe key is the expected
    session, so a refresh that keeps failing does not spam the notification
    feed every 15 minutes; the next session gets its own alert.
    """

    global _LAST_STALE_ALERT
    session = expected.isoformat()
    if _LAST_STALE_ALERT == session:
        return False
    try:
        if not cache.add(f"{STALE_ALERT_CACHE_PREFIX}{session}", 1, timeout=6 * 3600):
            _LAST_STALE_ALERT = session
            return False
    except Exception as exc:  # noqa: BLE001 - cache is best effort
        logger.debug("[V8Panel] stale alert dedupe note: %s", exc)
    _LAST_STALE_ALERT = session
    last = panel_last_session()
    failed = list((result or {}).get("failed") or [])
    try:
        from trading.services.notification_service import get_notification_publisher

        get_notification_publisher().publish_alert(
            title="V8 panel is stale",
            message=(
                f"The V8 cross-section is on {last or 'no session'} but the "
                f"previous completed session is {session}. V8 will not trade "
                f"until the missing bars are stored ({len(failed)} tickers "
                "failed to fetch)."
            ),
            alert_type="WARNING",
            details={
                "expected_session": session,
                "last_session": last.isoformat() if last else None,
                "failed": failed[:20],
            },
        )
    except Exception as exc:  # noqa: BLE001 - an alert must not kill a cycle
        logger.debug("[V8Panel] stale alert note: %s", exc)
    return True


def refresh_v8_panel_if_stale(
    *,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
    cooldown_seconds: float = REFRESH_COOLDOWN_SECONDS,
    expected: Optional[date] = None,
) -> Dict[str, Any]:
    """Refresh the panel only when the previous completed session is missing."""

    global _LAST_REFRESH_ATTEMPT, _LAST_REFRESH_RESULT
    expected = expected or expected_decision_session()
    if not panel_is_stale(expected):
        return {
            "attempted": False,
            "reason": "up_to_date",
            "expected": expected.isoformat(),
        }

    now = time.monotonic()
    with _REFRESH_LOCK:
        if (
            _LAST_REFRESH_ATTEMPT is not None
            and now - _LAST_REFRESH_ATTEMPT < cooldown_seconds
        ):
            return {
                "attempted": False,
                "reason": "cooldown",
                "expected": expected.isoformat(),
            }
        _LAST_REFRESH_ATTEMPT = now
        try:
            result = refresh_v8_panel(fetcher=fetcher, expected=expected)
        except Exception as exc:  # noqa: BLE001 - must not kill a cycle
            logger.warning("[V8Panel] refresh failed: %s", exc)
            result = {
                "attempted": True,
                "expected": expected.isoformat(),
                "error": str(exc),
            }
        _LAST_REFRESH_RESULT = result
        if panel_is_stale(expected):
            alert_stale_panel(expected, result)
        return result


def start_v8_panel_refresh_thread(
    interval_seconds: float = REFRESH_INTERVAL_SECONDS,
) -> threading.Thread:
    """Background worker that keeps the V8 panel current each session."""

    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            return _REFRESH_THREAD
        _REFRESH_STOP.clear()

        def _worker():
            while not _REFRESH_STOP.is_set():
                try:
                    refresh_v8_panel_if_stale()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[V8Panel] background refresh note: %s", exc)
                if _REFRESH_STOP.wait(max(60.0, float(interval_seconds))):
                    break

        thread = threading.Thread(
            target=_worker, daemon=True, name="V8PanelRefreshThread"
        )
        thread.start()
        _REFRESH_THREAD = thread
        logger.info("[V8Panel] Daily refresh worker started.")
        return thread


def stop_v8_panel_refresh_thread(timeout: float = 2.0) -> None:
    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        _REFRESH_STOP.set()
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            _REFRESH_THREAD.join(timeout=timeout)
        _REFRESH_THREAD = None


__all__ = [
    "ANCHOR_ROWS",
    "CROSS_SECTION_LOOKBACK_DAYS",
    "CROSS_SECTION_QUORUM",
    "REFRESH_COOLDOWN_SECONDS",
    "REFRESH_INTERVAL_SECONDS",
    "REFRESH_LOOKBACK_DAYS",
    "STALE_ALERT_CACHE_PREFIX",
    "alert_stale_panel",
    "panel_is_stale",
    "panel_last_session",
    "refresh_v8_panel",
    "refresh_v8_panel_if_stale",
    "splice",
    "start_v8_panel_refresh_thread",
    "stop_v8_panel_refresh_thread",
    "universe_tickers",
]
