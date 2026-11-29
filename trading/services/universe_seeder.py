"""Seed and hydrate the tradable universe.

A fresh deployment starts with only the handful of stocks that were manually
created. The strategy can only trade what exists in the ``Stock`` table, so the bundled
S&P 500 list is materialised at boot and missing daily history is filled in by
a low-priority background thread.
"""

import logging
import threading
import time
from typing import Optional

from django.conf import settings
from django.db.models import Count

from trading.models import Stock
from trading.services.sp500_constituents import SP500_CONSTITUENTS

logger = logging.getLogger(__name__)

_HYDRATION_THREAD: Optional[threading.Thread] = None
_HYDRATION_STOP = threading.Event()
_HYDRATION_LOCK = threading.Lock()

# The regime engine needs 200+ bars; a stock with fewer than this many bars is
# not a usable rotation candidate yet.
MIN_USABLE_BARS = 60


def ensure_universe_seeded() -> int:
    """Create any missing S&P 500 ``Stock`` rows. Returns the number created."""
    existing = set(Stock.objects.values_list("ticker", flat=True))
    missing = []
    for ticker, details in SP500_CONSTITUENTS.items():
        if ticker in existing:
            continue
        missing.append(
            Stock(
                ticker=ticker,
                name=details.get("name", ticker),
                sector=details.get("sector", ""),
                is_active=True,
            )
        )

    if missing:
        Stock.objects.bulk_create(missing, ignore_conflicts=True, batch_size=200)
        logger.info(f"[Universe] Seeded {len(missing)} missing S&P 500 stocks.")
    return len(missing)


def stocks_missing_history(limit: int = 25):
    """Active stocks that do not yet have enough daily bars for rotation."""
    return list(
        Stock.objects.filter(is_active=True)
        .annotate(bar_count=Count("price_data"))
        .filter(bar_count__lt=MIN_USABLE_BARS)
        .order_by("ticker")[:limit]
    )


def hydrate_missing_price_history(batch_size: int = 25, sleep_seconds: float = 0.25) -> int:
    """Backfill one batch of stocks that lack usable history. Returns stocks hydrated."""
    from trading.services.momentum_calculator import MomentumCalculator

    missing = stocks_missing_history(limit=batch_size)
    if not missing:
        return 0

    calculator = MomentumCalculator()
    hydrated = 0
    for stock in missing:
        if _HYDRATION_STOP.is_set():
            break
        try:
            records = calculator.backfill_price_data(stock, days_back=420)
            if records:
                hydrated += 1
        except Exception as exc:
            logger.warning(f"[Universe] History hydration failed for {stock.ticker}: {exc}")
        if sleep_seconds:
            time.sleep(sleep_seconds)
    if hydrated:
        logger.info(f"[Universe] Hydrated daily history for {hydrated} stocks.")
    return hydrated


def start_universe_hydration_thread(batch_size: int = 25, sleep_seconds: float = 0.25):
    """Start one background thread that fills missing history, then exits."""
    global _HYDRATION_THREAD

    if getattr(settings, "TESTING", False):
        return None

    with _HYDRATION_LOCK:
        if _HYDRATION_THREAD is not None and _HYDRATION_THREAD.is_alive():
            return _HYDRATION_THREAD

        _HYDRATION_STOP.clear()

        def _worker():
            try:
                while not _HYDRATION_STOP.is_set():
                    hydrated = hydrate_missing_price_history(
                        batch_size=batch_size, sleep_seconds=sleep_seconds
                    )
                    if hydrated == 0:
                        logger.info("[Universe] All active stocks have usable history.")
                        break
            except Exception as exc:
                logger.warning(f"[Universe] Hydration worker stopped: {exc}")

        thread = threading.Thread(target=_worker, daemon=True, name="UniverseHydrationThread")
        thread.start()
        _HYDRATION_THREAD = thread
        logger.info("[Universe] Background history hydration started.")
        return thread


def stop_universe_hydration(timeout: float = 2.0):
    """Signal and join the hydration thread (used on clean shutdown)."""
    global _HYDRATION_THREAD
    with _HYDRATION_LOCK:
        _HYDRATION_STOP.set()
        if _HYDRATION_THREAD is not None and _HYDRATION_THREAD.is_alive():
            _HYDRATION_THREAD.join(timeout=timeout)
        _HYDRATION_THREAD = None
