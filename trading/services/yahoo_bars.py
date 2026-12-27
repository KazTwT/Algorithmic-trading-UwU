"""Yahoo Finance daily-bar downloader shared by the V8 panel refresh.

``fetch`` returns raw OHLC plus the adjusted close and the bar's session
provenance.  The V8 panel refresh (``trading.services.v8_panel``) rescales the
raw fields onto the stored adjusted scale; the legacy ETF history seeder used
the same downloader before it was retired with V10.1.

Provider redundancy (E10): a throttled or failing Yahoo edge is retried with
backoff (honouring ``Retry-After``, capped), then the other Yahoo edge is
tried, and only when both are exhausted does the configured Polygon/Massive
key serve the bars.  A ticker that no provider can serve raises, so the panel
refresh reports it as failed instead of silently writing nothing.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone as dt_timezone
from typing import Callable, List, Optional, Sequence

from trading.models import PriceData
from trading.services.market_calendar import (
    get_market_close_minute,
    is_market_holiday,
    to_eastern_time,
)

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

#: Yahoo's two chart edges answer the same API.  A throttled or failing edge
#: is retried on the other one before the ticker is reported as failed.
HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
#: Attempts per host.  A 429 or 5xx is transient; a 404 is not retried.
RETRY_ATTEMPTS = 3
#: Backoff between attempts (seconds); the last value repeats.
RETRY_BACKOFF_SECONDS = (0.5, 1.5)
#: A ``Retry-After`` header is honoured but capped so one hostile value cannot
#: stall a 600-ticker refresh for hours.
RETRY_AFTER_CAP_SECONDS = 10.0


def epoch(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=dt_timezone.utc).timestamp())


def _retryable(exc: BaseException) -> bool:
    """True when retrying the same request could plausibly succeed."""

    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or 500 <= int(exc.code) < 600
    if isinstance(exc, urllib.error.URLError):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, json.JSONDecodeError, OSError))


def _retry_after(exc: BaseException) -> Optional[float]:
    """The server's ``Retry-After`` delay in seconds, capped, or ``None``."""

    headers = getattr(exc, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(delay, RETRY_AFTER_CAP_SECONDS))


