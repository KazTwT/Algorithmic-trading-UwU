import time
import logging
from django.core.management.base import BaseCommand
from django.db import connection
from django.core.cache import cache
from trading.services.autotrader import AutoTraderService
from trading.models import SystemSettings

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the automated quantitative trading daemon."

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

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting QuantTrader Automation Engine..."))
        service = AutoTraderService()

        is_rapid_fire = options["rapid_fire"] or bool(getattr(service.settings, "rapid_fire_enabled", False))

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

        if is_rapid_fire:
            interval = options["interval"] or float(getattr(service.settings, "rapid_fire_interval_seconds", 3)) or 3.0
            stream_mode = options["stream_mode"] or getattr(service.settings, "rapid_fire_mode", "hybrid")
            self.stdout.write(
                self.style.SUCCESS(
                    f"[Rapid-Fire Engine Active] Running continuous loop every {interval}s (Mode: {stream_mode.upper()})..."
                )
            )

            def cycle_feedback(result):
                cache.set("autotrader_daemon_active", True, timeout=60)
                exits = result.get("executed_exits", [])
                if exits:
                    self.stdout.write(
                        self.style.WARNING(
                            f"[Rapid-Fire Action] Liquidated {len(exits)} positions: {', '.join([x['ticker'] for x in exits])}"
                        )
                    )

            try:
                cache.set("autotrader_daemon_active", True, timeout=60)
                res = service.run_rapid_fire(
                    poll_interval=interval,
                    max_iterations=options["max_iterations"],
                    stream_mode=stream_mode,
                    on_cycle_callback=cycle_feedback,
                )
                self.stdout.write(self.style.SUCCESS(f"Rapid-Fire Engine finished: {res}"))
            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("QuantTrader Rapid-Fire Engine stopped."))
            return

        # Traditional 30s polling daemon (checking 15m macro interval)
        self.stdout.write(
            self.style.SUCCESS(
                f"Auto-Trader daemon active. Checking every 30 seconds (execution interval: {service.settings.execution_interval_minutes}m)..."
            )
        )

        try:
            iteration = 0
            while True:
                iteration += 1
                if options["max_iterations"] and iteration > options["max_iterations"]:
                    break

                try:
                    cache.set("autotrader_daemon_active", True, timeout=60)
                    # Recycle stale or obsolete database connections
                    connection.close_if_unusable_or_obsolete()

                    # Reload settings in case user toggled or changed interval in UI
                    service.settings = SystemSettings.get_settings()
                    if service.settings.auto_trading_enabled:
                        if service.should_run():
                            self.stdout.write(self.style.NOTICE("Automation interval reached. Executing cycle..."))
                            res = service.run_cycle()
                            self.stdout.write(self.style.SUCCESS(f"Cycle completed: {res}"))
                    time.sleep(30)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    logger.error(f"Error during autotrader polling cycle: {e}", exc_info=True)
                    self.stdout.write(self.style.ERROR(f"Error in cycle (retrying in 5s): {e}"))
                    time.sleep(5)
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("QuantTrader Automation Engine stopped."))

