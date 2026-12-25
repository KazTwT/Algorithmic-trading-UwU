"""#100: the live daemon may only ever run Strategy V8.

The experimental 5+20 multi-slot allocator is research-only.  A legacy
``slot_mode="multi_slot"`` row must not hand the live book to a universe or
ladder outside the audited V8 strategy.  V10.1 was retired on 2026-12-25, so
the only engine the cycle can dispatch to is V8.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService


class LiveStrategyLockTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.slot_mode = "multi_slot"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Live Strategy Lock",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.tqqq = Stock.objects.create(
            ticker="TQQQ", name="ProShares UltraPro QQQ"
        )

    def _v8_plan(self):
        return {
            "ready": True,
            "strategy": "v8",
            "regime": "RISK_ON",
            "message": "V8 RISK_ON: target TQQQ 100%",
            "holdings": "TQQQ 100%",
            "targets": [{"ticker": "TQQQ", "weight": 1.0}],
            "allocations": {self.tqqq: 300},
            "equity": Decimal("100000.00"),
            "as_of": "2026-11-28",
            "notes": (),
            "rebalance_due": True,
        }

    def test_multi_slot_row_cannot_replace_the_live_v8_cycle(self):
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
            patch.object(
                service,
                "rebalance",
                return_value={"sells": [], "buys": []},
            ) as rebalance,
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=False,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch(
                "trading.services.engine_v8.V8Engine.plan",
                return_value=self._v8_plan(),
            ) as v8_plan,
            patch(
                "trading.services.multi_slot.MultiSlotEngine.plan"
            ) as multi_slot_plan,
        ):
            result = service.run_cycle(force=True)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["strategy"], "v8")
        v8_plan.assert_called_once()
        multi_slot_plan.assert_not_called()
        self.assertEqual(rebalance.call_args.args[0], {self.tqqq: 300})
        self.assertEqual(rebalance.call_args.kwargs["strategy_context"], "v8")

    def test_a_retired_strategy_row_is_coerced_to_v8(self):
        # A row still naming the retired engine must not run it: the cycle
        # repairs the row and dispatches to V8.
        SystemSettings.objects.filter(pk=self.settings.pk).update(strategy="v10")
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
            patch.object(
                service,
                "rebalance",
                return_value={"sells": [], "buys": []},
            ),
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=False,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch(
                "trading.services.engine_v8.V8Engine.plan",
                return_value=self._v8_plan(),
            ) as v8_plan,
            patch("trading.services.engine_v10.V10Engine.plan") as v10_plan,
        ):
            result = service.run_cycle(force=True)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["strategy"], "v8")
        v8_plan.assert_called_once()
        v10_plan.assert_not_called()
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")
