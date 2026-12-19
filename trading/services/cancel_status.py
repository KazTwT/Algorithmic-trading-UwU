"""Tiny, import-safe counters for unconfirmed broker order cancellations.

When a broker refuses (or fails to answer) a cancellation, the order may still
be working at the broker while the local book believes it is gone.  That is a
live-order hazard, so the failure is counted and surfaced by the health probe.
Only process-local counts are exposed; the raw broker text stays in the audit
log and the logger.

The count is mirrored to a sidecar file so the web worker's ``/healthz`` sees
cancellations recorded by the autotrader daemon (#320).
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

from trading.services import process_counters

COUNTER_NAME = "cancel_unconfirmed"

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
        process_counters.set_counter(COUNTER_NAME, _consecutive_unconfirmed)


def record_confirmed() -> None:
    global _consecutive_unconfirmed, _last_broker_order_id
    with _lock:
        _consecutive_unconfirmed = 0
        _last_broker_order_id = None
        process_counters.set_counter(COUNTER_NAME, 0)


def get_cancel_status() -> Dict[str, object]:
    with _lock:
        local = _consecutive_unconfirmed
    unconfirmed = process_counters.get_counter(COUNTER_NAME, local)
    return {
        "consecutive_unconfirmed": unconfirmed,
        "healthy": unconfirmed == 0,
    }


def reset_cancel_status() -> None:
    record_confirmed()
