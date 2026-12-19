"""Tiny, import-safe counters for broker settlement failures.

Kept separate from the autotrader so the health probe can read the state
without importing the whole execution stack.  Only process-local counts are
exposed; the raw error text stays in the log.

The count is mirrored to a sidecar file so the web worker's ``/healthz`` sees
failures recorded by the autotrader daemon (#320).
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

from trading.services import process_counters

COUNTER_NAME = "trade_sync_failures"

_lock = threading.Lock()
_consecutive_failures = 0
_last_error: Optional[str] = None


def record_failure(error: object) -> None:
    global _consecutive_failures, _last_error
    with _lock:
        _consecutive_failures += 1
        _last_error = str(error)[:500]
        process_counters.set_counter(COUNTER_NAME, _consecutive_failures)


def record_success() -> None:
    global _consecutive_failures, _last_error
    with _lock:
        _consecutive_failures = 0
        _last_error = None
        process_counters.set_counter(COUNTER_NAME, 0)


def get_trade_sync_status() -> Dict[str, object]:
    with _lock:
        local = _consecutive_failures
    failures = process_counters.get_counter(COUNTER_NAME, local)
    return {
        "consecutive_failures": failures,
        "healthy": failures == 0,
    }


def reset_trade_sync_status() -> None:
    record_success()
