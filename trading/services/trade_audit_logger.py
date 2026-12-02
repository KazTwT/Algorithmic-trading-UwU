"""
Zero-dependency, crash-resilient append-only JSONL trade audit logger.
Guarantees persistent logging of every trade execution to local disk
even in the event of database lock contention or sudden process crash.
"""

import os
import json
import glob
import logging
import re
import threading
from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional, Any, Union
from django.conf import settings
from django.utils import timezone

from trading.services.redaction import redact_secrets_in_obj

logger = logging.getLogger(__name__)

_file_lock = threading.Lock()

# The legacy flat JSONL is a duplicate of the hash-chained trail, but it is
# still written and read by operators/tools.  Keep it bounded like the primary
# audit log instead of letting it grow forever.
MAX_LOG_BYTES = 50 * 1024 * 1024
MAX_ARCHIVES = 5


def _maybe_rotate_legacy_log(file_path: str) -> None:
    """Rotate the flat JSONL when it exceeds the size cap (called under lock)."""

    try:
        if (
            not os.path.exists(file_path)
            or os.path.getsize(file_path) < MAX_LOG_BYTES
        ):
            return
        base, ext = os.path.splitext(file_path)
        stamp = timezone.now().strftime("%Y%m%d%H%M%S%f")
        # Windows clock resolution can repeat a microsecond under a fast loop;
        # os.replace() onto an existing archive would silently destroy it.  Add
        # a zero-padded counter (same scheme as the hash-chained audit log) so
        # repeated timestamps stay unique and sort chronologically.
        # Do not reuse a pruned counter: retention removes the oldest names, so
        # restarting at 0 would make the newest archive sort before a surviving
        # older one.
        next_counter = 0
        counter_re = re.compile(
            rf"^{re.escape(os.path.basename(base))}\.{re.escape(stamp)}"
            rf"-(\d{{4}}){re.escape(ext)}$"
        )
        for existing in glob.glob(f"{base}.{stamp}-*{ext}"):
            match = counter_re.match(os.path.basename(existing))
            if match:
                next_counter = max(next_counter, int(match.group(1)) + 1)
        archive = None
        for counter in range(next_counter, 10000):
            candidate = f"{base}.{stamp}-{counter:04d}{ext}"
            if not os.path.exists(candidate):
                archive = candidate
                break
        if archive is None:
            logger.error(
                "[TradeAuditLogger] Rotation skipped: too many archives share "
                "the timestamp %s.",
                stamp,
            )
            return
        os.replace(file_path, archive)

        pattern = os.path.join(
            os.path.dirname(file_path) or ".",
            f"{os.path.basename(base)}.*{ext}",
        )
        archives = sorted(glob.glob(pattern))
        keep = max(1, int(MAX_ARCHIVES))
        for old in archives[:-keep]:
            try:
                os.remove(old)
            except OSError as exc:
                logger.warning(
                    "[TradeAuditLogger] Could not prune archive %s: %s", old, exc
                )
    except OSError as exc:
        logger.warning("[TradeAuditLogger] Log rotation failed: %s", exc)


def get_default_audit_log_path() -> str:
    """Returns the canonical path to the append-only trade audit log file."""
    data_dir = getattr(settings, "DATA_DIR", None)
    if not data_dir:
        base_dir = getattr(settings, "BASE_DIR", os.getcwd())
        data_dir = os.path.join(base_dir, "data")
    os.makedirs(str(data_dir), exist_ok=True)
    return os.path.join(str(data_dir), "audit_trades.jsonl")


def _sanitize_for_json(obj: Any) -> Any:
    obj = redact_secrets_in_obj(obj)
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime,)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(v) for v in obj]
    return obj


def append_trade_audit_log(
    trade_id: int,
    ticker: str,
    action: str,
    quantity: Union[int, Decimal, float],
    fill_price: Union[Decimal, float],
    order_type: str = "MARKET",
    broker_order_id: Optional[str] = None,
    timestamp: Optional[datetime] = None,
    status: str = "FILLED",
    portfolio_id: Optional[int] = None,
    raw_payload: Optional[Dict[str, Any]] = None,
    audit_file_path: Optional[str] = None,
) -> bool:
    """
    Appends an immutable audit record to the JSONL log file with atomic file-flushing.
    Returns True if written successfully, False otherwise.
    """
    file_path = audit_file_path or get_default_audit_log_path()
    ts = timestamp or timezone.now()

    record = {
        "trade_id": trade_id,
        "ticker": str(ticker).upper().strip(),
        "action": str(action).upper().strip(),
        "quantity": float(quantity),
        "fill_price": round(float(fill_price), 4),
        "order_type": str(order_type).upper().strip(),
        "status": str(status).upper().strip(),
        "broker_order_id": str(broker_order_id) if broker_order_id else None,
        "portfolio_id": portfolio_id,
        "timestamp": ts.isoformat(),
        "raw_payload": _sanitize_for_json(raw_payload) if raw_payload else None,
    }

    line = json.dumps(record, sort_keys=True) + "\n"

    try:
        with _file_lock:
            parent_dir = os.path.dirname(file_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            _maybe_rotate_legacy_log(file_path)
            with open(file_path, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        return True
    except Exception as e:
        logger.error(f"[TradeAuditLogger] Failed to write trade audit log: {e}")
        return False


def read_trade_audit_logs(
    audit_file_path: Optional[str] = None,
    ticker: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Reads trade audit records from disk with optional filtering.
    """
    file_path = audit_file_path or get_default_audit_log_path()
    if not os.path.exists(file_path):
        return []

    records = []
    with _file_lock:
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    if ticker and entry.get("ticker") != ticker.upper().strip():
                        continue
                    records.append(entry)
                except Exception as parse_err:
                    logger.warning(f"[TradeAuditLogger] Corrupt line skipped: {parse_err}")

    if limit and limit > 0:
        return records[-limit:]
    return records


def verify_audit_log_integrity(audit_file_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Verifies that the audit log file is readable and parses all JSONL entries.
    """
    file_path = audit_file_path or get_default_audit_log_path()
    if not os.path.exists(file_path):
        return {"exists": False, "valid_count": 0, "corrupt_count": 0, "file_path": file_path}

    valid_count = 0
    corrupt_count = 0
    with _file_lock:
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    json.loads(line)
                    valid_count += 1
                except Exception:
                    corrupt_count += 1

    return {
        "exists": True,
        "valid_count": valid_count,
        "corrupt_count": corrupt_count,
        "file_path": file_path,
        "is_intact": corrupt_count == 0,
    }
