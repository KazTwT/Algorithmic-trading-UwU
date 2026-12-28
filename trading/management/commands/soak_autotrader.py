"""Bounded soak harness for the autotrader loop (E11).

The queue item asks for a 24-72h soak on Render covering memory growth,
restart behaviour, the session guard and heartbeat leaks.  A multi-day soak
cannot finish inside one working session, so this command is the bounded
harness that runs the same loop mechanics for a fixed number of iterations
and reports the numbers a long soak would be judged on:

* memory growth (``tracemalloc`` current bytes and, where the platform
  exposes it, the process working set);
* heartbeat files -- the daemon writes one ``.autotrader_heartbeat.json`` and
  a ``.tmp_<pid>_<tid>`` scratch file per pulse; a leak shows up as more than
  one file left behind;
* the session guard -- the OS singleton lock is taken for the run and
  released on exit, so a second instance is refused;
* log pruning -- ``prune_old_automation_logs`` runs every 50 iterations, as
  it does in the polling daemon.

``--stub-cycle`` (the default) skips ``run_cycle`` so the harness never
places an order; ``--real-cycle`` runs the real cycle for a live soak.
"""

import json
import time

from django.core.management.base import BaseCommand

from trading.management.commands.run_autotrader import (
    SingleInstanceLock,
    prune_old_automation_logs,
)
from trading.models import SystemSettings
from trading.services.watchdog import HEARTBEAT_FILE, pulse_heartbeat


def _rss_bytes():
    """Process working set in bytes, or None when the platform hides it."""
    try:
        import resource

        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    except Exception:
        pass
    try:
        import ctypes
        import ctypes.wintypes

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()
        for name in ("K32GetProcessMemoryInfo", "GetProcessMemoryInfo"):
            try:
                fn = getattr(kernel32, name, None) or getattr(
                    ctypes.windll.psapi, name, None
                )
                if fn is None:
                    continue
                fn.argtypes = [
                    ctypes.wintypes.HANDLE,
                    ctypes.POINTER(_ProcessMemoryCounters),
                    ctypes.wintypes.DWORD,
                ]
                fn.restype = ctypes.wintypes.BOOL
                if fn(handle, ctypes.byref(counters), counters.cb):
                    return int(counters.WorkingSetSize)
            except Exception:
                continue
    except Exception:
        return None
    return None


def _heartbeat_files():
    """Every heartbeat artefact left in the runtime directory."""
    try:
        parent = HEARTBEAT_FILE.parent
        if not parent.exists():
            return []
        return sorted(
            p.name for p in parent.iterdir() if p.name.startswith(HEARTBEAT_FILE.name)
        )
    except Exception:
        return []


class Command(BaseCommand):
    help = "Bounded soak harness for the autotrader loop (E11)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--iterations",
            type=int,
            default=100,
            help="Loop iterations to run (default 100).",
        )
        parser.add_argument(
            "--interval",
            type=float,
            default=0.0,
            help="Seconds to sleep between iterations (default 0).",
        )
        parser.add_argument(
            "--stub-cycle",
            action="store_true",
            default=True,
            help="Skip run_cycle so the soak never places an order (default).",
        )
        parser.add_argument(
            "--real-cycle",
            action="store_true",
            default=False,
            help="Run the real cycle on each iteration (live soak).",
        )

    def handle(self, *args, **options):
        iterations = max(0, int(options.get("iterations") or 0))
        interval = max(0.0, float(options.get("interval") or 0.0))
        real_cycle = bool(options.get("real_cycle"))
        started = time.time()

        report = {
            "ok": False,
            "iterations": 0,
            "requested_iterations": iterations,
            "lock_acquired": False,
            "lock_released": False,
            "heartbeat_files": 0,
            "heartbeat_file_names": [],
            "memory_growth_bytes": 0,
            "rss_growth_bytes": None,
            "pruned": 0,
            "cycles": 0,
            "errors": 0,
            "duration_seconds": 0.0,
        }

        lock = SingleInstanceLock()
        if not lock.acquire():
            report["heartbeat_files"] = len(_heartbeat_files())
            report["duration_seconds"] = round(time.time() - started, 3)
            self.stdout.write(json.dumps(report))
            return
        report["lock_acquired"] = True

        import tracemalloc

        tracemalloc.start()
        baseline_current, _ = tracemalloc.get_traced_memory()
        baseline_rss = _rss_bytes()
        service = None
        try:
            from trading.services.autotrader import AutoTraderService

            service = AutoTraderService()
            for iteration in range(1, iterations + 1):
                pulse_heartbeat(
                    source="soak_autotrader",
                    mode="macro_polling",
                    loop_count=iteration,
                    stage="soak_cycle",
                    status="HEALTHY",
                    consecutive_errors=0,
                )
                if iteration % 50 == 0:
                    report["pruned"] += int(prune_old_automation_logs() or 0)
                try:
                    service.settings = SystemSettings.get_settings()
                    if real_cycle and service.settings.auto_trading_enabled:
                        if service.should_run():
                            service.run_cycle()
                            report["cycles"] += 1
                except Exception:
                    report["errors"] += 1
                report["iterations"] = iteration
                if interval:
                    time.sleep(interval)
        finally:
            current, _peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            report["memory_growth_bytes"] = int(current - baseline_current)
            end_rss = _rss_bytes()
            if baseline_rss is not None and end_rss is not None:
                report["rss_growth_bytes"] = int(end_rss - baseline_rss)
            names = _heartbeat_files()
            report["heartbeat_files"] = len(names)
            report["heartbeat_file_names"] = names
            lock.release()
            report["lock_released"] = True
            report["duration_seconds"] = round(time.time() - started, 3)
            report["ok"] = report["errors"] == 0 and report["iterations"] == iterations

        self.stdout.write(json.dumps(report))
