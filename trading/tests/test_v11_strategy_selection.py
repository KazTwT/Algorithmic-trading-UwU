"""Strategy selection: V11 is selectable and the daemon idles while it is chosen."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.autotrader import AutoTraderService


class V11StrategySelectionTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.strategy = "v11"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="V11 Selection",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_v11_is_a_selectable_choice(self):
        keys = [choice[0] for choice in SystemSettings.STRATEGY_CHOICES]
        self.assertIn("v11", keys)
        self.assertIn("v10", keys)

    def test_v11_selection_persists(self):
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v11")

    def test_daemon_idles_while_v11_is_selected(self):
        service = AutoTraderService(portfolio=self.portfolio)
        risk = MagicMock()
        risk.is_kill_switch_active.return_value = (False, "")

        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(
                service,
                "check_emergency_kill_switch",
                return_value={"triggered": False},
            ),
            patch.object(
                service, "manual_liquidation_cooldown", return_value=(False, "")
            ),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=False,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch("trading.services.engine_v10.V10Engine.plan") as v10_plan,
        ):
            result = service.run_cycle(force=True)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["strategy"], "v11")
        self.assertEqual(result["regime"], "CLOUD")
        self.assertEqual(result["total_executed"], 0)
        v10_plan.assert_not_called()
