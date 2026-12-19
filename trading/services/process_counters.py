"""Cross-process health counters.

The autotrader daemon and the web worker are separate processes.  A counter
kept only in a module global is invisible to ``/healthz`` when the daemon is
the one that fails, so the three health counters (trade-sync failures,
unconfirmed cancels, degraded audit locks) are mirrored to a small JSON
sidecar under ``RUNTIME_DIR``.  Writes are atomic (temp file + ``os.replace``)
so a reader never sees a half-written file.

The sidecar is the shared truth: a reader in another process sees the value
the writer last persisted.  When the sidecar is missing or unreadable the
caller falls back to its own in-process value.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Test seam: a child interpreter cannot share the parent's per-process
# RUNTIME_DIR, so the suite points it at the parent's directory explicitly.
COUNTER_DIR_ENV = "HEALTH_COUNTER_DIR"


def counter_dir() -> Path:
    """Directory holding the counter sidecars (shared by every process)."""

    override = os.environ.get(COUNTER_DIR_ENV, "").strip()
    if override:
        return Path(override)
    try:
        from django.conf import settings

        base = getattr(settings, "RUNTIME_DIR", None) or getattr(
            settings, "BASE_DIR", None
        )
    except Exception:
        base = None
    return Path(base) if base else Path(os.getcwd())


def counter_path(name: str) -> Path:
    return counter_dir() / f".health_counter_{name}.json"


def get_counter(name: str, default: Optional[int] = None) -> Optional[int]:
    """Read a persisted counter, or ``default`` when it is absent/unreadable."""

    path = counter_path(name)
    for attempt in range(3):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return int(data["value"])
        except FileNotFoundError:
            return default
        except (
            PermissionError,
            json.JSONDecodeError,
            OSError,
            KeyError,
            TypeError,
            ValueError,
        ):
            if attempt == 2:
                return default
            time.sleep(0.01)
    return default


def set_counter(name: str, value: int) -> None:
    """Persist a counter atomically.  Never raises: health must not break."""

    value = int(value)
    if get_counter(name) == value:
        return
    path = counter_path(name)
    tmp = path.with_name(f"{path.name}.tmp_{os.getpid()}_{threading.get_ident()}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"value": value}, handle)
        for _ in range(8):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.01)
        # Windows can keep the destination locked; a direct write still beats
        # losing the counter entirely.
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"value": value}, handle)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("[HealthCounters] could not persist %s=%s: %s", name, value, exc)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
