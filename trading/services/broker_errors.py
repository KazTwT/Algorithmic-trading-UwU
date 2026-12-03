"""Broker transport errors that callers must treat as a failed sync.

A status lookup that cannot reach the broker is *not* the same as a lookup that
succeeded and found no change.  Adapters raise this error for the former so the
autotrader can record a settlement failure instead of clearing the health
counter (see issue #290).
"""

from __future__ import annotations


class BrokerOrderStatusError(RuntimeError):
    """Raised when a broker order-status lookup could not be completed."""
