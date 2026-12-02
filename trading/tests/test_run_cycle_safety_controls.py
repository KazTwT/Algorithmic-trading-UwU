"""#222: Run Cycle must never clear an operator safety control."""

from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.risk_manager import get_risk_manager
from trading.tests.support import AuthenticatedTestCase


class RunCycleSafetyControlTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.circuit_breaker_triggered = False
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Safety Controls",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.risk = get_risk_manager()
        self.addCleanup(
            lambda: self.risk.reset_kill_switch(cleared_by="test_cleanup")
        )

    def _engage_manual_kill(self):
        self.risk.trigger_kill_switch(
            "Manual operator action", anomaly_type="MANUAL_OVERRIDE"
        )

    def _post(self, name):
        with patch(
            "trading.services.autotrader.AutoTraderService"
        ) as service_cls:
            response = self.client.post(
                reverse(f"trading:{name}"), HTTP_X_REQUESTED_WITH="XMLHttpRequest"
            )
        return response, service_cls

    def test_run_cycle_refuses_and_keeps_a_manual_kill_switch(self):
        self._engage_manual_kill()

        response, service_cls = self._post("trigger_autotrade_cycle")

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["success"])
        service_cls.assert_not_called()
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_rapid_fire_cycle_refuses_and_keeps_a_manual_kill_switch(self):
        self._engage_manual_kill()

        response, service_cls = self._post("api_trigger_rapid_fire_cycle")

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["success"])
        service_cls.assert_not_called()
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_run_cycle_refuses_and_keeps_a_tripped_breaker(self):
        self.settings.circuit_breaker_triggered = True
        self.settings.save(update_fields=["circuit_breaker_triggered"])
        self.addCleanup(self._clear_breaker)

        response, service_cls = self._post("trigger_autotrade_cycle")

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["success"])
        service_cls.assert_not_called()
        self.settings.refresh_from_db()
        self.assertTrue(self.settings.circuit_breaker_triggered)

    def _clear_breaker(self):
        SystemSettings.objects.filter(pk=self.settings.pk).update(
            circuit_breaker_triggered=False
        )

    def test_all_run_cycle_endpoints_refuse_and_keep_each_safety_control(self):
        endpoints = (
            "trigger_autotrade_cycle",
            "api_trigger_autotrade_cycle",
            "api_trigger_rapid_fire_cycle",
        )
        for endpoint in endpoints:
            for control in ("kill_switch", "circuit_breaker"):
                with self.subTest(endpoint=endpoint, control=control):
                    self.risk.reset_kill_switch(cleared_by="subtest")
                    SystemSettings.objects.filter(pk=self.settings.pk).update(
                        circuit_breaker_triggered=False
                    )
                    if control == "kill_switch":
                        self._engage_manual_kill()
                    else:
                        SystemSettings.objects.filter(
                            pk=self.settings.pk
                        ).update(circuit_breaker_triggered=True)

                    response, service_cls = self._post(endpoint)

                    self.assertEqual(response.status_code, 409)
                    self.assertFalse(response.json()["success"])
                    service_cls.assert_not_called()
                    if control == "kill_switch":
                        self.assertTrue(self.risk.is_kill_switch_active()[0])
                    else:
                        self.settings.refresh_from_db()
                        self.assertTrue(self.settings.circuit_breaker_triggered)

    def test_forced_service_cycle_does_not_clear_the_kill_switch(self):
        self._engage_manual_kill()
        service = AutoTraderService(portfolio=self.portfolio)

        with (
            patch.object(service, "maintain_overnight_window", return_value={}),
            patch.object(service, "overnight_maintenance_due", return_value=False),
        ):
            result = service.run_cycle(force=True)

        self.assertFalse(result["success"])
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_forced_service_cycle_does_not_clear_the_breaker(self):
        self.settings.circuit_breaker_triggered = True
        self.settings.save(update_fields=["circuit_breaker_triggered"])
        self.addCleanup(self._clear_breaker)
        service = AutoTraderService(portfolio=self.portfolio)

        with (
            patch.object(service, "maintain_overnight_window", return_value={}),
            patch.object(service, "overnight_maintenance_due", return_value=False),
        ):
            result = service.run_cycle(force=True)

        self.assertFalse(result["success"])
        self.settings.refresh_from_db()
        self.assertTrue(self.settings.circuit_breaker_triggered)
