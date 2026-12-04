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
from trading.services.overnight_policy import (
    OVERNIGHT_ERA_START,
    rth_close_problem,
)
from trading.services.process_lock import InterProcessLock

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
# A repair that only lacks recent sessions starts a few calendar days before
# the first missing day.  The buffer absorbs weekends/holidays and any bar the
# provider dates one session off, without re-downloading ten months of history.
REFRESH_TAIL_BUFFER_DAYS = 5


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


def history_is_stale(
    diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    expected: Optional[date] = None,
) -> bool:
    """True when any V10 fund lacks a session the indicators can read."""

    diag = diagnostics or history_diagnostics()
    expected_day = expected or expected_decision_session()
    expected_iso = expected_day.isoformat()
    for ticker in HISTORY_TICKERS:
        row = diag.get(ticker) or {}
        last = row.get("last")
        if (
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
        ):
            return True
    return False


def history_diagnostics(
    tickers: Iterable[str] = HISTORY_TICKERS,
    expected: Optional[date] = None,
) -> Dict[str, Dict[str, Any]]:
    diagnostics: Dict[str, Dict[str, Any]] = {}
    expected = expected or expected_decision_session()
    window_start = expected - timedelta(days=DIAGNOSTIC_LOOKBACK_DAYS)
    for ticker in tickers:
        qs = PriceData.objects.filter(stock__ticker=ticker)
        agg = qs.aggregate(rows=Count("id"), first=Min("date"), last=Max("date"))
        rows_count = int(agg["rows"] or 0)
        # A gap anywhere inside the stored indicator range is fatal to SMA200 /
        # vol20.  Check every session in [max(window_start, first_row), expected]
        # so a gap in the SMA200 tail (not just the last 60 sessions) is caught.
        range_start = window_start
        first_seen = agg["first"]
        if first_seen and first_seen > range_start:
            range_start = first_seen
        required_sessions = _required_sessions(range_start, expected)
        required_set = set(required_sessions)
        # Only actual NYSE sessions can affect the ladder.  A weekend/holiday
        # row is dropped by ``load_bars`` and ``rth_close_problem`` rejects it
        # outright, so it must never make readiness (or its repair) fail.
        present: set[date] = set()
        missing_adjusted = 0
        invalid_close = 0
        unverified_recent = 0
        for day, kind, minute, adjusted, close_value in qs.filter(
            date__in=required_set
        ).values_list(
            "date", "session_kind", "close_minute_et", "adjusted_close", "close"
        ):
            present.add(day)
            # A NULL or non-positive adjusted close is unusable: ``load_bars``
            # drops the row, which shifts the SMA200/vol20 window while the
            # date/row counts still look complete.  Both cases must force a
            # re-fetch, exactly like a raw-only row.
            if adjusted is None or adjusted <= 0:
                missing_adjusted += 1
            # A stored close of zero (or negative) is the real bad row: the V10
            # ladder would read it as a valid session close.  Re-fetch it.
            if close_value is None or close_value <= 0:
                invalid_close += 1
            # Use the exact same predicate as ``V10Engine.load_bars``/``plan``.
            # A raw ``session_kind='rth'`` row with an off-session close minute
            # was previously counted as verified here while the engine refused
            # it, so the plan deadlocked and the auto-repair never ran.
            if rth_close_problem(day, kind, minute):
                unverified_recent += 1
        missing_sessions = sum(
            1 for day in required_sessions if day not in present
        )
        earliest_missing_session = next(
            (day for day in required_sessions if day not in present), None
        )
        # The newest actual session, not MAX(date): a weekend/holiday row must
        # not make a missing-session tail look like a mid-window gap.
        last_session = max(present) if present else None
        # Rows on/after the 23/5 launch that cannot prove an RTH close.  They
        # are deliberately not auto-refetched: a legacy daily feed cannot
        # manufacture the missing provenance, so the engine must fail closed
        # until a session-aware feed supplies it.
        unverified_close = sum(
            1
            for day, kind, minute in qs.filter(
                date__gte=OVERNIGHT_ERA_START, date__lte=expected
            ).values_list("date", "session_kind", "close_minute_et")
            if rth_close_problem(day, kind, minute)
        )
        expected_row = qs.filter(date=expected).values_list(
            "session_kind", "close_minute_et"
        ).first()
        diagnostics[ticker] = {
            "rows": rows_count,
            "first": agg["first"].isoformat() if agg["first"] else None,
            "last": agg["last"].isoformat() if agg["last"] else None,
            "expected_present": expected_row is not None,
            "missing_sessions": missing_sessions,
            # Earliest absent session inside the indicator window.  The refresh
            # uses it to fetch only the missing tail instead of re-downloading
            # the full 350-day window for a one-session repair.
            "earliest_missing_session": (
                earliest_missing_session.isoformat()
                if earliest_missing_session is not None
                else None
            ),
            "last_session": (
                last_session.isoformat() if last_session is not None else None
            ),
            "missing_adjusted": missing_adjusted,
            "invalid_close": invalid_close,
            "unverified_close": unverified_close,
            # The subset inside the SMA200/vol20 window: the engine refuses a
            # plan when any of these bars is present but unverified, because
            # dropping it would shift the indicators.
            "unverified_recent": unverified_recent,
            "unverified_expected": (
                expected_row is not None
                and rth_close_problem(expected, *expected_row) is not None
            ),
        }
    return diagnostics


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
        row = diag[ticker]
        ticker_start = start
        earliest = row.get("earliest_missing_session")
        # A missing tail (the common post-holiday/outage case) only needs the
        # sessions after the newest stored bar.  A mid-window gap or a bad
        # (raw-only/invalid/unverified) row can need a wider refetch, so keep
        # the caller's full window in those cases.
        tail_only = (
            int(row.get("rows") or 0) >= min_rows
            and row.get("last_session") is not None
            and earliest is not None
            and str(earliest) > str(row["last_session"])
            and int(row.get("missing_adjusted") or 0) == 0
            and int(row.get("invalid_close") or 0) == 0
            and int(row.get("unverified_recent") or 0) == 0
        )
        if tail_only:
            tail_start = date.fromisoformat(earliest) - timedelta(
                days=REFRESH_TAIL_BUFFER_DAYS
            )
            ticker_start = max(start, tail_start)
        try:
            bars = normalize_bars(fetcher(ticker, ticker_start, end))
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
# The in-process lock cannot stop the web process and the autotrader daemon
# from fetching the same stale session.  A host-wide file lock makes the
# refresh a single owner operation: the loser skips this cycle instead of
# issuing a duplicate Yahoo request.
REFRESH_LOCK_NAME = "v10-history-refresh"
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
        lock = InterProcessLock(REFRESH_LOCK_NAME)
        if not lock.acquire():
            if not getattr(lock, "unavailable", False):
                # The daemon or another web worker is already fetching this
                # session.  Skipping here means exactly one upstream request.
                return {
                    "attempted": False,
                    "missing": [],
                    "reason": "lock_held",
                    "diagnostics": diag,
                }
            # The lock mechanism itself is broken (e.g. an unwritable temp
            # directory).  A duplicate fetch is harmless; permanently refusing
            # to repair stale history would block every V10.1 cycle, so fall
            # back to the previous single-process behaviour.
            logger.warning(
                "[V10History] refresh lock unavailable (%s); refreshing unlocked",
                getattr(lock, "last_error", None),
            )
        try:
            # A peer may have finished between our stale check and acquiring
            # the OS lock (or while we waited for the in-process lock).  Re-read
            # the diagnostics so a completed refresh is never duplicated.
            diag = history_diagnostics()
            if not history_is_stale(diag):
                return {
                    "attempted": False,
                    "missing": [],
                    "reason": "up_to_date",
                    "diagnostics": diag,
                }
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
        finally:
            lock.release()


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
    "REFRESH_LOCK_NAME",
    "completed_sessions_only",
    "ensure_v10_history",
    "history_diagnostics",
    "history_is_stale",
    "refresh_v10_history_if_stale",
    "start_v10_history_refresh_thread",
    "stop_v10_history_refresh_thread",
]