def _get_json(
    url: str,
    *,
    opener: Callable = urllib.request.urlopen,
    sleep: Callable = time.sleep,
    attempts: int = RETRY_ATTEMPTS,
    backoff: Sequence[float] = RETRY_BACKOFF_SECONDS,
):
    """GET ``url`` and decode JSON, retrying transient failures with backoff."""

    attempts = max(1, int(attempts))
    last: Optional[BaseException] = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with opener(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - classified below
            last = exc
            if not _retryable(exc) or attempt >= attempts - 1:
                raise
            delay = _retry_after(exc)
            if delay is None:
                delay = backoff[min(attempt, len(backoff) - 1)]
            logger.warning(
                "[YahooBars] attempt %s/%s failed (%s); retrying in %.1fs",
                attempt + 1,
                attempts,
                exc,
                delay,
            )
            sleep(delay)
    raise last if last is not None else RuntimeError("no attempt was made")


def _chart_url(host: str, ticker: str, start: date, end: date) -> str:
    # Yahoo treats ``period2`` as an exclusive boundary and stamps daily bars
    # at 09:30 ET.  Asking for midnight UTC of ``end`` therefore drops the
    # ``end`` session itself, so the auto-repair could never fetch today's
    # completed close.  Request the next UTC midnight so ``end`` is inclusive.
    period2 = epoch(end + timedelta(days=1))
    return (
        f"https://{host}/v8/finance/chart/{ticker}"
        f"?period1={epoch(start)}&period2={period2}&interval=1d&events=div%2Csplit"
    )


def _parse_payload(payload) -> List[tuple]:
    """Turn a Yahoo chart payload into bar tuples (raises on a chart error)."""

    chart = payload.get("chart") or {}
    error = chart.get("error")
    if error:
        raise ValueError(
            "yahoo chart error: "
            + str(error.get("description") or error.get("code") or error)
        )
    result = chart["result"][0]
    stamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    adjusted = (result.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose") or []

    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    bars = []
    for i, stamp in enumerate(stamps):
        if i >= len(closes) or closes[i] is None:
            continue
        close = float(closes[i])
        if close <= 0:
            continue
        open_ = opens[i] if i < len(opens) and opens[i] is not None else close
        high = highs[i] if i < len(highs) and highs[i] is not None else max(open_, close)
        low = lows[i] if i < len(lows) and lows[i] is not None else min(open_, close)
        volume = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
        # Never substitute the raw close: a NULL adjusted close is what the
        # panel refresh uses to force a re-fetch.
        adj = (
            adjusted[i]
            if i < len(adjusted) and adjusted[i] is not None
            else None
        )
        day, session_kind, close_minute = yahoo_bar_provenance(stamp)
        bars.append(
            (
                day,
                open_,
                high,
                low,
                close,
                int(volume),
                float(adj) if adj is not None else None,
                session_kind,
                close_minute,
            )
        )
    return bars


def _massive_fallback(ticker: str, start: date, end: date) -> List[tuple]:
    """Polygon/Massive daily aggregates as the second provider.

    Only reached when both Yahoo edges are exhausted and ``MASSIVE_API_KEY`` is
    configured.  Polygon's daily aggregate is the official session bar, so it
    is stored as RTH with the calendar's close minute; a weekend or holiday
    stamp is dropped rather than guessed.
    """

    from trading.services.massive_client import MassiveAPIClient

    client = MassiveAPIClient()
    if client.client is None:
        raise RuntimeError("MASSIVE_API_KEY is not configured")
    client._rate_limit()
    bars: List[tuple] = []
    for agg in client.client.list_aggs(
        ticker,
        1,
        "day",
        start.isoformat(),
        end.isoformat(),
        adjusted=True,
        limit=50000,
    ):
        day = datetime.fromtimestamp(
            agg.timestamp / 1000, tz=dt_timezone.utc
        ).date()
        close = float(agg.close)
        if close <= 0 or day.weekday() >= 5 or is_market_holiday(day):
            continue
        bars.append(
            (
                day,
                float(agg.open),
                float(agg.high),
                float(agg.low),
                close,
                int(agg.volume or 0),
                close,
                PriceData.SESSION_RTH,
                get_market_close_minute(day),
            )
        )
    return bars


def fetch(
    ticker,
    start,
    end,
    *,
    opener: Callable = urllib.request.urlopen,
    sleep: Callable = time.sleep,
    hosts: Sequence[str] = HOSTS,
    fallback: Optional[Callable[[str, date, date], List[tuple]]] = None,
):
    """Daily bars for ``ticker`` from Yahoo, with retry and a second provider.

    Each Yahoo edge is retried with backoff; when every edge fails the
    ``fallback`` provider (Polygon/Massive by default) is asked.  Raises when
    no provider can serve the ticker so the caller records it as failed.
    """

    if isinstance(end, datetime):
        end = end.date()
    if isinstance(start, datetime):
        start = start.date()

    errors: List[str] = []
    for host in hosts:
        url = _chart_url(host, ticker, start, end)
        try:
            payload = _get_json(url, opener=opener, sleep=sleep)
            return _parse_payload(payload)
        except Exception as exc:  # noqa: BLE001 - try the next edge/provider
            errors.append(f"{host}: {exc}")
            logger.warning("[YahooBars] %s failed on %s: %s", ticker, host, exc)

    provider = fallback if fallback is not None else _massive_fallback
    try:
        bars = provider(ticker, start, end)
    except Exception as exc:  # noqa: BLE001 - reported to the caller
        errors.append(f"fallback: {exc}")
        raise RuntimeError(
            f"no provider returned bars for {ticker}: " + "; ".join(errors)
        ) from exc
    logger.warning(
        "[YahooBars] %s served by the fallback provider after Yahoo failed (%s)",
        ticker,
        "; ".join(errors),
    )
    return bars


def yahoo_bar_provenance(stamp) -> tuple:
    """Classify a Yahoo daily bar from its timestamp.

    Yahoo timestamps a US daily bar at the *start* of its aggregation window.
    A 09:30 ET stamp therefore proves the window is the regular session, which
    ends at the official 16:00 (or 13:00 early) close.  Any other stamp -- an
    overnight or 24-hour aggregate, or an unexpected vendor change -- is stored
    as unknown and the engine refuses it rather than guessing.
    """

    et = to_eastern_time(datetime.fromtimestamp(stamp, tz=dt_timezone.utc))
    day = et.date()
    minute = et.hour * 60 + et.minute
    if day.weekday() < 5 and not is_market_holiday(day) and minute == 9 * 60 + 30:
        return day, PriceData.SESSION_RTH, get_market_close_minute(day)
    return day, PriceData.SESSION_UNKNOWN, None


def normalize_bars(bars):
    """Collapse repeated session dates and return them in ascending order.

    Providers occasionally repeat a timestamp (a corrected bar, a DST-stamped
    duplicate, a paging overlap).  A repeated date would hit the
    ``(stock, date)`` unique constraint and abort the whole batch, so the last
    copy of a session wins and the list is de-duplicated before the upsert.
    """

    by_day = {}
    for bar in bars:
        by_day[bar[0]] = bar
    return [by_day[day] for day in sorted(by_day)]


__all__ = [
    "HOSTS",
    "RETRY_ATTEMPTS",
    "RETRY_BACKOFF_SECONDS",
    "RETRY_AFTER_CAP_SECONDS",
    "epoch",
    "fetch",
    "normalize_bars",
    "yahoo_bar_provenance",
]
