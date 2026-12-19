"""
Zero-Dependency, Crash-Resilient Append-Only JSONL Audit Logger for Trade Execution.

Provides:
1. Append-only, fsynced JSONL audit logging for every trade lifecycle event.
2. Cryptographic SHA-256 hash chaining to ensure tamper evidence and verifiable audit trail.
3. Multi-process safe file appending with kernel-level O_APPEND and cross-platform locking.
4. Automatic Django ORM signal hooks on Trade and TradeFill lifecycle events.
5. Verification and Ledger Replay utilities for crash recovery and state consistency checks.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
import uuid
import hashlib
from copy import copy
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from trading.services import process_counters
from trading.services.redaction import redact_secrets, redact_secrets_in_obj

logger = logging.getLogger(__name__)

AUDIT_LOCK_COUNTER = "audit_lock_degraded"

# Default audit log paths
DEFAULT_LOG_DIR = Path(getattr(settings, "AUDIT_LOG_DIR", Path(settings.BASE_DIR) / "logs"))
DEFAULT_AUDIT_FILE = Path(getattr(settings, "TRADE_AUDIT_LOG_FILE", DEFAULT_LOG_DIR / "trade_execution_audit.jsonl"))

GENESIS_HASH = "0" * 64


class AuditTrailCorruptError(RuntimeError):
    """The audit tail is unreadable and cannot be quarantined.

    Appending after a failed repair would re-root the hash chain at seq=1, so
    the logger refuses to write and lets the caller surface the incident.
    """


def _to_json_serializable(val: Any) -> Any:
    """Recursively converts objects to JSON-serializable types."""
    if isinstance(val, (datetime,)):
        return val.isoformat()
    if isinstance(val, (Decimal,)):
        return str(val)
    if isinstance(val, (Path,)):
        return str(val)
    if isinstance(val, dict):
        return {str(k): _to_json_serializable(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_to_json_serializable(v) for v in val]
    return val


def compute_record_hash(record_dict: Dict[str, Any], prev_hash: str) -> str:
    """
    Computes a canonical deterministic SHA-256 hash of a log record linked to prev_hash.
    Record dict must not contain 'hash' key during hashing.
    """
    clean_dict = {k: v for k, v in record_dict.items() if k != "hash"}
    clean_dict["prev_hash"] = prev_hash
    canonical_str = json.dumps(clean_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()


class FileLock:
    """Cross-platform advisory file lock for multi-process safety."""

    degraded_acquisitions = 0
    _counter_lock = threading.Lock()

    def __init__(self, lock_file_path: Path):
        self.lock_file_path = lock_file_path
        self._fd: Optional[int] = None
        self.degraded = False
        self.attempts = 0

    def _acquire(self) -> None:
        if os.name == "nt":
            import msvcrt
            self._fd = os.open(str(self.lock_file_path), os.O_RDWR | os.O_CREAT | os.O_BINARY)
            msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            self._fd = os.open(str(self.lock_file_path), os.O_RDWR | os.O_CREAT)
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __enter__(self):
        self.lock_file_path.parent.mkdir(parents=True, exist_ok=True)
        # Attempt to acquire lock with retry
        for attempt in range(50):
            self.attempts = attempt + 1
            try:
                self._acquire()
                return self
            except (OSError, IOError, BlockingIOError):
                if self._fd is not None:
                    try:
                        os.close(self._fd)
                    except Exception:
                        pass
                    self._fd = None
                time.sleep(0.01 + (attempt * 0.002))
        # The caller still appends (data loss is worse than a possible hash
        # chain fork), but it must never be a silent degradation.
        self.degraded = True
        with FileLock._counter_lock:
            FileLock.degraded_acquisitions += 1
            # Mirror the count so the web worker's /healthz sees a degraded
            # lock taken by the autotrader daemon (#320).
            process_counters.set_counter(
                AUDIT_LOCK_COUNTER, FileLock.degraded_acquisitions
            )
        logger.warning(
            "[AuditLogger] Audit lock not acquired after %s attempts; "
            "continuing WITHOUT cross-process exclusion; the hash chain may "
            "fork under concurrent writers.",
            self.attempts,
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._fd is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    try:
                        os.lseek(self._fd, 0, os.SEEK_SET)
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    except Exception:
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                    except Exception:
                        pass
                os.close(self._fd)
            except Exception:
                pass
            self._fd = None


def get_audit_lock_degraded_count() -> int:
    """Number of audit writes that proceeded without cross-process exclusion."""

    with FileLock._counter_lock:
        local = FileLock.degraded_acquisitions
    return process_counters.get_counter(AUDIT_LOCK_COUNTER, local)


def reset_audit_lock_degraded_count() -> None:
    """Test helper: clear the process-local degraded-acquisition counter."""

    with FileLock._counter_lock:
        FileLock.degraded_acquisitions = 0
    process_counters.set_counter(AUDIT_LOCK_COUNTER, 0)


class TradeAuditLogger:
    """
    Append-only, crash-resilient trade execution audit logger.
    Guarantees that every trade state transition is durably written and fsynced.
    """

    def __init__(self, log_file: Optional[Path] = None):
        self.log_file = Path(log_file or DEFAULT_AUDIT_FILE)
        self.lock_file = self.log_file.with_suffix(".lock")
        self._last_hash: Optional[str] = None
        self._last_seq: int = 0
        self._tail_corrupt = False
        self._needs_separator = False
        self._ensure_log_file_ready()

    def _ensure_log_file_ready(self) -> None:
        """Ensures the parent directory and log file exist, and retrieves current tail hash/seq."""
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.log_file.exists():
            # Initialize with GENESIS record only when there is no continuation
            # state from a rotated segment; otherwise a restart after rotation
            # would silently re-root the chain.
            with FileLock(self.lock_file):
                if (
                    not self.log_file.exists()
                    and not self._chain_state_path().exists()
                ):
                    self._write_genesis_record()
        self._read_tail_state()
        if self._tail_corrupt or self._needs_separator:
            # Repair on startup too, so verify/replay do not stay disabled
            # until the first new write.
            with FileLock(self.lock_file):
                self._read_tail_state()
                repairs = 0
                while self._tail_corrupt and repairs < 100:
                    if not self._recover_torn_tail():
                        break
                    self._read_tail_state()
                    repairs += 1
                self._ensure_separator_locked()

    MAX_LOG_BYTES = 50 * 1024 * 1024
    MAX_ARCHIVES = 5

    def _chain_state_path(self) -> Path:
        """Sidecar holding the tail of the previous segment (continuation state)."""

        return self.log_file.with_name(f"{self.log_file.stem}.chainstate.json")

    def _anchor_path(self) -> Path:
        """Sidecar holding the last record of the newest pruned archive."""

        return self.log_file.with_name(f"{self.log_file.stem}.chainanchor.json")

    @staticmethod
    def _read_state_file(path: Path) -> Tuple[Optional[Tuple[int, str]], Optional[str]]:
        """Return ``((seq, hash), error)``; a missing file is ``(None, None)``."""

        if not path.exists():
            return None, None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            seq = data.get("seq")
            hash_value = data.get("hash")
            if (
                isinstance(seq, bool)
                or not isinstance(seq, int)
                or seq < -1
            ):
                raise ValueError(f"invalid seq {seq!r}")
            if not isinstance(hash_value, str) or not hash_value:
                raise ValueError("missing hash")
            return (int(seq), hash_value), None
        except Exception as exc:
            return None, str(exc)

    def _write_state_file(self, path: Path, seq: int, hash_value: str) -> bool:
        payload = json.dumps({"seq": int(seq), "hash": str(hash_value)})
        last_error: Optional[OSError] = None
        for attempt in range(6):
            # A fresh temp name per attempt avoids Windows sharing/AV locks on
            # a just-replaced file and makes the retry actually retry.
            tmp = path.with_name(
                f"{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex}"
            )
            try:
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, path)
                return True
            except OSError as exc:
                last_error = exc
                try:
                    tmp.unlink()
                except OSError:
                    pass
                if attempt < 5:
                    time.sleep(0.01 * (attempt + 1))
        logger.error("[AuditLogger] Could not write %s: %s", path, last_error)
        return False

    def _read_anchor(self) -> Tuple[Optional[Tuple[int, str]], Optional[str]]:
        return self._read_state_file(self._anchor_path())

    @staticmethod
    def _last_record_of(path: Path) -> Optional[Tuple[int, str]]:
        """Return ``(seq, hash)`` of a segment's final valid record."""

        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size == 0:
                    return None
                pos = size
                chunk = b""
                last_line = None
                while pos > 0:
                    step = min(8192, pos)
                    pos -= step
                    f.seek(pos)
                    chunk = f.read(step) + chunk
                    stripped = chunk.rstrip(b"\r\n")
                    split = stripped.rfind(b"\n")
                    if split != -1:
                        last_line = stripped[split + 1 :]
                        break
                    if pos == 0:
                        last_line = stripped
            if not last_line:
                return None
            record = json.loads(last_line.decode("utf-8"))
            if not isinstance(record, dict):
                return None
            seq = record.get("seq")
            hash_value = record.get("hash")
            if (
                isinstance(seq, bool)
                or not isinstance(seq, int)
                or seq < 0
                or not isinstance(hash_value, str)
                or not hash_value
            ):
                return None
            return int(seq), hash_value
        except Exception as exc:
            logger.warning("[AuditLogger] Could not read segment tail %s: %s", path, exc)
            return None

    def _maybe_rotate_locked(self) -> None:
        """Rotate the JSONL once it exceeds the size cap (called under lock)."""
        try:
            if (
                not self.log_file.exists()
                or self.log_file.stat().st_size < self.MAX_LOG_BYTES
            ):
                return
            stamp = timezone.now().strftime("%Y%m%d%H%M%S%f")
            # Windows clock resolution can repeat a microsecond under a fast
            # loop; os.replace() onto an existing archive would overwrite a
            # segment and silently break the chain.  Every segment name carries
            # a zero-padded counter so repeats stay unique AND still sort
            # chronologically by name (verification concatenates by name).
            # Never reuse a counter that was pruned: retention deletes the
            # oldest names, so restarting at 0 would make a newer segment sort
            # before a surviving older one and break chain verification.
            next_counter = 0
            counter_re = re.compile(
                rf"^{re.escape(self.log_file.stem)}\.{re.escape(stamp)}"
                rf"-(\d{{4}}){re.escape(self.log_file.suffix)}$"
            )
            for existing in self.log_file.parent.glob(
                f"{self.log_file.stem}.{stamp}-*{self.log_file.suffix}"
            ):
                match = counter_re.match(existing.name)
                if match:
                    next_counter = max(
                        next_counter, int(match.group(1)) + 1
                    )
            archive = None
            for counter in range(next_counter, 10000):
                candidate = self.log_file.with_name(
                    f"{self.log_file.stem}.{stamp}-{counter:04d}"
                    f"{self.log_file.suffix}"
                )
                if not candidate.exists():
                    archive = candidate
                    break
            if archive is None:
                logger.error(
                    "[AuditLogger] Rotation skipped: too many segments share "
                    "the timestamp %s.",
                    stamp,
                )
                return
            # Persist the continuation (seq/hash) BEFORE moving the file.  The
            # next segment must continue this chain, not start a fresh genesis.
            if not self._write_state_file(
                self._chain_state_path(),
                self._last_seq,
                self._last_hash or GENESIS_HASH,
            ):
                logger.error(
                    "[AuditLogger] Rotation skipped: could not persist the "
                    "chain continuation state."
                )
                return
            try:
                os.replace(self.log_file, archive)
            except OSError as exc:
                logger.warning("[AuditLogger] Log rotation failed: %s", exc)
                return

            archives = sorted(
                self.log_file.parent.glob(
                    f"{self.log_file.stem}.*{self.log_file.suffix}"
                )
            )
            keep = max(1, int(self.MAX_ARCHIVES))
            anchor_path = self._anchor_path()
            previous_anchor = self._read_anchor()[0]
            for old in archives[: -keep]:
                tail = self._last_record_of(old)
                # Persist the new anchor BEFORE deleting the segment.  If the
                # anchor cannot be written, leave the archive in place rather
                # than leaving a gap that verification can never reconcile.
                if tail is not None and not self._write_state_file(
                    anchor_path, *tail
                ):
                    logger.error(
                        "[AuditLogger] Retention paused: could not persist "
                        "the anchor before pruning %s.",
                        old,
                    )
                    break
                try:
                    old.unlink()
                except OSError as exc:
                    logger.warning(
                        "[AuditLogger] Could not prune archive %s: %s", old, exc
                    )
                    # The anchor now points at a segment that still exists;
                    # restore the last still-correct anchor before leaving.
                    if tail is not None:
                        if previous_anchor is None:
                            try:
                                anchor_path.unlink()
                            except OSError:
                                pass
                        else:
                            self._write_state_file(
                                anchor_path, *previous_anchor
                            )
                    break
                if tail is not None:
                    previous_anchor = tail
        except OSError as exc:
            logger.warning("[AuditLogger] Log rotation failed: %s", exc)

    def _write_genesis_record(self) -> None:
        """Writes initial genesis record establishing the cryptographic chain."""
        now_iso = timezone.now().isoformat()
        genesis_entry = {
            "seq": 0,
            "record_id": str(uuid.uuid4()),
            "timestamp": now_iso,
            "event_type": "AUDIT_GENESIS",
            "trade_id": None,
            "portfolio_id": None,
            "portfolio_name": None,
            "ticker": None,
            "trade_type": None,
            "order_type": None,
            "quantity": 0,
            "price": "0.0000",
            "filled_quantity": 0,
            "filled_price": "0.0000",
            "order_value": "0.00",
            "commission": "0.00",
            "external_order_id": None,
            "snaptrade_order_id": None,
            "status": "INITIALIZED",
            "error_message": "",
            "prev_hash": GENESIS_HASH,
            "metadata": {
                "version": "1.0",
                "engine": "FLEET_2_PERSISTENCE",
                "sqlite_wal": True,
            },
        }
        h = compute_record_hash(genesis_entry, GENESIS_HASH)
        genesis_entry["hash"] = h

        line = json.dumps(genesis_entry, sort_keys=True) + "\n"
        fd = os.open(str(self.log_file), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

        self._last_hash = h
        self._last_seq = 0

    def _read_tail_state(self) -> None:
        """Reads the last line of the audit log to determine last_hash and last_seq."""
        self._tail_corrupt = False
        self._needs_separator = False
        if not self.log_file.exists() or self.log_file.stat().st_size == 0:
            # A rotated segment was moved away: continue from the persisted
            # chain state instead of re-rooting at genesis.
            state_path = self._chain_state_path()
            if state_path.exists():
                state, state_error = self._read_state_file(state_path)
                if state_error or state is None:
                    logger.error(
                        "[AuditLogger] Unreadable chain continuation state %s: %s",
                        state_path,
                        state_error,
                    )
                    self._tail_corrupt = True
                    self._last_seq = 0
                    self._last_hash = GENESIS_HASH
                    return
                self._last_seq, self._last_hash = state
                return
            self._last_hash = GENESIS_HASH
            self._last_seq = 0
            return

        last_line = None
        ends_with_newline = False
        try:
            size = self.log_file.stat().st_size
            with open(self.log_file, "rb") as f:
                f.seek(size - 1)
                ends_with_newline = f.read(1) in (b"\n", b"\r")
                # Scan backwards in blocks until the newline that terminates
                # the previous record, so a single record larger than the
                # read window is never mistaken for a torn write.
                pos = size
                chunk = b""
                while pos > 0:
                    step = min(8192, pos)
                    pos -= step
                    f.seek(pos)
                    chunk = f.read(step) + chunk
                    stripped = chunk.rstrip(b"\r\n")
                    split = stripped.rfind(b"\n")
                    if split != -1:
                        last_line = stripped[split + 1:]
                        break
                    if pos == 0:
                        last_line = stripped
        except Exception as e:
            logger.warning(f"[AuditLogger] Could not tail log file: {e}")

        if last_line:
            try:
                rec = json.loads(last_line.decode("utf-8", errors="replace"))
                self._last_seq = int(rec.get("seq", 0))
                self._last_hash = rec.get("hash")
                # A complete final record that lost only its newline is not
                # corrupt; the separator is restored before the next append.
                self._needs_separator = not ends_with_newline
            except Exception:
                # Do not pretend the log is empty: a torn/corrupt final line
                # must be quarantined before the next append, otherwise the
                # chain silently re-roots at seq=1 with the genesis hash.
                self._tail_corrupt = True
                self._last_seq = 0
                self._last_hash = GENESIS_HASH
        else:
            self._tail_corrupt = True
            self._last_seq = 0
            self._last_hash = GENESIS_HASH

    def _ensure_separator_locked(self) -> None:
        """Restore the newline ending a valid final record (called under lock)."""

        if not self._needs_separator:
            return
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        try:
            fd = os.open(str(self.log_file), flags, 0o644)
            try:
                os.write(fd, b"\n")
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            logger.error(
                "[AuditLogger] Could not restore the missing audit line "
                "separator: %s",
                exc,
            )
            return
        self._needs_separator = False

    def _recover_torn_tail(self) -> bool:
        """Quarantine and truncate an unparseable final line.

        Called under the audit file lock.  The torn bytes are appended to a
        sidecar so they are not silently discarded, and the remaining chain is
        left intact so the next record can continue from the last valid hash.
        """

        if not self.log_file.exists() or self.log_file.stat().st_size == 0:
            return False
        try:
            data = self.log_file.read_bytes()
        except OSError as exc:
            logger.error("[AuditLogger] Could not read torn audit tail: %s", exc)
            return False

        end = len(data.rstrip(b"\r\n"))
        if end == 0:
            return False
        start = data.rfind(b"\n", 0, end) + 1
        tail = data[start:end]
        if not tail:
            return False
        try:
            json.loads(tail.decode("utf-8", errors="strict"))
            return False
        except Exception:
            pass

        sidecar = self.log_file.with_name(self.log_file.name + ".corrupt")
        try:
            with open(sidecar, "ab") as corrupt_file:
                corrupt_file.write(tail + b"\n")
                corrupt_file.flush()
                os.fsync(corrupt_file.fileno())
            with open(self.log_file, "r+b") as log_file:
                log_file.truncate(start)
                log_file.flush()
                os.fsync(log_file.fileno())
        except OSError as exc:
            logger.error(
                "[AuditLogger] Could not quarantine torn audit tail: %s", exc
            )
            return False

        logger.error(
            "[AuditLogger] Quarantined torn/corrupt audit tail (%s bytes) to %s; "
            "the hash chain remains valid.",
            len(tail),
            sidecar,
        )
        if self.log_file.stat().st_size == 0:
            self._write_genesis_record()
        return True

    def log_event(
        self,
        event_type: str,
        trade: Optional[Any] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Durably appends a structured trade event to the audit log with crash resilience.
        """
        data = data or {}
        now_dt = timezone.now()
        now_iso = now_dt.isoformat()

        # Extract normalized attributes from Trade model or provided data
        trade_id = getattr(trade, "id", None) or data.get("trade_id")
        portfolio_id = None
        portfolio_name = None
        if trade and hasattr(trade, "portfolio") and trade.portfolio:
            portfolio_id = trade.portfolio.id
            portfolio_name = trade.portfolio.name
        else:
            portfolio_id = data.get("portfolio_id")
            portfolio_name = data.get("portfolio_name")

        ticker = None
        if trade and hasattr(trade, "stock") and trade.stock:
            ticker = trade.stock.ticker
        else:
            ticker = data.get("ticker")

        trade_type = getattr(trade, "trade_type", None) or data.get("trade_type")
        order_type = getattr(trade, "order_type", None) or data.get("order_type")
        quantity = getattr(trade, "quantity", None) if trade is not None else data.get("quantity", 0)
        price = getattr(trade, "price", None) or data.get("price")
        filled_qty = getattr(trade, "filled_quantity", None) if trade is not None else data.get("filled_quantity", 0)
        filled_prc = getattr(trade, "filled_price", None) or data.get("filled_price")
        order_val = getattr(trade, "order_value", None) or data.get("order_value")
        comm = getattr(trade, "commission", None) or data.get("commission", "0.00")
        ext_oid = getattr(trade, "external_order_id", None) or data.get("external_order_id")
        snap_oid = getattr(trade, "snaptrade_order_id", None) or data.get("snaptrade_order_id")
        status = getattr(trade, "status", None) or data.get("status")
        err_msg = getattr(trade, "error_message", None) or data.get("error_message", "")

        def _first_not_none(*values):
            for value in values:
                if value is not None:
                    return value
            return None

        source = getattr(trade, "source", None) or data.get("source")
        is_overnight = _first_not_none(
            getattr(trade, "is_overnight", None) if trade is not None else None,
            data.get("is_overnight"),
        )
        time_in_force = (
            getattr(trade, "time_in_force", None) or data.get("time_in_force")
        )
        parent_trade_id = (
            getattr(trade, "parent_trade_id", None)
            if trade is not None
            else data.get("parent_trade_id")
        )
        decision_reference_price = _first_not_none(
            getattr(trade, "decision_reference_price", None)
            if trade is not None
            else None,
            data.get("decision_reference_price"),
        )
        decision_reference_source = (
            getattr(trade, "decision_reference_source", None)
            or data.get("decision_reference_source")
        )
        decision_slippage_bps = _first_not_none(
            getattr(trade, "decision_slippage_bps", None)
            if trade is not None
            else None,
            data.get("decision_slippage_bps"),
        )
        submit_slippage_bps = _first_not_none(
            getattr(trade, "submit_slippage_bps", None)
            if trade is not None
            else None,
            data.get("submit_slippage_bps"),
        )
        slippage_bps = _first_not_none(
            getattr(trade, "slippage_bps", None) if trade is not None else None,
            data.get("slippage_bps"),
        )
        slippage_source = (
            getattr(trade, "slippage_source", None)
            or data.get("slippage_source")
        )
        slippage_session = (
            getattr(trade, "slippage_session", None)
            or data.get("slippage_session")
        )
        correlation_id = data.get("correlation_id") or (
            f"trade-{trade_id}" if trade_id is not None else None
        )

        meta = {
            "pid": os.getpid(),
            "is_settled": getattr(trade, "is_settled", None),
            "submitted_at": getattr(trade, "submitted_at", None),
            "filled_at": getattr(trade, "filled_at", None),
        }
        if "metadata" in data and isinstance(data["metadata"], dict):
            meta.update(data["metadata"])
        meta = redact_secrets_in_obj(meta)

        with FileLock(self.lock_file) as lock:
            if lock.degraded:
                meta["audit_lock_degraded"] = True
            # Repair the tail BEFORE rotation.  Rotating first would archive a
            # torn/long final line as an invalid file and replace the live log
            # with a fresh genesis, silently re-rooting the chain.
            self._read_tail_state()
            repairs = 0
            while self._tail_corrupt and repairs < 100:
                if not self._recover_torn_tail():
                    break
                self._read_tail_state()
                repairs += 1
            if self._tail_corrupt:
                raise AuditTrailCorruptError(
                    f"Audit log tail at {self.log_file} is unreadable and could "
                    "not be quarantined; refusing to append a genesis-rooted "
                    "record that would invalidate the hash chain."
                )
            self._ensure_separator_locked()
            self._maybe_rotate_locked()
            # Rotation starts a new file with its own genesis record.
            self._read_tail_state()
            self._ensure_separator_locked()
            next_seq = self._last_seq + 1
            prev_h = self._last_hash or GENESIS_HASH

            record: Dict[str, Any] = {
                "seq": next_seq,
                "record_id": str(uuid.uuid4()),
                "timestamp": now_iso,
                "event_type": str(event_type).upper(),
                "trade_id": trade_id,
                "portfolio_id": portfolio_id,
                "portfolio_name": portfolio_name,
                "ticker": ticker,
                "trade_type": str(trade_type) if trade_type else None,
                "order_type": str(order_type) if order_type else None,
                "quantity": float(quantity) if quantity is not None else 0,
                "price": str(price) if price is not None else None,
                "filled_quantity": float(filled_qty) if filled_qty is not None else 0,
                "filled_price": str(filled_prc) if filled_prc is not None else None,
                "order_value": str(order_val) if order_val is not None else None,
                "commission": str(comm) if comm is not None else "0.00",
                "external_order_id": str(ext_oid) if ext_oid else None,
                "snaptrade_order_id": str(snap_oid) if snap_oid else None,
                "status": str(status) if status else None,
                "error_message": redact_secrets(str(err_msg)) if err_msg else "",
                "source": str(source) if source else None,
                "is_overnight": (
                    bool(is_overnight) if is_overnight is not None else None
                ),
                "time_in_force": str(time_in_force) if time_in_force else None,
                "parent_trade_id": parent_trade_id,
                "decision_reference_price": (
                    str(decision_reference_price)
                    if decision_reference_price is not None
                    else None
                ),
                "decision_reference_source": (
                    str(decision_reference_source)
                    if decision_reference_source
                    else None
                ),
                "decision_slippage_bps": (
                    str(decision_slippage_bps)
                    if decision_slippage_bps is not None
                    else None
                ),
                "submit_slippage_bps": (
                    str(submit_slippage_bps)
                    if submit_slippage_bps is not None
                    else None
                ),
                "slippage_bps": (
                    str(slippage_bps) if slippage_bps is not None else None
                ),
                "slippage_source": (
                    str(slippage_source) if slippage_source else None
                ),
                "slippage_session": (
                    str(slippage_session) if slippage_session else None
                ),
                "correlation_id": correlation_id,
                "prev_hash": prev_h,
                "metadata": _to_json_serializable(meta),
            }

            rec_hash = compute_record_hash(record, prev_h)
            record["hash"] = rec_hash

            # Atomic write and hardware fsync flush
            line_str = json.dumps(record, sort_keys=True) + "\n"
            flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY

            fd = os.open(str(self.log_file), flags, 0o644)
            try:
                os.write(fd, line_str.encode("utf-8"))
                os.fsync(fd)  # Hardware flush: guarantees zero data loss on crash
            finally:
                os.close(fd)

            self._last_seq = next_seq
            self._last_hash = rec_hash

        return record

    def _segment_paths(self, target_path: Path) -> List[Path]:
        """Return the ordered segments for the configured trail.

        A custom single-file verification/replay stays on that file; the
        canonical trail includes every rotated archive plus the live segment.
        """

        if target_path.resolve() != Path(self.log_file).resolve():
            return [target_path]
        archives = sorted(
            self.log_file.parent.glob(
                f"{self.log_file.stem}.*{self.log_file.suffix}"
            ),
            key=lambda path: path.name,
        )
        return archives + [target_path]

    def verify_audit_trail(self, file_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
        """
        Scans and verifies the cryptographic SHA-256 hash chain and JSON integrity of the audit log.

        The live file and its rotated archives are verified as ONE continuous
        chain (oldest archive -> live).  A deleted or reordered segment leaves a
        sequence/hash gap instead of silently re-rooting, and retention pruning
        advances a small anchor sidecar so legitimate pruning stays verifiable.
        """
        target_path = Path(file_path or self.log_file)
        if not target_path.exists():
            return {
                "valid": False,
                "error": f"Log file '{target_path}' does not exist.",
                "total_records": 0,
            }

        segment_mode = target_path.resolve() == Path(self.log_file).resolve()
        corrupted_lines: List[Dict[str, Any]] = []
        expected_seq = 0
        expected_prev_hash = GENESIS_HASH

        if segment_mode:
            segment_paths = self._segment_paths(target_path)
            anchor, anchor_error = self._read_anchor()
            if anchor_error:
                corrupted_lines.append({
                    "line": 0,
                    "segment": self._anchor_path().name,
                    "error": f"Invalid audit chain anchor: {anchor_error}",
                })
            elif anchor is not None:
                expected_seq = anchor[0] + 1
                expected_prev_hash = anchor[1]
        else:
            segment_paths = [target_path]

        total_records = 0
        for segment in segment_paths:
            try:
                segment_file = open(segment, "r", encoding="utf-8")
            except OSError as exc:
                corrupted_lines.append({
                    "line": 0,
                    "segment": segment.name,
                    "error": f"Cannot read audit segment: {exc}",
                })
                continue

            with segment_file:
                for line_no, raw_line in enumerate(segment_file, start=1):
                    clean_line = raw_line.strip()
                    if not clean_line:
                        continue

                    total_records += 1
                    try:
                        record = json.loads(clean_line)
                    except Exception as e:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": f"JSON decode error: {e}",
                            "raw": clean_line[:120],
                        })
                        continue

                    if not isinstance(record, dict):
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": (
                                "Invalid record shape: expected a JSON object, "
                                f"got {type(record).__name__}"
                            ),
                            "raw": clean_line[:120],
                        })
                        continue

                    rec_seq = record.get("seq")
                    rec_hash = record.get("hash")
                    rec_prev_hash = record.get("prev_hash")

                    if (
                        not isinstance(rec_seq, int)
                        or isinstance(rec_seq, bool)
                        or rec_seq < 0
                    ):
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": (
                                "Invalid seq: expected a non-negative integer, "
                                f"got {rec_seq!r}"
                            ),
                            "raw": clean_line[:120],
                        })
                        continue
                    if not isinstance(rec_hash, str) or not rec_hash:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": "Invalid record: missing hash",
                            "raw": clean_line[:120],
                        })
                        continue
                    if not isinstance(rec_prev_hash, str) or not rec_prev_hash:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": "Invalid record: missing prev_hash",
                            "raw": clean_line[:120],
                        })
                        continue

                    if rec_seq != expected_seq:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": f"Sequence gap: expected {expected_seq}, found {rec_seq}",
                        })

                    if rec_prev_hash != expected_prev_hash:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": f"Hash chain break: expected prev_hash '{expected_prev_hash}', got '{rec_prev_hash}'",
                        })

                    # Recompute record hash.  A structurally bizarre but
                    # parseable JSON object must be reported as corruption, not
                    # crash the verifier.
                    try:
                        computed_hash = compute_record_hash(record, rec_prev_hash)
                    except Exception as hash_err:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": f"Cannot recompute record hash: {hash_err}",
                        })
                        continue
                    if computed_hash != rec_hash:
                        corrupted_lines.append({
                            "line": line_no,
                            "segment": segment.name,
                            "error": f"Tampered record: computed hash '{computed_hash}' does not match '{rec_hash}'",
                        })

                    expected_seq = rec_seq + 1
                    expected_prev_hash = rec_hash

        if total_records == 0:
            corrupted_lines.append({
                "line": 0,
                "segment": target_path.name,
                "error": "Audit log contains no records",
            })

        return {
            "valid": len(corrupted_lines) == 0,
            "total_records": total_records,
            "corrupted_records_count": len(corrupted_lines),
            "corrupted_details": corrupted_lines,
            "head_seq": expected_seq - 1 if total_records > 0 else -1,
            "head_hash": expected_prev_hash,
        }

    def replay_audit_trail(self, file_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
        """
        Replays the audit log sequentially to reconstruct trade states and cash movements.
        Enables offline ledger reconstruction and cross-verification against SQLite DB state.
        """
        target_path = Path(file_path or self.log_file)
        verification = self.verify_audit_trail(target_path)
        if not verification["valid"]:
            return {
                "success": False,
                "error": "Cannot replay invalid or corrupted audit log.",
                "verification": verification,
            }

        reconstructed_trades: Dict[int, Dict[str, Any]] = {}
        cash_deltas: Dict[int, Decimal] = {}
        fills_count = 0

        records = []
        for segment in self._segment_paths(target_path):
            with open(segment, "r", encoding="utf-8") as f:
                for raw_line in f:
                    clean_line = raw_line.strip()
                    if clean_line:
                        records.append(json.loads(clean_line))

        # A lifecycle save emits ORDER_FILLED when status reaches FILLED, and
        # the matching TradeFill emits FILL_EXECUTED.  Counting both double-
        # books the same fill.  Prefer the granular fill row when it exists;
        # keep ORDER_FILLED as the legacy fallback for older trails.
        granular_fill_trades = {
            record.get("trade_id")
            for record in records
            if record.get("event_type") in ("FILL_EXECUTED", "TRADE_FILLED")
            and record.get("trade_id")
        }
        # A fill row is the unit of truth.  If the same TradeFill reached the
        # trail more than once (a retried hook, an explicit log_fill_event), it
        # must still replay as one fill with one cash movement.  fill_id is the
        # TradeFill primary key, so distinct partial fills keep distinct ids.
        replayed_fill_ids = set()

        for record in records:
            ev = record.get("event_type")
            tid = record.get("trade_id")
            pid = record.get("portfolio_id")

            if not tid:
                continue

            if tid not in reconstructed_trades:
                reconstructed_trades[tid] = {
                    "trade_id": tid,
                    "portfolio_id": pid,
                    "portfolio_name": record.get("portfolio_name"),
                    "ticker": record.get("ticker"),
                    "trade_type": record.get("trade_type"),
                    "order_type": record.get("order_type"),
                    "quantity": record.get("quantity"),
                    "status": record.get("status"),
                    "filled_quantity": 0,
                    "filled_price": None,
                    "fills": [],
                    "events": [],
                }

            trade_state = reconstructed_trades[tid]
            trade_state["events"].append(ev)
            trade_state["status"] = record.get("status")

            is_granular_fill = ev in ("FILL_EXECUTED", "TRADE_FILLED")
            if is_granular_fill:
                metadata = record.get("metadata")
                fill_id = (
                    metadata.get("fill_id")
                    if isinstance(metadata, dict)
                    else None
                )
                if fill_id is not None:
                    if fill_id in replayed_fill_ids:
                        # Same TradeFill row already replayed: keep the event
                        # for traceability but do not count or move cash twice.
                        is_granular_fill = False
                    else:
                        replayed_fill_ids.add(fill_id)
            is_legacy_fill = ev == "ORDER_FILLED" and tid not in granular_fill_trades
            if is_granular_fill or is_legacy_fill:
                fills_count += 1
                fq = record.get("filled_quantity") or record.get("quantity", 0)
                fp = Decimal(str(record.get("filled_price") or record.get("price", "0")))
                comm = Decimal(str(record.get("commission", "0.00")))
                trade_state["filled_quantity"] = fq
                trade_state["filled_price"] = str(fp)

                if pid:
                    if pid not in cash_deltas:
                        cash_deltas[pid] = Decimal("0.00")
                    cost = (Decimal(str(fq)) * fp)
                    tt = (record.get("trade_type") or "").upper()
                    if tt == "BUY":
                        cash_deltas[pid] -= (cost + comm)
                    elif tt == "SELL":
                        cash_deltas[pid] += (cost - comm)

        return {
            "success": True,
            "total_trades_reconstructed": len(reconstructed_trades),
            "total_fills_replayed": fills_count,
            "portfolio_cash_deltas": {pid: str(delta) for pid, delta in cash_deltas.items()},
            "trades": reconstructed_trades,
            "verification": verification,
        }


# Global Audit Logger Singleton
_LOGGER_INSTANCE: Optional[TradeAuditLogger] = None


def get_audit_logger(log_file: Optional[Path] = None) -> TradeAuditLogger:
    """Returns the singleton TradeAuditLogger instance."""
    global _LOGGER_INSTANCE
    if _LOGGER_INSTANCE is None or (log_file is not None and _LOGGER_INSTANCE.log_file != log_file):
        _LOGGER_INSTANCE = TradeAuditLogger(log_file=log_file)
    return _LOGGER_INSTANCE


def log_trade_event(
    event_type: str,
    trade: Optional[Any] = None,
    data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Convenience functional helper to log a trade event."""
    return get_audit_logger().log_event(event_type=event_type, trade=trade, data=data)


def log_fill_event(
    fill: Any,
    extra_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Convenience helper to log an individual fill event from TradeFill."""
    trade = getattr(fill, "trade", None)
    data = {
        "filled_quantity": fill.fill_quantity,
        "filled_price": fill.fill_price,
        "commission": fill.commission,
        "external_order_id": fill.external_fill_id,
        "metadata": {
            "fill_id": fill.id,
            "liquidity": fill.liquidity,
            "exchange": fill.exchange,
            **(extra_data or {}),
        },
    }
    return get_audit_logger().log_event(event_type="FILL_EXECUTED", trade=trade, data=data)


def verify_audit_log(file_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Public helper to verify audit trail cryptographic integrity."""
    return get_audit_logger().verify_audit_trail(file_path=file_path)


def replay_audit_log(file_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Public helper to replay and reconstruct ledger states from audit trail."""
    return get_audit_logger().replay_audit_trail(file_path=file_path)


# =====================================================================
# Automated Signal Hooks for Zero-Data-Loss Trade Lifecycle Tracking
# =====================================================================

@receiver(post_save, dispatch_uid="audit_logger_trade_save")
def auto_audit_trade_lifecycle(sender, instance, created, **kwargs):
    """
    Automatically captures every Trade creation and status mutation in the append-only JSONL log.
    Catches all trades placed through brokers, autotrader, tests, or admin UI.
    """
    from portfolio.models import Trade
    if not isinstance(instance, Trade):
        return

    try:
        ev_type = "ORDER_CREATED" if created else f"ORDER_{instance.status.upper()}"
        # Skip if raw model update or signal loop
        if kwargs.get("raw", False):
            return
        # A partial save that only touches non-lifecycle fields (OCO error
        # text, reconciled ids, etc.) must not append a duplicate ORDER_<STATUS>
        # record for an unchanged trade.
        update_fields = kwargs.get("update_fields")
        if not created and update_fields is not None:
            lifecycle_fields = {
                "status",
                "filled_quantity",
                "filled_price",
                "filled_at",
                "is_settled",
                "order_value",
            }
            if not (set(update_fields) & lifecycle_fields):
                return

        # Snapshot the values at signal time.  The write itself must wait for
        # the surrounding transaction to commit: a rolled-back fill must not
        # leave a phantom ORDER_* record that the hash chain considers valid.
        snapshot = copy(instance)
        metadata = {
            "created": created,
            "update_fields": list(kwargs.get("update_fields") or []),
        }

        def _write_audit():
            try:
                get_audit_logger().log_event(
                    event_type=ev_type,
                    trade=snapshot,
                    data={"metadata": metadata},
                )
            except Exception as exc:
                logger.error(
                    "[AuditLogger Hook] Failed to auto-audit trade %s: %s",
                    getattr(snapshot, "id", None),
                    exc,
                )

        if transaction.get_connection().in_atomic_block:
            transaction.on_commit(_write_audit)
        else:
            _write_audit()
    except Exception as exc:
        logger.error(f"[AuditLogger Hook] Failed to auto-audit trade {getattr(instance, 'id', None)}: {exc}")


@receiver(post_save, dispatch_uid="audit_logger_fill_save")
def auto_audit_trade_fill(sender, instance, created, **kwargs):
    """
    Automatically logs granular TradeFill events into the append-only JSONL audit log.
    """
    from portfolio.models import TradeFill
    if not isinstance(instance, TradeFill):
        return

    try:
        if kwargs.get("raw", False):
            return

        snapshot = copy(instance)

        def _write_audit():
            try:
                log_fill_event(snapshot)
            except Exception as exc:
                logger.error(
                    "[AuditLogger Hook] Failed to auto-audit fill %s: %s",
                    getattr(snapshot, "id", None),
                    exc,
                )

        if transaction.get_connection().in_atomic_block:
            transaction.on_commit(_write_audit)
        else:
            _write_audit()
    except Exception as exc:
        logger.error(f"[AuditLogger Hook] Failed to auto-audit fill {getattr(instance, 'id', None)}: {exc}")
