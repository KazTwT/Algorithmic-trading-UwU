"""#206: rapid-fire ticks must not re-run the full V10.1 macro every few seconds."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.watchdog import reset_watchdog_state, stop_watchdog


class RapidFireMacroCadenceTests(TestCase):
    def setUp(self):
        reset_watchdog_state()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.rapid_fire_enabled = True
        self.settings.rapid_fire_interval_seconds = 3
        self.settings.execution_interval_minutes = 15
        self.settings.execution_mode = "paper"
        self.settings.market_hours_only = False
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Rapid Cadence",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.service = AutoTraderService(portfolio=self.portfolio)

    def tearDown(self):
        stop_watchdog(timeout=1.0)
        reset_watchdog_state()

    def _set_last_run(self, seconds_ago):
        self.settings.last_autotrade_at = timezone.now() - timedelta(
            seconds=seconds_ago
        )
        self.settings.save(update_fields=["last_autotrade_at"])
        self.service.settings = self.settings

    def test_rapid_fire_does_not_shorten_the_macro_interval(self):
        # A 3-5s tick loop is for stops only: a macro run 5s ago is not due.
        self._set_last_run(5)
        self.assertFalse(self.service.should_run())

        self._set_last_run(16 * 60)
        self.assertTrue(self.service.should_run())

    def test_macro_is_not_replayed_because_slots_are_open(self):
        # V10.1 holds one fund; the retired 25-slot allocator must not force a
        # macro run every 60s just because held_count < target_positions.
        self._set_last_run(61)
        with (
            patch.object(self.service, "should_run", return_value=False),
            patch.object(
                self.service,
                "run_rapid_fire_cycle",
                return_value={"executed_exits": []},
            ),
            patch.object(self.service, "run_cycle") as macro,
        ):
            result = self.service.run_rapid_fire(
                poll_interval=0.01, max_iterations=2
            )

        self.assertEqual(result["status"], "stopped")
        macro.assert_not_called()

    def test_macro_is_not_run_on_every_fast_tick(self):
        self._set_last_run(5)
        with (
            patch.object(
                self.service,
                "run_rapid_fire_cycle",
                return_value={"executed_exits": []},
            ),
            patch.object(self.service, "run_cycle") as macro,
        ):
            self.service.run_rapid_fire(poll_interval=0.01, max_iterations=3)

        macro.assert_not_called()

    def test_macro_runs_when_the_execution_interval_elapses(self):
        self._set_last_run(16 * 60)
        with (
            patch.object(
                self.service,
                "run_rapid_fire_cycle",
                return_value={"executed_exits": []},
            ),
            patch.object(
                self.service, "run_cycle", return_value={"message": "ok"}
            ) as macro,
        ):
            self.service.run_rapid_fire(poll_interval=0.01, max_iterations=2)

        self.assertTrue(macro.called)
