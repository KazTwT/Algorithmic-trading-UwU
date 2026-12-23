"""On-demand V10.1 price-history health check and backfill.

The live host reads `trading_pricedata`; a fresh deployment (or a data cache
eviction) can leave that table without QQQ, which makes every V10.1 cycle skip.
This service reports exactly which ticker/date range is missing and can fetch
the four-fund ETF history with the same Yahoo downloader as
``seed_v10_history``.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional

from django.db.models import Count, Max, Min

from trading.models import PriceData, Stock
from trading.services.market_calendar import (
    expected_decision_session,
    get_eastern_time,
    get_market_close_minute,
    is_trading_day,
)
from trading.services.overnight_policy import OVERNIGHT_ERA_START

logger = logging.getLogger(__name__)

HISTORY_TICKERS = ("QQQ", "TQQQ", "QLD", "BIL")
DEFAULT_START = date(2010, 1, 1)
DEFAULT_END = date(2030, 1, 1)
MIN_HISTORY_ROWS = 200
# Readiness only needs the sessions the V10 ladder can actually read (SMA200 +
# 20-day vol).  Older rows must not block a cycle: one 2016 raw-only bar would
# otherwise keep the host permanently not-ready and re-fetch all of history.
# Covers the full SMA200 (≈280 calendar days) plus the vol20 window.  A gap
# anywhere the ladder can read must block the plan, but an older raw-only bar
# outside this range must not (see #57).
DIAGNOSTIC_LOOKBACK_DAYS = 350
REFRESH_LOOKBACK_DAYS = 350

# The desk render asks for the V10 data fingerprint three times (the regime
# card, the shell chrome and the replay cache key) and each call is a full
# aggregate over the four rotation tickers.  Memoise it for the life of the
# request, the same way SystemSettings.get_settings() does; the memo is only
# armed by the request_started signal (trading.apps), so tests and background
# threads keep the exact per-call semantics.
_fingerprint_memo = threading.local()


def v10_data_fingerprint() -> tuple[int, int, Optional[date]]:
    """``(rows, max_id, last)`` over the V10 rotation tickers.

    Used as the cache key for everything derived from the stored V10 series:
    a new or corrected bar changes the fingerprint and invalidates the cached
    replay.  Memoised per request so one page render pays for it once.
    """
    if getattr(_fingerprint_memo, "active", False):
        memo = getattr(_fingerprint_memo, "value", None)
        if memo is not None:
            return memo
    stats = PriceData.objects.filter(
        stock__ticker__in=HISTORY_TICKERS
    ).aggregate(rows=Count("id"), max_id=Max("id"), last=Max("date"))
    value = (stats["rows"], stats["max_id"], stats["last"])
    if getattr(_fingerprint_memo, "active", False):
        _fingerprint_memo.value = value
    return value


def completed_sessions_only(
    bars: List[Any], now: Optional[datetime] = None
) -> List[Any]:
    """Drop a same-day bar until that session has actually closed.

    Yahoo (and most daily feeds) return a live partial bar while the market is
    open.  Storing it as a closing price makes the V10.1 ladder read an
    unfinished session and size an order against it.  After the regular/early
    close the bar is final and is kept.
    """

    now_et = now or get_eastern_time()
    today = now_et.date()
    minute = now_et.hour * 60 + now_et.minute
    today_complete = minute >= get_market_close_minute(today)

    def _bar_day(bar):
        # Support both the tuple bars used by the V10 fetchers and the dict
        # bars returned by the legacy provider client.
        return bar.get("date") if isinstance(bar, dict) else bar[0]

    return [
        bar
        for bar in bars
        if is_trading_day(_bar_day(bar))
        and (
            _bar_day(bar) < today
            or (_bar_day(bar) == today and today_complete)
        )
    ]


def _required_sessions(start: date, end: date) -> List[date]:
    """Every NYSE session in ``[start, end]`` inclusive."""

    sessions: List[date] = []
    cursor = start
    while cursor <= end:
        if is_trading_day(cursor):
            sessions.append(cursor)
        cursor += timedelta(days=1)
    return sessions


def _ticker_is_stale(row: Dict[str, Any], expected_iso: str) -> bool:
    last = row.get("last")
    return (
        int(row.get("rows") or 0) < MIN_HISTORY_ROWS
        or last is None
        or str(last) < expected_iso
        # A newer partial bar can hide the fact that the completed session
        # itself is missing.  Check for that date explicitly instead of
        # trusting MAX(date) alone.
        or not row.get("expected_present", True)
        or int(row.get("missing_adjusted") or 0) > 0
        or int(row.get("invalid_close") or 0) > 0
        # A gap *inside* the SMA200/vol20 window shifts the indicators
        # without changing the first/last row, so row counts alone cannot
        # detect it.
        or int(row.get("missing_sessions") or 0) > 0
        # A present bar with unknown/extended/overnight provenance is
        # dropped by the engine, shifting the SMA200 window.  Treat it as
        # stale so the auto-repair re-fetches and stamps the session.
        or int(row.get("unverified_recent") or 0) > 0
    )


def stale_tickers(
    diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    expected: Optional[date] = None,
) -> List[str]:
    """The V10 funds that lack a session the indicators can read."""

    diag = diagnostics or history_diagnostics()
    expected_day = expected or expected_decision_session()
    expected_iso = expected_day.isoformat()
    return [
        ticker
        for ticker in HISTORY_TICKERS
        if _ticker_is_stale(diag.get(ticker) or {}, expected_iso)
    ]


def history_is_stale(
    diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    expected: Optional[date] = None,
) -> bool:
    """True when any V10 fund lacks a session the indicators can read."""

    return bool(stale_tickers(diagnostics, expected))


def history_diagnostics(
    tickers: Iterable[str] = HISTORY_TICKERS,
    expected: Optional[date] = None,
) -> Dict[str, Dict[str, Any]]:
    tickers = list(tickers)
    expected = expected or expected_decision_session()
    window_start = expected - timedelta(days=DIAGNOSTIC_LOOKBACK_DAYS)
    # Two queries for the whole basket, not two per ticker.  The readiness
    # checks used to be eight round trips each (missing sessions, bad closes,
    # unverified provenance, expected bar); a remote Postgres round trip costs
    # ~60ms and this runs on every /healthz probe.
    scan_start = min(window_start, OVERNIGHT_ERA_START)
    aggregates = {
        row["stock__ticker"]: row
        for row in PriceData.objects.filter(stock__ticker__in=tickers)
        .values("stock__ticker")
        .annotate(rows=Count("id"), first=Min("date"), last=Max("date"))
    }
    window_by_ticker: Dict[str, List[tuple]] = {ticker: [] for ticker in tickers}
    for ticker, day, adjusted, close, kind, minute in (
        PriceData.objects.filter(
            stock__ticker__in=tickers, date__gte=scan_start
        ).values_list(
            "stock__ticker",
            "date",
            "adjusted_close",
            "close",
            "session_kind",
            "close_minute_et",
        )
    ):
        window_by_ticker.setdefault(ticker, []).append(
            (day, adjusted, close, kind, minute)
        )

    diagnostics: Dict[str, Dict[str, Any]] = {}
    for ticker in tickers:
        agg = aggregates.get(ticker) or {"rows": 0, "first": None, "last": None}
        rows_count = int(agg["rows"] or 0)
        # Only rows the V10 ladder can read matter for readiness.  An ancient
        # raw-only bar outside the lookback window must not block trading.
        window_rows = window_by_ticker.get(ticker) or []
        # A gap anywhere inside the stored indicator range is fatal to SMA200 /
        # vol20.  Check every session in [max(window_start, first_row), expected]
        # so a gap in the SMA200 tail (not just the last 60 sessions) is caught.
        range_start = window_start
        first_seen = agg["first"]
        if first_seen and first_seen > range_start:
            range_start = first_seen
        required_sessions = _required_sessions(range_start, expected)
        present = {row[0] for row in window_rows if row[0] >= range_start}
        missing_sessions = sum(
            1 for day in required_sessions if day not in present
        )
        recent = [row for row in window_rows if row[0] >= window_start]
        overnight = [row for row in window_rows if row[0] >= OVERNIGHT_ERA_START]
        diagnostics[ticker] = {
            "rows": rows_count,
            "first": agg["first"].isoformat() if agg["first"] else None,
            "last": agg["last"].isoformat() if agg["last"] else None,
            "expected_present": expected in present,
            "missing_sessions": missing_sessions,
            # A NULL or non-positive adjusted close is unusable: ``load_bars``
            # drops the row, which shifts the SMA200/vol20 window while the
            # date/row counts still look complete.  Both cases must force a
            # re-fetch, exactly like a raw-only row.
            "missing_adjusted": sum(
                1
                for row in recent
                if row[1] is None or row[1] <= 0
            ),
            # ``close`` is NOT NULL, so a null check is dead.  A stored close
            # of zero (or negative) is the real bad row: the V10 ladder would
            # read it as a valid session close.  Such a bar must be re-fetched.
            "invalid_close": sum(1 for row in recent if row[2] <= 0),
            # Rows on/after the 23/5 launch that cannot prove an RTH close.
            # They are deliberately not auto-refetched: a legacy daily feed
            # cannot manufacture the missing provenance, so the engine must
            # fail closed until a session-aware feed supplies it.
            "unverified_close": sum(
                1 for row in overnight if not _bar_is_verified(row)
            ),
            # The subset inside the SMA200/vol20 window: the engine refuses a
            # plan when any of these bars is present but unverified, because
            # dropping it would shift the indicators.
            "unverified_recent": sum(
                1
                for row in recent
                if row[0] >= OVERNIGHT_ERA_START and not _bar_is_verified(row)
            ),
            "unverified_expected": any(
                row[0] == expected and not _bar_is_verified(row)
                for row in window_rows
            ),
        }
    return diagnostics


def _bar_is_verified(row) -> bool:
    """True when a stored bar proves an RTH close (session kind + minute)."""

    return row[3] == PriceData.SESSION_RTH and row[4] is not None


def provider_daily_bar_fields(day: date) -> Dict[str, Any]:
    """Provenance for a daily bar returned by the price providers.

    ``massive_client.fetch_stock_data`` asks Yahoo/Polygon for ``timespan=day``
    aggregates, which are regular-session bars.  Post-launch rows must say so
    explicitly; the default ``unknown`` is refused by the V10 engine as an
    unverified close, which used to leave a refreshed universe unable to plan
    until an operator ran ``seed_v10_history`` manually.
    """

    return {
        "session_kind": PriceData.SESSION_RTH,
        "close_minute_et": get_market_close_minute(day),
    }


def _quantize(value: float) -> Decimal:
    return Decimal(str(round(float(value), 4)))


def _upsert(ticker: str, bars: List[Any]) -> int:
    stock, _ = Stock.objects.get_or_create(
        ticker=ticker, defaults={"name": f"{ticker} ETF", "sector": "ETF"}
    )
    stock.name = stock.name or f"{ticker} ETF"
    stock.sector = stock.sector or "ETF"
    stock.is_active = True
    stock.save(update_fields=["name", "sector", "is_active"])

    existing = {
        row[0]: (row[1], row[2])
        for row in PriceData.objects.filter(stock=stock).values_list(
            "date", "id", "adjusted_close"
        )
    }
    to_create = []
    to_update = []
    for bar in bars:
        day, open_, high, low, close, volume, adjusted = bar[:7]
        if len(bar) >= 9:
            session_kind, close_minute = bar[7], bar[8]
        else:
            # A test or legacy fetcher returned the old 7-tuple.  Pre-launch
            # daily bars are RTH by construction; an unstamped post-launch bar
            # is not proof of an RTH close, so fail closed.
            session_kind = (
                PriceData.SESSION_RTH
                if day < OVERNIGHT_ERA_START
                else PriceData.SESSION_UNKNOWN
            )
            close_minute = (
                get_market_close_minute(day)
                if session_kind == PriceData.SESSION_RTH
                else None
            )
        if day in existing:
            existing_id, existing_adjusted = existing[day]
            # A provider response that omits adjclose (e.g. a partial re-fetch
            # or a transient upstream gap) must not erase a valid adjusted
            # close already stored for that session.
            if adjusted is None and existing_adjusted is not None:
                adjusted = existing_adjusted
        else:
            existing_id = None
        values = dict(
            open_price=_quantize(open_),
            high=_quantize(high),
            low=_quantize(low),
            close=_quantize(close),
            volume=int(volume),
            adjusted_close=(
                _quantize(adjusted) if adjusted is not None else None
            ),
            session_kind=session_kind,
            close_minute_et=close_minute,
        )
        if existing_id is not None:
            to_update.append(
                PriceData(id=existing_id, stock=stock, date=day, **values)
            )
        else:
            to_create.append(PriceData(stock=stock, date=day, **values))
    if to_create:
        PriceData.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        PriceData.objects.bulk_update(
            to_update,
            [
                "open_price",
                "high",
                "low",
                "close",
                "volume",
                "adjusted_close",
                "session_kind",
                "close_minute_et",
            ],
            batch_size=500,
        )
    if to_create or to_update:
        from trading.services.price_cache import invalidate_latest_close_cache

        invalidate_latest_close_cache(stock_ids=[stock.id])
    # Rows written, not just inserted: a repair updates existing dates and
    # must not report "fetched: 0".
    return len(to_create) + len(to_update)


def ensure_v10_history(
    *,
    min_rows: int = MIN_HISTORY_ROWS,
    start: date = DEFAULT_START,
    end: Optional[date] = None,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
) -> Dict[str, Any]:
    """Fetch missing/stale V10 ETF history. Returns a diagnostics payload.

    ``fetcher`` is injectable so tests can prove the backfill path without a
    network call. A failed ticker is reported and does not abort the others.
    """

    end = end or get_eastern_time().date()
    diag = history_diagnostics()
    # The host acts on the previous completed NYSE session.  Comparing to a
    # fixed 7-day window let a Monday open run Friday's decision for two more
    # days before a backfill was considered necessary.
    expected = expected_decision_session().isoformat()
    missing = []
    for ticker in HISTORY_TICKERS:
        row = diag[ticker]
        last = row["last"]
        if (
            row["rows"] < min_rows
            or last is None
            or str(last) < expected
            or not row.get("expected_present", True)
            # A row without an adjusted close is raw-only.  The V10 feed would
            # silently treat it as already adjusted, so a split in the series
            # would look like a real crash. It is incomplete history and must
            # be re-fetched, not accepted because the row count is high.
            or row["missing_adjusted"] > 0
            or int(row.get("invalid_close") or 0) > 0
            or int(row.get("missing_sessions") or 0) > 0
            # A present bar with unknown/extended/overnight provenance is
            # dropped by the engine, shifting the SMA200 window.  Treat it as
            # stale so the auto-repair re-fetches and stamps the session.
            or int(row.get("unverified_recent") or 0) > 0
        ):
            missing.append(ticker)

    if not missing:
        return {"attempted": False, "missing": [], "diagnostics": diag}

    if fetcher is None:
        from trading.management.commands.seed_v10_history import fetch as fetcher

    from trading.management.commands.seed_v10_history import normalize_bars

    fetched: Dict[str, int] = {}
    for ticker in missing:
        try:
            bars = normalize_bars(fetcher(ticker, start, end))
            bars = completed_sessions_only(bars)
            if not bars:
                logger.warning("[V10History] %s returned no bars", ticker)
                fetched[ticker] = 0
                continue
            fetched[ticker] = _upsert(ticker, bars)
        except Exception as exc:
            logger.warning("[V10History] %s backfill failed: %s", ticker, exc)
            fetched[ticker] = -1

    return {
        "attempted": True,
        "missing": missing,
        "fetched": fetched,
        "diagnostics": history_diagnostics(),
    }


_REFRESH_LOCK = threading.Lock()
_REFRESH_THREAD: Optional[threading.Thread] = None
_REFRESH_STOP = threading.Event()
_REFRESH_STARTED_LOCK = threading.Lock()
# ``None`` means "never attempted".  Using 0.0 as the sentinel collides with
# a real ``time.monotonic()`` value on a freshly booted host: for the first
# ten minutes of uptime the cooldown check would suppress the very first
# stale-history refresh even though no request had been made.
_LAST_REFRESH_ATTEMPT: Optional[float] = None
_LAST_REFRESH_RESULT: Optional[Dict[str, Any]] = None
REFRESH_COOLDOWN_SECONDS = 600.0


def refresh_v10_history_if_stale(
    *,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
    cooldown_seconds: float = REFRESH_COOLDOWN_SECONDS,
) -> Dict[str, Any]:
    """Fetch the V10 basket only when the previous session is missing.

    A successful no-op is cheap (four aggregate queries).  Attempts are
    cooldown-limited so a network outage cannot turn every RapidFire cycle
    into another Yahoo request.
    """

    global _LAST_REFRESH_ATTEMPT, _LAST_REFRESH_RESULT
    diag = history_diagnostics()
    if not history_is_stale(diag):
        return {
            "attempted": False,
            "missing": [],
            "reason": "up_to_date",
            "diagnostics": diag,
        }

    now = time.monotonic()
    with _REFRESH_LOCK:
        if (
            _LAST_REFRESH_ATTEMPT is not None
            and now - _LAST_REFRESH_ATTEMPT < cooldown_seconds
        ):
            return {
                "attempted": False,
                "missing": [],
                "reason": "cooldown",
                "diagnostics": diag,
            }
        _LAST_REFRESH_ATTEMPT = now
        try:
            # Bound the re-fetch to the sessions the strategy can read.  The
            # old default start of 2010 re-downloaded ~15 years whenever a
            # single readiness check failed.
            refresh_start = expected_decision_session() - timedelta(
                days=REFRESH_LOOKBACK_DAYS
            )
            result = ensure_v10_history(fetcher=fetcher, start=refresh_start)
        except Exception as exc:  # network/parse failure must not kill a cycle
            logger.warning("[V10History] refresh failed: %s", exc)
            result = {
                "attempted": True,
                "missing": [],
                "error": str(exc),
                "diagnostics": diag,
            }
        _LAST_REFRESH_RESULT = result
        return result


def start_v10_history_refresh_thread(interval_seconds: float = 900.0) -> threading.Thread:
    """Background worker that keeps the V10 basket current each session."""

    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            return _REFRESH_THREAD
        _REFRESH_STOP.clear()

        def _worker():
            # One attempt immediately at boot, then once per interval.  The
            # call is a no-op when the previous session is already stored.
            while not _REFRESH_STOP.is_set():
                try:
                    refresh_v10_history_if_stale()
                except Exception as exc:
                    logger.debug("[V10History] background refresh note: %s", exc)
                if _REFRESH_STOP.wait(max(60.0, float(interval_seconds))):
                    break

        thread = threading.Thread(
            target=_worker, daemon=True, name="V10HistoryRefreshThread"
        )
        thread.start()
        _REFRESH_THREAD = thread
        logger.info("[V10History] Daily refresh worker started.")
        return thread


def stop_v10_history_refresh_thread(timeout: float = 2.0) -> None:
    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        _REFRESH_STOP.set()
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            _REFRESH_THREAD.join(timeout=timeout)
        _REFRESH_THREAD = None


__all__ = [
    "DEFAULT_END",
    "DEFAULT_START",
    "HISTORY_TICKERS",
    "MIN_HISTORY_ROWS",
    "REFRESH_COOLDOWN_SECONDS",
    "completed_sessions_only",
    "ensure_v10_history",
    "history_diagnostics",
    "history_is_stale",
    "stale_tickers",
    "refresh_v10_history_if_stale",
    "start_v10_history_refresh_thread",
    "stop_v10_history_refresh_thread",
]
