import time
import logging
from django.core.management.base import BaseCommand
from django.db import connection
from django.core.cache import cache
from trading.services.autotrader import AutoTraderService
from trading.models import SystemSettings, AutomationLog
from trading.services.watchdog import (
    pulse_heartbeat,
    record_watchdog_error,
    record_watchdog_stop,
)

logger = logging.getLogger(__name__)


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

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting QuantTrader Automation Engine & Watchdog Supervisor..."))
        service = AutoTraderService()

        is_rapid_fire = options["rapid_fire"] or bool(getattr(service.settings, "rapid_fire_enabled", False))

        # Single-run execution
        if options["once"]:
            if is_rapid_fire:
                self.stdout.write("Executing single Rapid-Fire risk cycle...")
                res = service.run_rapid_fire_cycle()
                self.stdout.write(self.style.SUCCESS(f"Rapid-Fire Cycle Result: {res}"))
            else:
                self.stdout.write("Executing single macro automation cycle...")
                res = service.run_cycle(force=options["force"])
                self.stdout.write(self.style.SUCCESS(f"Macro Cycle Result: {res}"))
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
                    except Exception:
                        pass

                    # Cleanse database connection pool
                    try:
                        connection.close()
                    except Exception:
                        pass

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
                break

            try:
                pulse_heartbeat(
                    source="run_autotrader",
                    mode="macro_polling",
                    loop_count=iteration,
                    stage="macro_polling_cycle",
                    status="HEALTHY",
                )

                # Recycle stale or obsolete database connections
                connection.close_if_unusable_or_obsolete()

                # Reload settings in case user toggled or changed interval in UI
                service.settings = SystemSettings.get_settings()
                if service.settings.auto_trading_enabled:
                    # High-Frequency Trigger: Evaluate open pending orders (LIMIT, STOP, STOP_LIMIT, TRAILING_STOP) on every 30s tick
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
                time.sleep(30)

            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("QuantTrader Automation Engine stopped by user."))
                record_watchdog_stop(reason="user_keyboard_interrupt")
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
                    connection.close()
                except Exception:
                    pass

                time.sleep(backoff)
