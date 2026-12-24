"""
Production Health Watchdog & Deadlock Prevention Service.

Provides:
1. Multi-process heartbeat state tracking (atomic JSON file + Django cache fallback).
2. Background thread watchdog monitoring loop execution times, detecting deadlocks or hung sockets,
   and dumping thread stack traces on hang.
3. System health diagnosis (database connection, latency, autotrader lifecycle state, portfolio status).
4. Auto-recovery triggers for hung connections or stalled loops.
"""

import json
import logging
import os
import sys
import threading
import time
import traceback
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, Any, Optional

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

logger = logging.getLogger(__name__)

# Heartbeat file location (temp runtime in tests, project root in production)
HEARTBEAT_FILE = Path(
    getattr(settings, "RUNTIME_DIR", settings.BASE_DIR)
) / ".autotrader_heartbeat.json"
CACHE_KEY_ACTIVE = "autotrader_daemon_active"
CACHE_KEY_STATE = "autotrader_watchdog_state"


class WatchdogState:
    """Encapsulates in-memory and persistent heartbeat telemetry."""

    def __init__(self):
        self.lock = threading.Lock()
        # ``None`` means this process has never pulsed.  Seeding it with the
        # import time made a daemon that never started look freshly alive.
        self.last_pulse_timestamp: Optional[float] = None
        self.last_stage: str = "init"
        self.consecutive_errors: int = 0
        self.last_error: Optional[str] = None
        self.last_error_time: Optional[float] = None
        self.loop_count: int = 0
        self.total_exits: int = 0
        self.started_at: float = time.time()
        self.pid: int = os.getpid()
        self.source: str = "run_autotrader"
        self.mode: str = "hybrid"
        self.status: str = "OFFLINE"
        self.extra_details: Dict[str, Any] = {}

    def to_dict(self) -> Dict[str, Any]:
        with self.lock:
            now = time.time()
            last_pulse = self.last_pulse_timestamp
            age = (
                max(0.0, round(now - last_pulse, 3))
                if last_pulse is not None
                else None
            )
            uptime = max(0.0, round(now - self.started_at, 1))
            return {
                "active": bool(
                    last_pulse is not None
                    and self.status in ("HEALTHY", "RUNNING", "IDLE")
                    and age <= 60.0
                ),
                "status": self.status,
                "pid": self.pid,
                "source": self.source,
                "mode": self.mode,
                "loop_count": self.loop_count,
                "total_exits": self.total_exits,
                "stage": self.last_stage,
                "consecutive_errors": self.consecutive_errors,
                "last_error": self.last_error,
                "last_error_time": self.last_error_time,
                "last_pulse_timestamp": last_pulse,
                "last_pulse_iso": (
                    datetime.fromtimestamp(
                        last_pulse, tz=dt_timezone.utc
                    ).isoformat()
                    if last_pulse is not None
                    else None
                ),
                "age_seconds": age,
                "uptime_seconds": uptime,
                "started_at_iso": datetime.fromtimestamp(self.started_at, tz=dt_timezone.utc).isoformat(),
                "details": dict(self.extra_details),
            }


_STATE_LOCK = threading.RLock()
_GLOBAL_STATE = WatchdogState()


def reset_watchdog_state():
    """Resets the global in-memory and persistent watchdog state (used for testing and full supervisor reset)."""
    global _GLOBAL_STATE, _heartbeat_write_failures, _last_heartbeat_write_warning
    with _STATE_LOCK:
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE = WatchdogState()
    _heartbeat_write_failures = 0
    _last_heartbeat_write_warning = 0.0
    if HEARTBEAT_FILE.exists():
        for _ in range(5):
            try:
                os.remove(HEARTBEAT_FILE)
                break
            except Exception as rm_err:
                logger.debug(f"[Watchdog] Remove heartbeat attempt note: {rm_err}")
                time.sleep(0.02)
        if HEARTBEAT_FILE.exists():
            try:
                with open(HEARTBEAT_FILE, "w", encoding="utf-8") as f:
                    f.write("{}")
            except Exception as wr_err:
                logger.debug(f"[Watchdog] Truncate heartbeat note: {wr_err}")
    try:
        cache.delete(CACHE_KEY_ACTIVE)
        cache.delete(CACHE_KEY_STATE)
    except Exception as c_err:
        logger.debug(f"[Watchdog] Cache clear note: {c_err}")



# A heartbeat write that keeps failing makes a live daemon look OFFLINE to the
# web process: it reads the file, not this process's memory.  Escalate the
# failure to a rate-limited WARNING instead of dropping it at DEBUG.
_HEARTBEAT_WRITE_WARN_INTERVAL = 60.0
_heartbeat_write_failures = 0
_last_heartbeat_write_warning = 0.0


