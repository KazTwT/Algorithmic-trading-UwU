import os
import sys
import time
import logging
import threading
import urllib.request
from datetime import timedelta
from typing import Optional
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections
from django.core.cache import cache
from django.conf import settings
from django.utils import timezone
from trading.services.autotrader import AutoTraderService
from trading.models import SystemSettings, AutomationLog
from trading.services.market_calendar import is_market_open, get_market_session_info
from trading.services.watchdog import (
    pulse_heartbeat,
    record_watchdog_error,
    record_watchdog_stop,
)

logger = logging.getLogger(__name__)

def configured_session_mode() -> str:
    """The session window the daemon and the service both honour."""

    return str(getattr(settings, "TRADING_SESSION_MODE", "regular") or "regular")


# The watchdog reports STALLED after 60s without a pulse and DEAD after 150s, so
# every supervisor sleep has to keep pulsing.  A daemon that is merely waiting
# for the open is healthy, and must not be reported as dead.
_HEARTBEAT_SLEEP_CHUNK = 20.0


def sleep_with_heartbeat(
    seconds: float,
    stage: str,
    note: str = "",
    mode: str = "rapid_fire",
) -> None:
    """Sleep in chunks, pulsing the watchdog so a waiting daemon stays HEALTHY."""

    remaining = float(seconds)
    while remaining > 0:
        pulse_heartbeat(
            source="run_autotrader",
            mode=mode,
            stage=stage,
            status="HEALTHY",
            details={"note": note} if note else None,
        )
        chunk = min(_HEARTBEAT_SLEEP_CHUNK, remaining)
        time.sleep(chunk)
        remaining -= chunk


_KEEP_ALIVE_THREAD: Optional[threading.Thread] = None
_KEEP_ALIVE_STOP_EVENT = threading.Event()
_KEEP_ALIVE_LOCK = threading.Lock()


def start_render_keep_alive(port: int = 8000, interval_seconds: int = 240):
    """
    Autonomous self-ping background thread for Render deployments.
    Periodically sends an HTTP GET request to localhost and RENDER_EXTERNAL_URL
    so Render never idles or puts the container to sleep when the user's browser tab is closed.
    Deduplicated via thread lock.
    """
    global _KEEP_ALIVE_THREAD
    with _KEEP_ALIVE_LOCK:
        if _KEEP_ALIVE_THREAD is not None and _KEEP_ALIVE_THREAD.is_alive():
            return _KEEP_ALIVE_THREAD

        _KEEP_ALIVE_STOP_EVENT.clear()

        def _pinger():
            # Initial sleep in increments so stop_event can terminate quickly
            for _ in range(30):
                if _KEEP_ALIVE_STOP_EVENT.is_set():
                    return
                time.sleep(0.5)

            while not _KEEP_ALIVE_STOP_EVENT.is_set():
                try:
                    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
                    # /api/ping/ is DB-free on purpose: a keep-alive that runs a
                    # SELECT 1 every 240s keeps a scale-to-zero Postgres awake
                    # around the clock and burns its monthly compute allowance.
                    targets = [f"http://127.0.0.1:{port}/api/ping/"]
                    if render_url:
                        targets.append(f"{render_url}/api/ping/")
                    for url in targets:
                        try:
                            req = urllib.request.Request(url, headers={"User-Agent": "AutoTrader24_7KeepAlive/1.0"})
                            with urllib.request.urlopen(req, timeout=10) as resp:
                                pass
                        except Exception as ping_err:
                            logger.debug(f"[KeepAlive] Target ping attempt note: {ping_err}")
                except Exception as e:
                    logger.debug(f"[KeepAlive] Ping note: {e}")

                if _KEEP_ALIVE_STOP_EVENT.wait(interval_seconds):
                    break

        t = threading.Thread(target=_pinger, daemon=True, name="RenderKeepAliveThread")
        t.start()
        _KEEP_ALIVE_THREAD = t
        logger.info("[AutoTrader KeepAlive] 24/7 Keep-alive background pinger started.")
        return t


def stop_render_keep_alive(timeout: float = 2.0):
    """Signals and stops the keep-alive background thread."""
    global _KEEP_ALIVE_THREAD
    with _KEEP_ALIVE_LOCK:
        _KEEP_ALIVE_STOP_EVENT.set()
        if _KEEP_ALIVE_THREAD is not None and _KEEP_ALIVE_THREAD.is_alive():
            _KEEP_ALIVE_THREAD.join(timeout=timeout)
        _KEEP_ALIVE_THREAD = None


