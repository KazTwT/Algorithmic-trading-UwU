from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.core.cache import cache
from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings, TradingSignal
from trading.views import _execute_portfolio_buys_batch


class V10SignalHygieneTests(TestCase):
    def setUp(self):
        cache.clear()
        SystemSettings.get_settings()
        self.portfolio = Portfolio.objects.create(
            name="V10 Signal Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.legacy = Stock.objects.create(
            ticker="CDNA", name="CareDx", is_active=True
        )
        self.v10 = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF", is_active=True
        )
        self.legacy_signal = TradingSignal.objects.create(
            stock=self.legacy,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("5000.00"),
        )
        self.v10_signal = TradingSignal.objects.create(
            stock=self.v10,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
        )

    def test_dashboard_lists_only_v10_rotation_signals(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        tickers = [signal.stock.ticker for signal in response.context["signals"]]
        self.assertEqual(tickers, ["BIL"])
        self.assertNotIn(b"Breakout", response.content)
        self.assertIn(b"V10.1 Rotation", response.content)

    def test_execute_signal_trade_rejects_non_v10_buy(self):
        response = self.client.post(
            reverse("trading:execute_signal_trade", args=[self.legacy_signal.id]),
            {"portfolio_id": self.portfolio.id},
        )
        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertIn("V10.1", payload["error"])

    def test_batch_buy_path_purges_legacy_signals_and_keeps_v10(self):
        rejected = SimpleNamespace(is_approved=False, rejection_reason="test rejection")
        _execute_portfolio_buys_batch(
            portfolio=self.portfolio,
            user_secret="",
            use_broker=False,
            trading_executor=None,
            risk_mgr=SimpleNamespace(validate_order=lambda **kwargs: rejected),
            sys_settings=SystemSettings.get_settings(),
        )
        self.assertFalse(TradingSignal.objects.filter(pk=self.legacy_signal.pk).exists())
        self.assertTrue(TradingSignal.objects.filter(pk=self.v10_signal.pk).exists())
