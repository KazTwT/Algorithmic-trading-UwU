"""Tiny, import-safe counters for unconfirmed broker order cancellations.

When a broker refuses (or fails to answer) a cancellation, the order may still
be working at the broker while the local book believes it is gone.  That is a
live-order hazard, so the failure is counted and surfaced by the health probe.
Only process-local counts are exposed; the raw broker text stays in the audit
log and the logger.
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

_lock = threading.Lock()
_consecutive_unconfirmed = 0
_last_broker_order_id: Optional[str] = None


def record_unconfirmed(broker_order_id: Optional[str] = None) -> None:
    global _consecutive_unconfirmed, _last_broker_order_id
    with _lock:
        _consecutive_unconfirmed += 1
        _last_broker_order_id = (
            str(broker_order_id) if broker_order_id else None
        )


def record_confirmed() -> None:
    global _consecutive_unconfirmed, _last_broker_order_id
    with _lock:
        _consecutive_unconfirmed = 0
        _last_broker_order_id = None


def get_cancel_status() -> Dict[str, object]:
    with _lock:
        return {
            "consecutive_unconfirmed": _consecutive_unconfirmed,
            "healthy": _consecutive_unconfirmed == 0,
        }


def reset_cancel_status() -> None:
    record_confirmed()
