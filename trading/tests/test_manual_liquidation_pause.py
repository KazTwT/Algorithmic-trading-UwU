from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.urls import reverse

from portfolio.models import Portfolio, Position
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.autotrader import AutoTraderService


def _filled_trade(ticker="BIL", quantity=10, price=Decimal("100.00")):
    stock = SimpleNamespace(ticker=ticker)
    return SimpleNamespace(
        stock=stock,
        quantity=quantity,
        price=price,
        filled_price=price,
        order_value=Decimal(str(quantity)) * price,
        status="FILLED",
    )


class ManualLiquidationPauseTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.rapid_fire_enabled = True
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Manual Override Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("100.00"),
            is_active=True,
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )

    def test_web_liquidation_disables_automation_and_returns_pause_flag(self):
        router = MagicMock()
        router.panic_liquidate_all.return_value = [_filled_trade()]
        with patch(
            "trading.services.order_router.get_order_router", return_value=router
        ):
            response = self.client.post(
                reverse(
                    "trading:liquidate_all_positions",
                    args=[self.portfolio.id],
                )
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertTrue(payload["auto_trading_paused"])

        self.settings.refresh_from_db()
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertFalse(self.settings.rapid_fire_enabled)
        self.assertTrue(
            AutomationLog.objects.filter(
                details__contains="[MANUAL OVERRIDE]"
            ).exists()
        )

    def test_service_panic_liquidation_disables_automation(self):
        service = AutoTraderService.__new__(AutoTraderService)
        service.portfolio = self.portfolio
        service.settings = self.settings
        service.order_router = MagicMock()
        service.order_router.panic_liquidate_all.return_value = [_filled_trade()]

        trades = service.panic_liquidate_all(reason="Manual emergency liquidation")

        self.assertEqual(len(trades), 1)
        self.settings.refresh_from_db()
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertFalse(self.settings.rapid_fire_enabled)
