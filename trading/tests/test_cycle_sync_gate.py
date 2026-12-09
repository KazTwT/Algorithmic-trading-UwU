"""The live cycle must not size a rotation against unconfirmed broker state."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.autotrader import AutoTraderService


class BrokerSyncGateTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Broker Sync Gate",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            snaptrade_user_id="user",
            snaptrade_account_id="acct",
            snaptrade_user_secret="secret",
        )

    def test_unconfirmed_broker_sync_skips_the_cycle(self):
        service = AutoTraderService(portfolio=self.portfolio)
        self.settings.execution_mode = "broker"
        self.settings.save(update_fields=["execution_mode"])
        service.settings.refresh_from_db()
        executor = MagicMock()

        def _failed_sync(portfolio):
            portfolio._broker_sync_ok = False
            portfolio._broker_sync_error = "positions endpoint 503"
            return []

        executor.sync_portfolio_positions.side_effect = _failed_sync
        service.trading_executor = executor

        risk = MagicMock()
        risk.is_kill_switch_active.return_value = (False, "")

        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(service, "check_emergency_kill_switch", return_value={"triggered": False}),
            patch.object(service, "manual_liquidation_cooldown", return_value=(False, "")),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch("trading.services.engine_v10.V10Engine.plan") as plan,
        ):
            result = service.run_cycle(force=True)

        self.assertFalse(result["success"])
        self.assertIn("sync failed", result["message"])
        self.assertIn("positions endpoint 503", result["message"])
        plan.assert_not_called()
        executor.sync_portfolio_positions.assert_called_once()

    def test_sync_exception_reason_is_reported(self):
        service = AutoTraderService(portfolio=self.portfolio)
        self.settings.execution_mode = "broker"
        self.settings.save(update_fields=["execution_mode"])
        service.settings.refresh_from_db()
        executor = MagicMock()
        executor.sync_portfolio_positions.side_effect = RuntimeError(
            "401 Unable to verify signature sent"
        )
        service.trading_executor = executor

        risk = MagicMock()
        risk.is_kill_switch_active.return_value = (False, "")

        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(service, "check_emergency_kill_switch", return_value={"triggered": False}),
            patch.object(service, "manual_liquidation_cooldown", return_value=(False, "")),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch("trading.services.engine_v10.V10Engine.plan") as plan,
        ):
            result = service.run_cycle(force=True)

        self.assertFalse(result["success"])
        self.assertIn("Unable to verify signature sent", result["message"])
        plan.assert_not_called()

    def test_broker_error_secrets_are_redacted(self):
        service = AutoTraderService(portfolio=self.portfolio)
        self.settings.execution_mode = "broker"
        self.settings.save(update_fields=["execution_mode"])
        service.settings.refresh_from_db()
        executor = MagicMock()
        executor.sync_portfolio_positions.side_effect = RuntimeError(
            "GET https://api.snaptrade.com/authorizations?userSecret=topsecret123 failed"
        )
        service.trading_executor = executor

        risk = MagicMock()
        risk.is_kill_switch_active.return_value = (False, "")

        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(service, "check_emergency_kill_switch", return_value={"triggered": False}),
            patch.object(service, "manual_liquidation_cooldown", return_value=(False, "")),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch("trading.services.engine_v10.V10Engine.plan") as plan,
        ):
            result = service.run_cycle(force=True)

        self.assertFalse(result["success"])
        self.assertNotIn("topsecret123", result["message"])
        self.assertIn("<redacted>", result["message"])
        plan.assert_not_called()