def heartbeat_write_failures() -> int:
    """Number of heartbeat file writes that failed in this process."""

    return _heartbeat_write_failures


def _note_heartbeat_write_failure(error: object) -> None:
    global _heartbeat_write_failures, _last_heartbeat_write_warning
    with _STATE_LOCK:
        _heartbeat_write_failures += 1
        failures = _heartbeat_write_failures
        now = time.time()
        should_warn = now - _last_heartbeat_write_warning >= _HEARTBEAT_WRITE_WARN_INTERVAL
        if should_warn:
            _last_heartbeat_write_warning = now
    if should_warn:
        logger.warning(
            "[Watchdog] Heartbeat file write failed (%s consecutive): %s. "
            "The web process cannot see this daemon while the write fails.",
            failures,
            error,
        )


def write_heartbeat_file(state_dict: Dict[str, Any]) -> bool:
    """
    Atomically writes state dictionary to the heartbeat JSON file.
    Atomic rename ensures reading processes never see partial/corrupted JSON.
    """
    tmp_file = HEARTBEAT_FILE.with_name(f"{HEARTBEAT_FILE.name}.tmp_{os.getpid()}_{threading.get_ident()}")
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(state_dict, f, indent=2, default=str)
        for _ in range(8):
            try:
                os.replace(tmp_file, HEARTBEAT_FILE)
                return True
            except PermissionError:
                time.sleep(0.025)
        # Direct write fallback on Windows if replace lock persists
        with open(HEARTBEAT_FILE, "w", encoding="utf-8") as f:
            json.dump(state_dict, f, indent=2, default=str)
        try:
            if tmp_file.exists():
                os.remove(tmp_file)
        except Exception as rm_tmp_err:
            logger.debug(f"[Watchdog] Temp file remove note: {rm_tmp_err}")
        return True
    except Exception as e:
        _note_heartbeat_write_failure(e)
        try:
            if tmp_file.exists():
                os.remove(tmp_file)
        except Exception as rm_tmp_err:
            logger.debug(f"[Watchdog] Temp file clean note: {rm_tmp_err}")
        return False


