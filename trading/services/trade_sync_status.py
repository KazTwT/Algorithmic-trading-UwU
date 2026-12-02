"""Tiny, import-safe counters for broker settlement failures.

Kept separate from the autotrader so the health probe can read the state
without importing the whole execution stack.  Only process-local counts are
exposed; the raw error text stays in the log.
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

from trading.services.redaction import redact_secrets

_lock = threading.Lock()
_consecutive_failures = 0
_last_error: Optional[str] = None


def record_failure(error: object) -> None:
    global _consecutive_failures, _last_error
    with _lock:
        _consecutive_failures += 1
        _last_error = str(redact_secrets(str(error)))[:500]


def record_success() -> None:
    global _consecutive_failures, _last_error
    with _lock:
        _consecutive_failures = 0
        _last_error = None


def get_trade_sync_status() -> Dict[str, object]:
    with _lock:
        return {
            "consecutive_failures": _consecutive_failures,
            "healthy": _consecutive_failures == 0,
        }


def reset_trade_sync_status() -> None:
    record_success()
