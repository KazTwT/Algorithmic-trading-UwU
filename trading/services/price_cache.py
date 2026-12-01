"""Shared cache keys for the latest-close resolver.

``PriceData`` is written from several paths (legacy refresh, momentum backfill,
V10 history upsert, management commands).  Every one of them must invalidate the
resolver entry for the affected stock, otherwise the dashboard can show the
previous session's close for up to the cache TTL after new bars arrive.
"""

from __future__ import annotations

from typing import Iterable, Optional

from django.core.cache import cache

LATEST_CLOSE_CACHE_PREFIX = "stock_latest_close_"


def latest_close_cache_key(stock_id: object) -> str:
    return f"{LATEST_CLOSE_CACHE_PREFIX}{stock_id}"


def invalidate_latest_close_cache(
    *,
    stock_ids: Optional[Iterable[object]] = None,
    tickers: Optional[Iterable[str]] = None,
) -> None:
    ids = {
        int(stock_id)
        for stock_id in (stock_ids or ())
        if stock_id is not None
    }
    if tickers:
        from trading.models import Stock

        cleaned = [str(ticker).upper().strip() for ticker in tickers if ticker]
        if cleaned:
            ids.update(
                Stock.objects.filter(ticker__in=cleaned).values_list("id", flat=True)
            )
    if ids:
        cache.delete_many([latest_close_cache_key(stock_id) for stock_id in ids])
