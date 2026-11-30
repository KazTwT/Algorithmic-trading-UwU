"""On-demand V10.1 price-history health check and backfill.

The live host reads `trading_pricedata`; a fresh deployment (or a data cache
eviction) can leave that table without QQQ, which makes every V10.1 cycle skip.
This service reports exactly which ticker/date range is missing and can fetch
the four-fund ETF history with the same Yahoo downloader as
``seed_v10_history``.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional

from django.db.models import Count, Max, Min

from trading.models import PriceData, Stock

logger = logging.getLogger(__name__)

HISTORY_TICKERS = ("QQQ", "TQQQ", "QLD", "BIL")
DEFAULT_START = date(2010, 1, 1)
DEFAULT_END = date(2030, 1, 1)
MIN_HISTORY_ROWS = 200


def history_diagnostics(tickers: Iterable[str] = HISTORY_TICKERS) -> Dict[str, Dict[str, Any]]:
    diagnostics: Dict[str, Dict[str, Any]] = {}
    for ticker in tickers:
        qs = PriceData.objects.filter(stock__ticker=ticker)
        agg = qs.aggregate(rows=Count("id"), first=Min("date"), last=Max("date"))
        diagnostics[ticker] = {
            "rows": int(agg["rows"] or 0),
            "first": agg["first"].isoformat() if agg["first"] else None,
            "last": agg["last"].isoformat() if agg["last"] else None,
            "missing_adjusted": qs.filter(adjusted_close__isnull=True).count(),
        }
    return diagnostics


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
        row[0]: row[1]
        for row in PriceData.objects.filter(stock=stock).values_list("date", "id")
    }
    to_create = []
    to_update = []
    for day, open_, high, low, close, volume, adjusted in bars:
        values = dict(
            open_price=_quantize(open_),
            high=_quantize(high),
            low=_quantize(low),
            close=_quantize(close),
            volume=int(volume),
            adjusted_close=_quantize(adjusted),
        )
        if day in existing:
            to_update.append(PriceData(id=existing[day], stock=stock, date=day, **values))
        else:
            to_create.append(PriceData(stock=stock, date=day, **values))
    if to_create:
        PriceData.objects.bulk_create(to_create, batch_size=500)
    if to_update:
        PriceData.objects.bulk_update(
            to_update,
            ["open_price", "high", "low", "close", "volume", "adjusted_close"],
            batch_size=500,
        )
    return len(to_create)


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

    end = end or date.today()
    diag = history_diagnostics()
    stale_cutoff = end - timedelta(days=7)
    missing = []
    for ticker in HISTORY_TICKERS:
        row = diag[ticker]
        last = date.fromisoformat(row["last"]) if row["last"] else None
        if (
            row["rows"] < min_rows
            or last is None
            or last < stale_cutoff
            # A row without an adjusted close is raw-only.  The V10 feed would
            # silently treat it as already adjusted, so a split in the series
            # would look like a real crash. It is incomplete history and must
            # be re-fetched, not accepted because the row count is high.
            or row["missing_adjusted"] > 0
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


__all__ = [
    "DEFAULT_END",
    "DEFAULT_START",
    "HISTORY_TICKERS",
    "MIN_HISTORY_ROWS",
    "ensure_v10_history",
    "history_diagnostics",
]