class SingleInstanceLock:
    """
    OS-level exclusive file lock ensuring strictly one autotrader daemon runs across processes.
    Uses msvcrt on Windows and fcntl on Unix.
    Releases automatically upon process exit or crash, preventing lock starvation.
    """
    def __init__(self, lockfile_path: Optional[str] = None):
        if not lockfile_path:
            # Scope the daemon lock to the database being traded (and honour
            # QUANTTRADER_LOCK_NAMESPACE), so two independent databases on one
            # host can each run their own autotrader.
            from trading.services.process_lock import _lock_path

            lockfile_path = str(_lock_path("autotrader-single-instance"))
        self.lockfile_path = lockfile_path
        self.fp = None
        self.is_locked = False

    def acquire(self) -> bool:
        try:
            # The shared lock directory is created lazily by whoever locks
            # first.  A fresh container may reach the daemon before any other
            # lock exists, and open() then fails with ENOENT — which used to be
            # reported as "another daemon is running" forever.
            os.makedirs(os.path.dirname(self.lockfile_path), exist_ok=True)
            self.fp = open(self.lockfile_path, "a+")
            self.fp.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.is_locked = True
            self.fp.seek(0)
            self.fp.truncate()
            self.fp.write(f"PID: {os.getpid()}\nStarted: {time.time()}\n")
            self.fp.flush()
            return True
        except (IOError, OSError) as lock_err:
            logger.debug(f"[SingleInstanceLock] Failed to acquire lock on {self.lockfile_path}: {lock_err}")
            if self.fp:
                try:
                    self.fp.close()
                except Exception as close_err:
                    logger.debug(f"[SingleInstanceLock] Failed closing fp on failed acquire: {close_err}")
                self.fp = None
            self.is_locked = False
            return False

    def release(self):
        if self.is_locked and self.fp:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fp.seek(0)
                    msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fp.fileno(), fcntl.LOCK_UN)
            except Exception as unl_err:
                logger.debug(f"[SingleInstanceLock] Unlock note: {unl_err}")
            try:
                self.fp.close()
            except Exception as close_err:
                logger.debug(f"[SingleInstanceLock] Close note: {close_err}")
            self.fp = None
            self.is_locked = False
            # Never unlink the lock file: on POSIX a restart could lock the
            # unlinked inode while a third process creates and locks a fresh
            # file, producing two daemons.  The OS releases the lock on close.

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError("Another autotrader daemon is already running.")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


def prune_old_automation_logs(max_days: int = 7, max_records: int = 2000) -> int:
    """Delegate to the noise-aware AutomationLog retention policy.

    The old age+global-cap pruner deleted real order/risk history when
    per-minute BROKER_SYNC rows exceeded the cap.  Args are kept for the
    existing CLI flag but the model policy owns the bounds.
    """
    try:
        from trading.services.db_concurrency import retry_on_db_lock

        @retry_on_db_lock(max_retries=3, initial_delay=0.1)
        def _prune():
            return AutomationLog.prune()

        return _prune()
    except Exception as e:
        logger.debug(f"[AutoTrader Pruner] Log pruning note: {e}")
        return 0