def read_heartbeat_file(max_retries: int = 3, retry_delay: float = 0.01) -> Optional[Dict[str, Any]]:
    """
    Reads and parses the persistent heartbeat JSON file if available.
    Retries against transient PermissionError / JSONDecodeError on Windows during atomic replacement.
    """
    if not HEARTBEAT_FILE.exists():
        return None
    for attempt in range(max_retries):
        try:
            with open(HEARTBEAT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("source"):
                    return data
        except (PermissionError, json.JSONDecodeError, OSError) as e:
            if attempt < max_retries - 1:
                time.sleep(retry_delay)
                continue
            logger.debug(f"[Watchdog] Failed to read heartbeat file after {max_retries} attempts: {e}")
        except Exception as e:
            logger.debug(f"[Watchdog] Unexpected error reading heartbeat file: {e}")
            break
    return None


def _error_streak_status(consecutive_errors: int) -> str:
    """Watchdog status for an unresolved error streak (1-4 DEGRADED, 5+ ERROR)."""

    return "DEGRADED" if consecutive_errors < 5 else "ERROR"


def pulse_heartbeat(
    source: str = "run_autotrader",
    mode: str = "rapid_fire",
    loop_count: Optional[int] = None,
    stage: str = "executing",
    status: str = "HEALTHY",
    details: Optional[Dict[str, Any]] = None,
    consecutive_errors: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Pulses the watchdog heartbeat, updating both in-memory state,
    Django cache, and atomic on-disk JSON file.

    ``consecutive_errors`` defaults to ``None``, which keeps the current error
    streak: a pulse is liveness evidence, not a clean bill of health.  An
    unresolved streak keeps the daemon DEGRADED (1-4) or ERROR (5+) until a
    caller reports a clean cycle with ``consecutive_errors=0``.
    """
    now = time.time()
    with _GLOBAL_STATE.lock:
        if consecutive_errors is not None:
            _GLOBAL_STATE.consecutive_errors = max(0, int(consecutive_errors))
        streak = _GLOBAL_STATE.consecutive_errors
        if streak and status in ("HEALTHY", "RUNNING", "IDLE"):
            status = _error_streak_status(streak)
        _GLOBAL_STATE.last_pulse_timestamp = now
        _GLOBAL_STATE.source = source
        _GLOBAL_STATE.mode = mode
        _GLOBAL_STATE.last_stage = stage
        _GLOBAL_STATE.status = status
        if loop_count is not None:
            _GLOBAL_STATE.loop_count = loop_count
        if details:
            _GLOBAL_STATE.extra_details.update(details)
            if "total_exits" in details:
                _GLOBAL_STATE.total_exits = details["total_exits"]

    state_dict = _GLOBAL_STATE.to_dict()

    # 1. Update persistent file for cross-process visibility (Gunicorn <-> autotrader)
    persisted = write_heartbeat_file(state_dict)

    # 2. Update Django cache for intra-process/cache-aware lookups
    try:
        cache.set(CACHE_KEY_ACTIVE, True, timeout=90)
        cache.set(CACHE_KEY_STATE, state_dict, timeout=90)
    except Exception as cache_err:
        logger.debug(f"[Watchdog] Cache update note: {cache_err}")

    state_dict["heartbeat_persisted"] = persisted
    return state_dict


def record_watchdog_error(error: str, loop_count: Optional[int] = None) -> None:
    """Records an error condition in the watchdog state."""
    with _GLOBAL_STATE.lock:
        _GLOBAL_STATE.consecutive_errors += 1
        _GLOBAL_STATE.last_error = str(error)
        _GLOBAL_STATE.last_error_time = time.time()
        _GLOBAL_STATE.status = _error_streak_status(_GLOBAL_STATE.consecutive_errors)
        if loop_count is not None:
            _GLOBAL_STATE.loop_count = loop_count

    state_dict = _GLOBAL_STATE.to_dict()
    write_heartbeat_file(state_dict)
    try:
        cache.set(CACHE_KEY_STATE, state_dict, timeout=90)
    except Exception as cache_err:
        logger.debug(f"[Watchdog] Cache set error state note: {cache_err}")


def pulse_if_active(stage: str) -> bool:
    """Refresh the heartbeat only when a daemon pulse is already live.

    Long but healthy work -- a cold V8 panel load plus replay on the 0.1-CPU
    Render container runs past the 90s hang threshold -- would otherwise trip
    the deadlock detector on every rebalance.  A process that has never pulsed
    (a backtest, a management command) is left untouched, so no heartbeat file
    is invented for it.
    """

    with _GLOBAL_STATE.lock:
        if _GLOBAL_STATE.last_pulse_timestamp is None:
            return False
    pulse_heartbeat(stage=stage)
    return True


def record_watchdog_stop(reason: str = "stopped") -> None:
    """Marks the autotrader as stopped in watchdog state."""
    with _GLOBAL_STATE.lock:
        _GLOBAL_STATE.status = "STOPPED"
        _GLOBAL_STATE.last_stage = f"stopped: {reason}"

    state_dict = _GLOBAL_STATE.to_dict()
    state_dict["active"] = False
    write_heartbeat_file(state_dict)
    try:
        cache.delete(CACHE_KEY_ACTIVE)
        cache.set(CACHE_KEY_STATE, state_dict, timeout=90)
    except Exception as cache_err:
        logger.debug(f"[Watchdog] Cache stop state note: {cache_err}")


_PUBLIC_WATCHDOG_FIELDS = (
    "source",
    "status",
    "active",
    "age_seconds",
    "mode",
    "loop_count",
    "stage",
    "started_at",
    "last_pulse_timestamp",
    "consecutive_errors",
)


def public_watchdog_status(status: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Redact process identity, thread dumps and raw error text for public probes."""
    if not status:
        return {}
    return {key: status[key] for key in _PUBLIC_WATCHDOG_FIELDS if key in status}


def public_health_payload(health: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Liveness-only view of the health payload for anonymous probes.

    The full payload names the database vendor, query latency, sync ages, data
    provenance and position counts — operator detail.  Anonymous callers get
    the verdict and the database liveness booleans; an authenticated operator
    still gets the full payload from the same URL.
    """
    if not health:
        return {}
    payload: Dict[str, Any] = {
        key: health[key] for key in ("status", "timestamp") if key in health
    }
    database = health.get("database") or {}
    payload["database"] = {
        "connected": bool(database.get("connected")),
        "schema_ok": bool(database.get("schema_ok")),
    }
    return payload


def get_watchdog_status(stale_threshold_seconds: float = 60.0) -> Dict[str, Any]:
    """
    Queries current watchdog status across process boundaries.
    Priority:
    1. Persistent heartbeat file (.autotrader_heartbeat.json)
    2. Django cache (CACHE_KEY_STATE)
    3. In-memory state (_GLOBAL_STATE)
    """
    now = time.time()
    data = read_heartbeat_file()

    if not data:
        try:
            cached = cache.get(CACHE_KEY_STATE)
            if isinstance(cached, dict) and cached.get("source"):
                data = cached
        except Exception as cache_err:
            logger.debug(f"[Watchdog] Cache read note: {cache_err}")

    if not data:
        # Fall back to in-memory state
        data = _GLOBAL_STATE.to_dict()

    last_pulse = data.get("last_pulse_timestamp")
    if last_pulse:
        age = max(0.0, round(now - float(last_pulse), 2))
        data["age_seconds"] = age
        if age <= stale_threshold_seconds:
            data["active"] = data.get("status") not in ("STOPPED", "ERROR")
        elif age <= stale_threshold_seconds * 2.5:
            data["active"] = False
            data["status"] = "STALLED"
        else:
            data["active"] = False
            data["status"] = "DEAD"
    else:
        # No pulse has ever been recorded: there is no liveness evidence.  Keep
        # an explicit error/terminal state, but never report the default seed as
        # a running daemon.
        data["active"] = False
        data["age_seconds"] = None
        if data.get("status") in (
            None,
            "HEALTHY",
            "RUNNING",
            "IDLE",
            "OFFLINE",
        ):
            data["status"] = "OFFLINE"

    return data


class TradingWatchdogThread(threading.Thread):
    """
    In-process watchdog thread that monitors the autotrader worker thread.
    Detects thread hangs, infinite blocking sockets, or deadlock conditions.
    When a hang exceeds `hang_threshold_seconds`, it:
    1. Captures full stack traces of all Python threads using sys._current_frames().
    2. Logs a CRITICAL alert to the logger and records an ERROR in AutomationLog.
    3. Invokes an auto-recovery callback (e.g. database connection reset).
    """

    def __init__(
        self,
        target_thread: Optional[threading.Thread] = None,
        hang_threshold_seconds: float = 90.0,
        check_interval_seconds: float = 10.0,
        recovery_callback=None,
    ):
        super().__init__(name="TradingWatchdogDaemon", daemon=True)
        self.target_thread = target_thread or threading.main_thread()
        self.hang_threshold = max(0.1, hang_threshold_seconds)
        self.check_interval = max(0.05, check_interval_seconds)
        self.recovery_callback = recovery_callback
        self._stop_event = threading.Event()
        self._hang_detected_count = 0
        # One alert per hang episode: the monitor samples every interval, but a
        # sustained freeze must not re-log/re-audit on every pass.
        self._hang_alert_active = False


    def stop(self):
        """Signals watchdog thread to terminate cleanly."""
        self._stop_event.set()

    def _evaluate_hang(self, now: float) -> bool:
        """Sample the worker heartbeat once; alert on entry to a hang episode.

        Returns True while the worker is hung.  The CRITICAL log and the
        AutomationLog row are emitted only on the first sample of an episode;
        recovery keeps running on each sample.
        """

        with _GLOBAL_STATE.lock:
            last_pulse = _GLOBAL_STATE.last_pulse_timestamp
            started_at = _GLOBAL_STATE.started_at

        # Before the first pulse, measure silence from thread start: a worker
        # that never pulses is hung, not healthy.
        age = now - (last_pulse if last_pulse is not None else started_at)

        if age > self.hang_threshold:
            self._hang_detected_count += 1
            alert = not self._hang_alert_active
            self._hang_alert_active = True
            self._handle_hang(age, alert=alert)
            return True

        if self._hang_alert_active:
            self._hang_alert_active = False
            logger.info(
                "[Watchdog] Worker thread '%s' recovered after a hang; "
                "re-arming the hang alert.",
                self.target_thread.name,
            )
        return False

    def run(self):
        logger.info(
            f"[Watchdog] Thread monitor started (Target: {self.target_thread.name}, "
            f"Hang Threshold: {self.hang_threshold}s, Check Interval: {self.check_interval}s)"
        )

        try:
            while not self._stop_event.is_set():
                if self._stop_event.wait(self.check_interval):
                    break

                # If monitored thread exited normally, stop monitoring without false alarm
                if not self.target_thread.is_alive():
                    logger.debug(f"[Watchdog] Target thread '{self.target_thread.name}' finished. Stopping monitor.")
                    break

                self._evaluate_hang(time.time())
        finally:
            try:
                if not connection.in_atomic_block:
                    connection.close_if_unusable_or_obsolete()
            except Exception as db_err:
                logger.debug(f"[Watchdog] Connection cleanup on thread exit note: {db_err}")

        logger.info("[Watchdog] Thread monitor stopped.")


    def _handle_hang(self, silence_duration: float, alert: bool = True):
        """Captures thread frames and triggers diagnostic logging & recovery."""
        if not self.target_thread.is_alive():
            logger.debug(f"[Watchdog] Target thread '{self.target_thread.name}' is no longer alive; skipping hang alert.")
            return

        target_id = self.target_thread.ident
        frames = sys._current_frames()
        frame = frames.get(target_id)

        if frame:
            stack_lines = traceback.format_stack(frame)
            stack_trace = "".join(stack_lines)
        else:
            stack_trace = "Target thread frame not found or thread terminated."

        msg = (
            f"[WATCHDOG DEADLOCK DETECTED] Worker thread '{self.target_thread.name}' (ID: {target_id}) "
            f"has been silent for {silence_duration:.1f}s (Threshold: {self.hang_threshold}s)!\n"
            f"Current Execution Frame:\n{stack_trace}"
        )
        if alert:
            logger.critical(msg)
        else:
            # Still the same hang episode: recovery keeps running, but do not
            # spam the CRITICAL log (and AutomationLog) once per check interval.
            logger.debug(
                "[Watchdog] Worker thread '%s' still hung for %.1fs; "
                "alert already raised for this episode.",
                self.target_thread.name,
                silence_duration,
            )

        # Mark status as STALLED in watchdog state
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE.status = "STALLED"
            _GLOBAL_STATE.last_error = f"Thread hang detected ({silence_duration:.1f}s silent)"
            _GLOBAL_STATE.last_error_time = time.time()

        state_dict = _GLOBAL_STATE.to_dict()
        write_heartbeat_file(state_dict)

        # Log to AutomationLog for UI visibility, once per hang episode.
        if alert:
            try:
                from trading.models import AutomationLog
                AutomationLog.objects.create(
                    action="ERROR",
                    status="ERROR",
                    details=f"[WATCHDOG WARNING] Autotrader thread frozen for {silence_duration:.1f}s. "
                            f"Stack trace sample: {stack_lines[-3:] if frame else 'N/A'}",
                )
            except Exception as log_err:
                logger.debug(f"[Watchdog] Failed to write AutomationLog: {log_err}")
            finally:
                try:
                    if not connection.in_atomic_block:
                        connection.close_if_unusable_or_obsolete()
                except Exception as db_err:
                    logger.debug(f"[Watchdog] Connection cleanup after log note: {db_err}")


        # Execute recovery callback or reset DB connection
        if self.recovery_callback:
            try:
                logger.info("[Watchdog] Invoking registered auto-recovery callback...")
                self.recovery_callback(silence_duration=silence_duration, stack_trace=stack_trace)
            except Exception as rec_err:
                logger.error(f"[Watchdog] Error in recovery callback: {rec_err}")
        else:
            # Default auto-recovery: close stale database connection
            try:
                logger.info("[Watchdog] Executing default auto-recovery: closing unusable DB connections...")
                if not connection.in_atomic_block:
                    connection.close_if_unusable_or_obsolete()
            except Exception as db_err:
                logger.debug(f"[Watchdog] Default recovery DB close note: {db_err}")


_watchdog_instance: Optional[TradingWatchdogThread] = None
_watchdog_lock = threading.Lock()


def get_watchdog(
    hang_threshold_seconds: float = 90.0,
    check_interval_seconds: float = 10.0,
    target_thread: Optional[threading.Thread] = None,
    recovery_callback=None,
) -> TradingWatchdogThread:
    """Returns or creates the singleton background watchdog thread."""
    global _watchdog_instance
    with _watchdog_lock:
        if _watchdog_instance is None or not _watchdog_instance.is_alive():
            _watchdog_instance = TradingWatchdogThread(
                target_thread=target_thread or threading.current_thread(),
                hang_threshold_seconds=hang_threshold_seconds,
                check_interval_seconds=check_interval_seconds,
                recovery_callback=recovery_callback,
            )
        return _watchdog_instance


def stop_watchdog(timeout: float = 2.0) -> None:
    """Stops and joins the global watchdog thread cleanly."""
    global _watchdog_instance
    with _watchdog_lock:
        if _watchdog_instance is not None:
            try:
                _watchdog_instance.stop()
                if _watchdog_instance.is_alive():
                    _watchdog_instance.join(timeout=timeout)
            except Exception as stop_err:
                logger.debug(f"[Watchdog] Thread join note: {stop_err}")
            _watchdog_instance = None


def _v10_history_health() -> Optional[Dict[str, Any]]:
    """Redacted V10.1 decision-history readiness for the health probe (#322).

    The host refuses to plan when the four-fund history is missing, stale or
    unverified, but the probe stayed green.  Report ticker + stale flag only
    (no prices) so a status-code probe can see a blocked strategy.
    """

    try:
        from trading.services.market_calendar import expected_decision_session
        from trading.services.v10_history import (
            HISTORY_TICKERS,
            history_diagnostics,
            stale_tickers,
        )

        expected_day = expected_decision_session()
        diag = history_diagnostics(expected=expected_day)
        stale = stale_tickers(diag, expected=expected_day)
        return {
            "expected_session": expected_day.isoformat(),
            "stale": bool(stale),
            "stale_tickers": stale,
            "tickers": {
                ticker: {
                    "rows": int((diag.get(ticker) or {}).get("rows") or 0),
                    "last": (diag.get(ticker) or {}).get("last"),
                    "expected_present": bool(
                        (diag.get(ticker) or {}).get("expected_present")
                    ),
                    "missing_sessions": int(
                        (diag.get(ticker) or {}).get("missing_sessions") or 0
                    ),
                    "unverified_recent": int(
                        (diag.get(ticker) or {}).get("unverified_recent") or 0
                    ),
                    "stale": ticker in stale,
                }
                for ticker in HISTORY_TICKERS
            },
        }
    except Exception:
        return None


def _v8_panel_health() -> Optional[Dict[str, Any]]:
    """Redacted V8 cross-section readiness for the health probe.

    V8 refuses to plan until the previous completed session is stored for the
    whole universe, but the probe stayed green.  Report the expected/last
    session and the stale flag only (no prices) so a status-code probe can see
    a blocked strategy.
    """

    try:
        from trading.services.market_calendar import expected_decision_session
        from trading.services.v8_panel import panel_last_session

        expected_day = expected_decision_session()
        last = panel_last_session()
        return {
            "expected_session": expected_day.isoformat(),
            "last_session": last.isoformat() if last else None,
            "stale": last is None or last < expected_day,
        }
    except Exception:
        return None


def _autotrader_session_open(settings_obj) -> bool:
    """True when the autotrader's market-hours guard would let a cycle run.

    Mirrors ``run_autotrader``: with ``market_hours_only`` on the daemon sleeps
    outside the configured session (and outside the guarded 23/5 window), so a
    good broker sync legitimately ages past ``stale_after`` over a weekend or
    holiday.  Any failure here keeps the strict gate.
    """

    try:
        if not getattr(settings_obj, "market_hours_only", True):
            return True
        from trading.services.market_calendar import is_market_open

        session_mode = getattr(settings, "TRADING_SESSION_MODE", "regular")
        if is_market_open(session=session_mode):
            return True
        from trading.services.overnight_policy import overnight_window_state

        window = overnight_window_state(settings_obj=settings_obj)
        return window.phase == "entry" or bool(window.maintenance_due)
    except Exception:
        return True


def check_system_health(strict: bool = False) -> Dict[str, Any]:
    """
    Comprehensive system health check for Gunicorn, Render production probes,
    and monitoring dashboards.
    Checks:
    1. Database connectivity & query latency
    2. Watchdog heartbeat & autotrader lifecycle state
    3. Active portfolio status & buying power
    4. Automation engine settings
    """
    start_time = time.perf_counter()
    db_ok = False
    db_error = None
    db_latency_ms = 0.0

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
            row = cursor.fetchone()
            db_ok = bool(row and row[0] == 1)
        db_latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
    except Exception as e:
        # Health endpoints are public; never echo raw driver errors (they can
        # include database hosts and usernames). Keep the full detail server-side.
        logger.error("[HealthCheck] Database connectivity check failed: %s", e)
        db_error = type(e).__name__
        db_latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
    finally:
        try:
            if not connection.in_atomic_block:
                connection.close_if_unusable_or_obsolete()
        except Exception as db_err:
            logger.debug(f"[HealthCheck] Connection cleanup note: {db_err}")

    # Autotrader status from watchdog
    watchdog = get_watchdog_status(stale_threshold_seconds=60.0)

    # Portfolio status
    portfolio_info = None
    settings_info = None
    broker_sync_info = None
    broker_sync_stale = False
    broker_sync_expected_stale = False
    # A reachable database with an un-migrated/corrupt schema still cannot
    # confirm settings or the active portfolio.  That is a degraded probe, not
    # a healthy one, even though ``SELECT 1`` succeeds.
    model_inspection_ok = False
    try:
        from portfolio.models import Portfolio
        from trading.models import SystemSettings

        settings_obj = SystemSettings.get_settings()
        settings_info = {
            "auto_trading_enabled": settings_obj.auto_trading_enabled,
            "strategy": settings_obj.strategy,
            "rapid_fire_enabled": getattr(settings_obj, "rapid_fire_enabled", False),
            "rapid_fire_mode": getattr(settings_obj, "rapid_fire_mode", "hybrid"),
            "rapid_fire_interval_seconds": getattr(settings_obj, "rapid_fire_interval_seconds", 3),
            "execution_mode": settings_obj.execution_mode,
            "execution_interval_minutes": settings_obj.execution_interval_minutes,
            "stop_loss_pct": float(settings_obj.stop_loss_pct),
            "profit_target_pct": float(settings_obj.profit_target_pct),
        }

        port = settings_obj.target_portfolio or Portfolio.objects.filter(is_active=True).first()
        if port:
            portfolio_info = {
                "id": port.id,
                "name": port.name,
                "total_value": float(port.total_value or Decimal("0")),
                "current_cash": float(port.current_cash or Decimal("0")),
                "positions_count": port.positions.filter(quantity__gt=0).count(),
            }
            if settings_info.get("execution_mode") == "broker":
                # A broker-mode daemon refuses to plan when positions/cash
                # were not confirmed.  Liveness alone is not enough: a
                # deployment that has been idle on a stale or partial sync
                # must show as degraded to status-code probes.
                sync_status = str(port.sync_status or "UNKNOWN").upper()
                interval = max(
                    1,
                    int(settings_info.get("execution_interval_minutes") or 15),
                )
                stale_after = max(1800, interval * 60 * 3)
                last_synced = port.last_synced_at
                age = (
                    (timezone.now() - last_synced).total_seconds()
                    if last_synced
                    else None
                )
                fresh = bool(
                    last_synced
                    and age is not None
                    and age <= stale_after
                    and sync_status == "OK"
                )
                broker_sync_stale = not fresh
                # A closed market is not a sync failure: the daemon sleeps
                # outside the session, so the last good sync ages past
                # stale_after every weekend/holiday.  Only a stale sync while
                # the daemon can actually run a cycle is a failure; a failed
                # sync (status != OK) stays one either way.
                session_open = _autotrader_session_open(settings_obj)
                broker_sync_expected_stale = (
                    broker_sync_stale and not session_open and sync_status == "OK"
                )
                broker_sync_info = {
                    "required": True,
                    "fresh": fresh,
                    "status": sync_status,
                    "age_seconds": round(age, 1) if age is not None else None,
                    "stale_after_seconds": stale_after,
                    "session_open": session_open,
                    "stale_expected": broker_sync_expected_stale,
                    "last_attempt_at": (
                        port.last_sync_attempt_at.isoformat()
                        if getattr(port, "last_sync_attempt_at", None)
                        else None
                    ),
                    "last_attempt_ok": getattr(
                        port, "last_sync_attempt_ok", None
                    ),
                    # Public probe: report only that a persisted explanation
                    # exists, never the raw broker/driver text.
                    "error_present": bool(port.broker_sync_error),
                }
        model_inspection_ok = True
    except Exception as model_err:
        # A broken/un-migrated schema must be visible in server logs, not
        # swallowed at debug: it disables every settings/portfolio degraded
        # branch below.
        logger.error(
            "[HealthCheck] Settings/portfolio inspection failed: %s", model_err
        )

    # Per-trade broker settlement failures are process-local.  Three failed
    # cycles in a row means the ledger may no longer match the broker; expose
    # the counter (never the raw error) and degrade status-code probes while
    # automation is enabled.
    trade_sync_info = None
    trade_sync_stale = False
    try:
        from trading.services.trade_sync_status import get_trade_sync_status

        trade_sync_info = get_trade_sync_status()
        trade_sync_stale = int(trade_sync_info["consecutive_failures"]) >= 3
    except Exception:
        trade_sync_info = None

    # Unconfirmed broker cancellations leave a possibly-live order behind while
    # the local book believes it is gone.  Three consecutive unconfirmed
    # cancels while automation is enabled is an operator incident.
    cancel_status_info = None
    cancel_status_stale = False
    try:
        from trading.services.cancel_status import get_cancel_status

        cancel_status_info = get_cancel_status()
        cancel_status_stale = (
            int(cancel_status_info["consecutive_unconfirmed"]) >= 3
        )
    except Exception:
        cancel_status_info = None

    # Set by the read-only `verify_audit_trail` command.  The CLI runs in a
    # different process, so prefer the on-disk sidecar over the per-process
    # LocMem cache (fall back to cache for older deployments/tests).
    audit_chain_info = None
    try:
        status_path = Path(settings.TRADE_AUDIT_LOG_FILE).with_name(
            "audit_chain_status.json"
        )
        if status_path.exists():
            audit_chain_info = json.loads(
                status_path.read_text(encoding="utf-8")
            )
    except Exception:
        audit_chain_info = None
    if audit_chain_info is None:
        audit_chain_info = cache.get("audit_chain_status")
    audit_chain_invalid = bool(
        audit_chain_info and not audit_chain_info.get("valid", True)
    )

    v10_data_info = None
    try:
        from trading.services.engine_v10 import V10Engine

        v10_data_info = V10Engine().latest_provenance()
    except Exception:
        v10_data_info = None

    # #322: the V10.1 host refuses to plan on missing/stale/unverified history.
    # Expose that readiness and degrade while automation is enabled, mirroring
    # the broker_sync / trade_sync / order_cancels gates.
    v10_history_info = _v10_history_health()
    v10_history_stale = bool(v10_history_info and v10_history_info.get("stale"))
    v10_strategy_active = bool(
        settings_info and settings_info.get("strategy") != "v8"
    )

    # V8 refuses to plan until the previous completed session is stored for the
    # whole cross-section.  Expose that readiness and degrade while automation
    # is enabled, mirroring the V10.1 history gate above.
    v8_panel_info = _v8_panel_health()
    v8_panel_stale = bool(v8_panel_info and v8_panel_info.get("stale"))
    v8_strategy_active = bool(
        settings_info and settings_info.get("strategy") == "v8"
    )

    # Determine overall status
    if not db_ok:
        overall_status = "unhealthy"
    elif not model_inspection_ok:
        # Connected but the ORM cannot read settings/portfolios: never claim
        # healthy when the safety-critical state is unknown.
        overall_status = "degraded"
    elif watchdog.get("status") in ("STALLED", "DEAD") and settings_info and settings_info.get("auto_trading_enabled"):
        overall_status = "degraded"
    elif not watchdog.get("active") and settings_info and settings_info.get("auto_trading_enabled"):
        overall_status = "degraded"
    elif (
        broker_sync_stale
        and not broker_sync_expected_stale
        and settings_info
        and settings_info.get("auto_trading_enabled")
    ):
        overall_status = "degraded"
    elif trade_sync_stale and settings_info and settings_info.get("auto_trading_enabled"):
        overall_status = "degraded"
    elif cancel_status_stale and settings_info and settings_info.get("auto_trading_enabled"):
        overall_status = "degraded"
    elif audit_chain_invalid:
        overall_status = "degraded"
    elif (
        v10_history_stale
        and v10_strategy_active
        and settings_info
        and settings_info.get("auto_trading_enabled")
    ):
        overall_status = "degraded"
    elif (
        v8_panel_stale
        and v8_strategy_active
        and settings_info
        and settings_info.get("auto_trading_enabled")
    ):
        overall_status = "degraded"
    else:
        overall_status = "healthy"

    # A dead/stalled autotrader while auto-trading is enabled is a production
    # incident, not a 200 with a note: status-code-only probes must see it.
    # ``strict`` remains accepted for API compatibility.
    if overall_status != "healthy":
        http_status = 503
    else:
        http_status = 200

    # Expose the audit logger's degraded-lock counter so operators can see a
    # silent loss of cross-process hash-chain exclusivity.
    try:
        from trading.services.audit_logger import get_audit_lock_degraded_count

        audit_lock_degraded = get_audit_lock_degraded_count()
    except Exception:
        audit_lock_degraded = None

    # Health probes are public: expose liveness only, never account values,
    # execution settings, process identity, or raw driver/exception text.
    return {
        "status": overall_status,
        "http_status": http_status,
        "timestamp": timezone.now().isoformat(),
        "database": {
            "connected": db_ok,
            "schema_ok": model_inspection_ok,
            "vendor": connection.vendor,
            "latency_ms": db_latency_ms,
            "error": db_error,
            "persistent": (
                connection.vendor != "sqlite"
                or str(connection.settings_dict.get("NAME", "")).startswith("/var/data")
            ),
        },
        "autotrader": public_watchdog_status(watchdog),
        "broker_sync": broker_sync_info,
        "trade_sync": trade_sync_info,
        "order_cancels": cancel_status_info,
        "v10_data": v10_data_info,
        "v10_history": v10_history_info,
        "v8_panel": v8_panel_info,
        "audit_chain": (
            {
                key: audit_chain_info.get(key)
                for key in (
                    "valid",
                    "total_records",
                    "corrupted_records_count",
                    "head_seq",
                    "checked_at",
                )
            }
            if audit_chain_info
            else None
        ),
        "audit_lock_degraded": audit_lock_degraded,
        "portfolio": (
            {"positions_count": portfolio_info["positions_count"]}
            if portfolio_info
            else None
        ),
    }