class Command(BaseCommand):
    help = "Run the automated quantitative trading daemon with watchdog monitoring and auto-recovery supervisor."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Run a single automation cycle immediately and exit.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Force cycle execution even if interval has not elapsed or auto-trading is toggled off.",
        )
        parser.add_argument(
            "--rapid-fire",
            action="store_true",
            help="Enable Rapid-Fire continuous execution loop for real-time risk reactions.",
        )
        parser.add_argument(
            "--interval",
            type=float,
            default=None,
            help="Rapid-fire polling interval in seconds (default: settings.rapid_fire_interval_seconds or 3.0).",
        )
        parser.add_argument(
            "--stream-mode",
            type=str,
            choices=["hybrid", "polling", "websocket"],
            default="hybrid",
            help="Streaming mode for market data ingestion (hybrid, polling, or websocket).",
        )
        parser.add_argument(
            "--max-iterations",
            type=int,
            default=None,
            help="Maximum loop iterations before exiting (useful for testing or scheduled runs).",
        )
        parser.add_argument(
            "--standalone",
            action="store_true",
            help="Run autotrader standalone without launching secondary Gunicorn web bindings.",
        )
        parser.add_argument(
            "--ignore-market-hours",
            action="store_true",
            help="Bypass NYSE regular trading hours gatekeeper (useful for testing or paper mode).",
        )
        parser.add_argument(
            "--prune-logs",
            action="store_true",
            help="Immediately prune old automation logs to bound database size.",
        )

    def handle(self, *args, **options):
        # 1. Acquire OS-Level Exclusive Singleton Lock
        lock = SingleInstanceLock()
        if not lock.acquire():
            owner = self._lock_owner(lock)
            self.stderr.write(
                self.style.ERROR(
                    "[AutoTrader Singleton Lock] Another autotrader daemon is already running. "
                    "Exclusive OS file lock held. Exiting duplicate process."
                )
            )
            self.stderr.write(
                f"[AutoTrader Lock] path={lock.lockfile_path} owner={owner or '<unknown>'}"
            )
            if self._lock_is_stale():
                # The lock outlived its daemon (a forked worker or a wedged
                # supervisor kept the file description open).  Nothing is
                # pulsing, so no order path is active: start on a fresh inode
                # rather than refusing to trade until the next container.
                self.stderr.write(
                    "[AutoTrader Lock] owner has not pulsed recently; reclaiming "
                    "the stale lock."
                )
                try:
                    os.unlink(lock.lockfile_path)
                except OSError as unlink_err:
                    self.stderr.write(f"[AutoTrader Lock] unlink note: {unlink_err}")
                lock = SingleInstanceLock()
                if lock.acquire():
                    self.stderr.write("[AutoTrader Lock] stale lock reclaimed.")
                else:
                    self.stderr.write(
                        "[AutoTrader Lock] reclaim failed; another live process "
                        "still holds it."
                    )
                    sys.exit(1)
            else:
                sys.exit(1)

        try:
            self._execute_supervised(*args, **options)
        finally:
            lock.release()

    def _guard_market_hours_override(self, options, settings_obj):
        """Require an explicit, audited override for the market-hours gate."""

        if not getattr(settings_obj, "market_hours_only", True):
            return
        ignore_flag = bool(options.get("ignore_market_hours"))
        force = bool(options.get("force"))
        if not (ignore_flag or force):
            return
        if ignore_flag and not force:
            raise CommandError(
                "Refusing --ignore-market-hours while market_hours_only is "
                "enabled: use --force for an explicit, audited override or "
                "turn off the setting first."
            )
        # --force alone also bypasses the gate in the cycle loop; record it so
        # the safety override is never silent either way.
        try:
            flags = "--force" + (
                " --ignore-market-hours" if ignore_flag else ""
            )
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="WARNING",
                details=(
                    f"[MarketGatekeeper] Explicit {flags} override started "
                    "while market_hours_only=True."
                ),
            )
        except Exception as audit_err:
            logger.warning(
                "[MarketGatekeeper] Could not record the market-hours override: %s",
                audit_err,
            )

    def _pending_migrations(self):
        """Return the unapplied migration plan for the current database."""

        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        return executor.migration_plan(executor.loader.graph.leaf_nodes())

    def _ensure_schema(self):
        """Apply migrations when the database is empty or behind.

        A row that predates a migration (the live DB had seven pending after
        the V10.1 cutover) makes every cycle fail with an OperationalError.
        The daemon is started as a supervisor, so it must self-heal the schema
        instead of assuming an external build step ran.
        """
        try:
            tables = connection.introspection.table_names()
            pending = self._pending_migrations()
            if "trading_systemsettings" in tables and not pending:
                return
            from django.core.management import call_command

            if pending:
                self.stdout.write(
                    self.style.NOTICE(
                        f"[Boot] {len(pending)} pending migration(s) detected. Applying..."
                    )
                )
            else:
                self.stdout.write(
                    self.style.NOTICE("[Boot] Empty schema detected. Applying migrations...")
                )
            call_command("migrate", interactive=False, verbosity=1)
        except Exception as exc:
            logger.warning(f"[Boot] Schema check/migration note: {exc}")

    @staticmethod
    def _lock_owner(lock) -> str:
        """Describe the process recorded in the lock file (never raises)."""
        try:
            with open(lock.lockfile_path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read(300).replace("\n", " | ").strip()
        except OSError as exc:
            return f"<unreadable: {exc}>"
        pid = None
        started = None
        for part in text.split("|"):
            part = part.strip()
            if part.startswith("PID:"):
                try:
                    pid = int(part.split(":", 1)[1].strip())
                except ValueError:
                    pid = None
            elif part.startswith("Started:"):
                try:
                    started = float(part.split(":", 1)[1].strip())
                except ValueError:
                    started = None
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                alive = True
            except (OSError, ProcessLookupError):
                alive = False
        age = f"{time.time() - started:.0f}s" if started else "?"
        return f"pid={pid} alive={alive} started={age} raw={text}"

    @staticmethod
    def _lock_is_stale(max_age_seconds: float = 600.0) -> bool:
        """True only when no daemon is pulsing and the owner is gone or old."""
        try:
            from trading.services.watchdog import check_system_health

            health = check_system_health()
            auto = (health or {}).get("autotrader") or {}
            if auto.get("active"):
                return False
            pulse = auto.get("last_pulse_timestamp")
            if pulse:
                from django.utils.dateparse import parse_datetime

                parsed = parse_datetime(pulse)
                if parsed is not None:
                    age = (timezone.now() - parsed).total_seconds()
                    if age < max_age_seconds:
                        return False
        except Exception:
            # Health is best-effort; fall through to the conservative answer.
            return False
        return True

    def _execute_supervised(self, *args, **options):
        # Reclaim lock files left by old checkouts/test namespaces; held locks
        # are skipped by the non-blocking acquire inside.
        try:
            from trading.services.process_lock import cleanup_stale_lock_files

            cleanup_stale_lock_files()
        except Exception:
            pass
        self.stdout.write(self.style.SUCCESS("Starting QuantTrader Automation Engine & Watchdog Supervisor..."))
        # Pulse before any slow startup work so /health/ reports progress (and a
        # genuine hang shows the exact stage) instead of falling back to "init".
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_start")

        # Make this command self-sufficient as a Render start command: apply
        # migrations only when the schema is missing, so repeated deploys and a
        # concurrently running web process do not race on every boot.
        self._ensure_schema()
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_schema")

        # Prune old logs on startup to ensure database file size stays bounded
        pruned = prune_old_automation_logs()
        if pruned > 0:
            self.stdout.write(self.style.NOTICE(f"[Log Pruner] Pruned {pruned} old automation log records."))
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_prune")

        # Remove legacy "BUY 0 shares" ledger rows so the trade lists stay clean.
        # New zero/negative orders are already rejected by OrderRouter.route_order.
        try:
            from portfolio.models import Trade
            legacy_zero_qty = Trade.objects.filter(quantity__lte=0).count()
            if legacy_zero_qty:
                Trade.objects.filter(quantity__lte=0).delete()
                self.stdout.write(
                    self.style.NOTICE(
                        f"[Ledger Cleanup] Removed {legacy_zero_qty} zero/negative-quantity trades."
                    )
                )
        except Exception as zero_err:
            logger.debug(f"[AutoTrader Startup] Zero-quantity cleanup note: {zero_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_ledger")

        if options.get("prune_logs"):
            return

        # Ensure connected broker portfolio is locked as target before starting
        try:
            from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing
            restored_p = restore_connected_portfolio_if_missing()
            if restored_p:
                self.stdout.write(self.style.SUCCESS(f"[AutoTrader Startup] Locked target portfolio to broker: {restored_p.name}"))
        except Exception as r_err:
            logger.debug(f"[AutoTrader Startup] Portfolio restore note: {r_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_restore")

        # Seed the SPY benchmark so the regime engine never has to guess a market
        try:
            from trading.services.market_regime import ensure_benchmark_history
            spy_bars = ensure_benchmark_history()
            logger.info(f"[AutoTrader Startup] SPY benchmark bars available: {spy_bars}")
        except Exception as bench_err:
            logger.warning(f"[AutoTrader Startup] SPY benchmark seed note: {bench_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_benchmark")

        # Keep the four V10.1 funds current.  The strategy cannot decide until
        # the previous completed session is stored; a boot after a weekend or
        # a data outage must fetch it before the first cycle instead of
        # silently skipping every RapidFire iteration.
        try:
            from trading.services.v10_history import (
                refresh_v10_history_if_stale,
                start_v10_history_refresh_thread,
            )

            history_boot = refresh_v10_history_if_stale()
            if history_boot.get("attempted"):
                logger.info(
                    "[AutoTrader Startup] V10.1 history sync: missing=%s fetched=%s",
                    history_boot.get("missing"),
                    history_boot.get("fetched"),
                )
            start_v10_history_refresh_thread()
        except Exception as hist_err:
            logger.warning(f"[AutoTrader Startup] V10.1 history sync note: {hist_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_v10_history")

        # Keep the V8 cross-section current.  V8 refuses to decide until the
        # previous completed session is stored for the whole universe, so a
        # boot after a weekend or a data outage has to fetch the missing tail
        # before the first cycle instead of silently skipping every iteration.
        try:
            from trading.services.v8_panel import (
                refresh_v8_panel_if_stale,
                start_v8_panel_refresh_thread,
            )

            panel_boot = refresh_v8_panel_if_stale()
            if panel_boot.get("attempted"):
                logger.info(
                    "[AutoTrader Startup] V8 panel sync: updated=%s written=%s failed=%s",
                    panel_boot.get("updated"),
                    panel_boot.get("written"),
                    len(panel_boot.get("failed") or []),
                )
            start_v8_panel_refresh_thread()
        except Exception as panel_err:
            logger.warning(f"[AutoTrader Startup] V8 panel sync note: {panel_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_v8_panel")

        # Keep the staged research CSV panel current.  The V8 backtests read
        # data/stage_a and data/tsmom, which are a snapshot cut on 2025-12-30;
        # the worker appends the missing tail from Yahoo on each file's own
        # adjusted scale.  Nothing in the live loop depends on it, so it runs
        # in the background only, and a deployment without the CSVs is a no-op.
        try:
            from trading.services.research_panel import (
                start_research_panel_refresh_thread,
            )

            start_research_panel_refresh_thread()
        except Exception as research_err:
            logger.warning(
                "[AutoTrader Startup] Research panel sync note: %s", research_err
            )
        pulse_heartbeat(
            source="run_autotrader", mode="rapid_fire", stage="boot_research_panel"
        )

        # Fill the desk hero's equity curve from the broker's own history.  The
        # chart reads EquitySnapshot, which nothing wrote before auto-trading
        # was switched on; the connected account already has real values on
        # record.  Runs once: a portfolio with two dated snapshots is skipped.
        try:
            from trading.services.equity_backfill import backfill_equity_if_empty

            equity_boot = backfill_equity_if_empty()
            if equity_boot.get("written"):
                logger.info(
                    "[AutoTrader Startup] Equity backfill: %s points from %s",
                    equity_boot.get("written"),
                    equity_boot.get("source"),
                )
        except Exception as equity_err:
            logger.warning(
                "[AutoTrader Startup] Equity backfill note: %s", equity_err
            )
        pulse_heartbeat(
            source="run_autotrader", mode="rapid_fire", stage="boot_equity_backfill"
        )

        # Nightly logical database dump on the persistent disk.  The worker
        # checks once an hour and only writes when the newest backup is older
        # than a day, so a restart never re-dumps and a long outage still
        # catches up on the first tick.
        try:
            from trading.services.backup import start_backup_thread

            start_backup_thread()
        except Exception as backup_err:
            logger.warning(f"[AutoTrader Startup] DB backup worker note: {backup_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_backup")

        # The retired S&P 500 scanner universe is intentionally not seeded or
        # hydrated here: V10.1 only ever reads QQQ/TQQQ/QLD/BIL and V8 reads its
        # own staged panel (``seed_v8_universe``), so materialising 500 stale
        # scanner rows made every boot fetch hundreds of irrelevant histories.

        # Start 24/7 background keep-alive pinger so Render container never sleeps with tab closed
        try:
            port = int(os.environ.get("PORT", "8000"))
            start_render_keep_alive(port=port, interval_seconds=240)
        except Exception as ka_err:
            logger.debug(f"[AutoTrader Startup] Keep-alive start note: {ka_err}")
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_keepalive")

        service = AutoTraderService()
        is_rapid_fire = options["rapid_fire"] or bool(getattr(service.settings, "rapid_fire_enabled", False))
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_service")

        # An explicit --ignore-market-hours on top of the configured safety
        # gate must be deliberate and auditable: refuse the silent combination,
        # accept it only with --force, and record the override.
        self._guard_market_hours_override(options, service.settings)

        # Check NYSE Market Hours
        market_open = is_market_open(session=configured_session_mode())
        ignore_hours = options.get("ignore_market_hours") or options.get("force") or not getattr(service.settings, "market_hours_only", True)
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="boot_market")

        # Single-run execution
        if options["once"]:
            # Cancel a leftover night order even when this invocation exits on
            # the market-hours gate or runs the rapid-fire risk loop.
            maintenance_error = None
            maintenance_result = {"cancelled": 0, "failed": 0}
            try:
                maintenance_result = service.maintain_overnight_window() or {}
            except Exception as overnight_err:
                maintenance_error = str(overnight_err)
                logger.error(f"[Overnight] maintenance failed: {overnight_err}")

            if (
                not market_open
                and not ignore_hours
                and not service.overnight_window_active()
                and not service.overnight_maintenance_due()
            ):
                self.stdout.write(
                    self.style.WARNING(
                        "[MarketGatekeeper] US Equity Market is currently CLOSED outside regular trading hours (9:30 AM - 4:00 PM ET). "
                        "Use --force or --ignore-market-hours to override."
                    )
                )
                return

            if service.overnight_window_active():
                # The guarded window takes precedence over --ignore-hours and
                # rapid fire: no market-order path may run at 20:00-20:30 ET.
                self.stdout.write("Executing single guarded overnight cycle...")
                res = service.run_cycle(force=options["force"])
                self.stdout.write(self.style.SUCCESS(f"Overnight Cycle Result: {res}"))
            elif service.overnight_maintenance_due() and not market_open:
                failed = int(maintenance_result.get("failed", 0) or 0)
                if maintenance_error or failed:
                    detail = (
                        maintenance_error
                        if maintenance_error
                        else f"{failed} night order(s) could not be cancelled"
                    )
                    message = (
                        "20:30 ET overnight cutoff FAILED: "
                        f"{detail}; night orders may still be open."
                    )
                    self.stdout.write(self.style.ERROR(message))
                    raise CommandError(message)
                else:
                    cancelled = int(
                        maintenance_result.get("cancelled", 0) or 0
                    )
                    self.stdout.write(
                        self.style.SUCCESS(
                            "20:30 ET overnight cutoff: "
                            + (
                                f"{cancelled} night order(s) cancelled"
                                if cancelled
                                else "no night orders remained open"
                            )
                            + "; V10.1 re-armed for 09:30."
                        )
                    )
            elif is_rapid_fire:
                self.stdout.write("Executing single Rapid-Fire risk cycle...")
                res = service.run_rapid_fire_cycle()
                self.stdout.write(self.style.SUCCESS(f"Rapid-Fire Cycle Result: {res}"))
            else:
                self.stdout.write("Executing single macro automation cycle...")
                res = service.run_cycle(force=options["force"])
                self.stdout.write(self.style.SUCCESS(f"Macro Cycle Result: {res}"))
            record_watchdog_stop(reason="single_cycle_completed")
            stop_render_keep_alive(timeout=1.0)
            return

        is_bounded_run = bool(options.get("max_iterations"))

        # Rapid-Fire Daemon with Supervised Auto-Recovery
        if is_rapid_fire:
            interval = options["interval"] or float(getattr(service.settings, "rapid_fire_interval_seconds", 3)) or 3.0
            stream_mode = options["stream_mode"] or getattr(service.settings, "rapid_fire_mode", "hybrid")
            self.stdout.write(
                self.style.SUCCESS(
                    f"[Rapid-Fire Engine Active] Running continuous loop every {interval}s (Mode: {stream_mode.upper()})..."
                )
            )

            def cycle_feedback(result):
                exits = result.get("executed_exits", [])
                if exits:
                    self.stdout.write(
                        self.style.WARNING(
                            f"[Rapid-Fire Action] Liquidated {len(exits)} positions: {', '.join([x['ticker'] for x in exits])}"
                        )
                    )

            # Outer supervisor loop guarantees daemon auto-recovery if any unhandled error escapes
            consecutive_crashes = 0
            max_backoff = 30.0

            while True:
                try:
                    maintenance_result = service.maintain_overnight_window() or {}
                    failed = int(maintenance_result.get("failed", 0) or 0)
                    if failed:
                        logger.error(
                            "[Overnight] cutoff left %s night order(s) open; "
                            "manual intervention may be required",
                            failed,
                        )
                except Exception as overnight_err:
                    logger.error(f"[Overnight] maintenance failed: {overnight_err}")

                # Guarded 23/5 window: never let the rapid-fire market-order
                # engine run while the regular session is closed.  The guarded
                # path is limit-only and bounded by the last verified RTH close.
                # It takes precedence even when the operator passed
                # --ignore-market-hours.
                if service.overnight_window_active():
                    try:
                        res = service.run_cycle()
                        self.stdout.write(
                            self.style.SUCCESS(f"[Overnight] Guarded cycle: {res}")
                        )
                    except Exception as overnight_cycle_err:
                        logger.warning(
                            "[Overnight] guarded cycle failed: %s",
                            overnight_cycle_err,
                        )
                    sleep_with_heartbeat(
                        30.0,
                        "overnight_window_sleep",
                        "Guarded 23/5 window; sleeping 30s",
                    )
                    continue

                # 20:30-21:00 ET is a cleanup window, not a trading window.
                # This also applies when --ignore-market-hours is set.
                if service.overnight_maintenance_due() and not is_market_open(
                    session=configured_session_mode()
                ):
                    sleep_with_heartbeat(
                        30.0,
                        "overnight_maintenance_sleep",
                        "20:30-21:00 ET cleanup window; sleeping 30s",
                    )
                    continue

                # Market hours enforcement in continuous loop.  The guarded
                # 23/5 window is the only exception: the daemon must be awake to
                # submit/cancel night orders at 20:00-20:30 ET.
                if (
                    not is_market_open(session=configured_session_mode())
                    and not ignore_hours
                    and not service.overnight_window_active()
                ):
                    self.stdout.write(
                        self.style.WARNING(
                            "[MarketGatekeeper] US Equity session is closed. Sleeping 60s until next check..."
                        )
                    )
                    sleep_with_heartbeat(
                        60.0,
                        "market_closed_sleep",
                        "Market closed; sleeping 60s",
                    )
                    continue

                try:
                    res = service.run_rapid_fire(
                        poll_interval=interval,
                        max_iterations=options["max_iterations"],
                        stream_mode=stream_mode,
                        on_cycle_callback=cycle_feedback,
                    )
                    self.stdout.write(self.style.SUCCESS(f"Rapid-Fire Engine cycle run finished: {res}"))
                    if is_bounded_run:
                        break

                    # If infinite run returned normally, restart after a brief pause
                    self.stdout.write(self.style.WARNING("[Supervisor] Rapid-Fire engine returned. Re-initializing in 2s..."))
                    time.sleep(2.0)
                    consecutive_crashes = 0
                    service = AutoTraderService()

                except KeyboardInterrupt:
                    self.stdout.write(self.style.WARNING("QuantTrader Rapid-Fire Engine stopped by user."))
                    record_watchdog_stop(reason="user_keyboard_interrupt")
                    break

                except Exception as fatal_e:
                    consecutive_crashes += 1
                    backoff = min(2.0 ** consecutive_crashes, max_backoff)
                    logger.critical(
                        f"[Supervisor] Critical failure in autotrader daemon (failure #{consecutive_crashes}): {fatal_e}. "
                        f"Auto-restarting in {backoff:.1f}s...",
                        exc_info=True,
                    )
                    self.stdout.write(
                        self.style.ERROR(
                            f"[Supervisor] Crash #{consecutive_crashes}: {fatal_e}. Auto-recovering in {backoff:.1f}s..."
                        )
                    )

                    # Log incident to AutomationLog for audit trail & UI visibility
                    try:
                        AutomationLog.objects.create(
                            action="ERROR",
                            status="ERROR",
                            details=f"[SUPERVISOR AUTO-RECOVERY] Autotrader crashed with unhandled exception: {fatal_e}. "
                                    f"Restarting engine in {backoff:.1f}s (Attempt #{consecutive_crashes}).",
                        )
                    except Exception as log_err:
                        logger.debug(f"[Supervisor] Failed logging crash incident: {log_err}")

                    # Cleanse database connection pool
                    try:
                        connection.close()
                    except Exception as conn_err:
                        logger.debug(f"[Supervisor] Connection close on crash note: {conn_err}")

                    if is_bounded_run:
                        raise fatal_e

                    time.sleep(backoff)
                    # Re-instantiate service to clear any corrupted state
                    try:
                        service = AutoTraderService()
                    except Exception as reinit_err:
                        logger.error(f"[Supervisor] Re-initialization error: {reinit_err}")
            return

        # Traditional 30s Polling Daemon (Checking 15m Macro Interval) with Supervisor
        self.stdout.write(
            self.style.SUCCESS(
                f"Auto-Trader daemon active. Checking every 30 seconds (execution interval: {service.settings.execution_interval_minutes}m)..."
            )
        )

        consecutive_polling_crashes = 0
        iteration = 0

        while True:
            iteration += 1
            if options["max_iterations"] and iteration > options["max_iterations"]:
                record_watchdog_stop(reason="max_iterations_reached")
                stop_render_keep_alive(timeout=1.0)
                break

            # 23/5 maintenance must run even when the regular session gate is
            # closed, so a night order is cancelled at the 20:30 cutoff.
            try:
                maintenance_result = service.maintain_overnight_window() or {}
                failed = int(maintenance_result.get("failed", 0) or 0)
                if failed:
                    logger.error(
                        "[Overnight] cutoff left %s night order(s) open; "
                        "manual intervention may be required",
                        failed,
                    )
            except Exception as overnight_err:
                logger.error(f"[Overnight] maintenance failed: {overnight_err}")

            # Market hours enforcement in polling loop
            if (
                not is_market_open(session=configured_session_mode())
                and not ignore_hours
                and not service.overnight_window_active()
            ):
                self.stdout.write(
                    self.style.WARNING(
                        "[MarketGatekeeper] US Equity Market is closed. Sleeping 60s until next check..."
                    )
                )
                sleep_with_heartbeat(
                    60.0,
                    "market_closed_sleep",
                    "Market closed; sleeping 60s",
                    mode="macro_polling",
                )
                continue

            try:
                pulse_heartbeat(
                    source="run_autotrader",
                    mode="macro_polling",
                    loop_count=iteration,
                    stage="macro_polling_cycle",
                    status="HEALTHY",
                )

                # Periodic log rotation every 50 iterations
                if iteration % 50 == 0:
                    prune_old_automation_logs()

                # Recycle stale or obsolete database connections
                connection.close_if_unusable_or_obsolete()

                # Reload settings in case user toggled or changed interval in UI
                service.settings = SystemSettings.get_settings()
                if service.settings.auto_trading_enabled:
                    # High-Frequency Trigger: Evaluate open pending orders on every tick
                    try:
                        filled = service.sync_and_evaluate_pending_orders()
                        if filled:
                            self.stdout.write(
                                self.style.SUCCESS(
                                    f"[Order Execution] Triggered & filled {len(filled)} pending orders: "
                                    f"{', '.join([f'{t.order_type} {t.trade_type} {t.stock.ticker}' for t in filled])}"
                                )
                            )
                    except Exception as pend_err:
                        logger.debug(f"[AutoTrader Polling] Pending order check note: {pend_err}")

                    if service.should_run():
                        self.stdout.write(self.style.NOTICE("Automation interval reached. Executing cycle..."))
                        res = service.run_cycle()
                        self.stdout.write(self.style.SUCCESS(f"Cycle completed: {res}"))

                consecutive_polling_crashes = 0
                try:
                    connections.close_all()
                except Exception:
                    pass
                time.sleep(30)

            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("QuantTrader Automation Engine stopped by user."))
                record_watchdog_stop(reason="user_keyboard_interrupt")
                stop_render_keep_alive(timeout=1.0)
                break

            except Exception as e:
                consecutive_polling_crashes += 1
                backoff = min(5.0 * consecutive_polling_crashes, 30.0)
                record_watchdog_error(error=str(e), loop_count=iteration)
                logger.error(
                    f"Error during autotrader polling cycle (failure #{consecutive_polling_crashes}): {e}",
                    exc_info=True,
                )
                self.stdout.write(self.style.ERROR(f"Error in cycle (auto-recovering in {backoff:.1f}s): {e}"))

                try:
                    connections.close_all()
                except Exception as conn_err:
                    logger.debug(f"[AutoTrader Polling] Connection close on error note: {conn_err}")

                time.sleep(backoff)
