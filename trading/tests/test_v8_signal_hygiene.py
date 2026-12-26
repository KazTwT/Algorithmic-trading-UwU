from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.core.cache import cache
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import PriceData, Stock, SystemSettings, TradingSignal
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.views import _execute_portfolio_buys_batch


class V8SignalHygieneTests(TestCase):
    """V8 trades its own cross-section; legacy momentum signals are not output."""

    def setUp(self):
        cache.clear()
        SystemSettings.get_settings()
        self.portfolio = Portfolio.objects.create(
            name="V8 Signal Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.legacy = Stock.objects.create(
            ticker="CDNA", name="CareDx", is_active=True
        )
        self.v8 = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF", is_active=True
        )
        # A stored bar puts BIL in the V8 cross-section; CDNA has none.
        PriceData.objects.create(
            stock=self.v8,
            date=date(2026, 11, 27),
            open_price=Decimal("91.60"),
            high=Decimal("91.70"),
            low=Decimal("91.50"),
            close=Decimal("91.67"),
            volume=1000,
        )
        self.legacy_signal = TradingSignal.objects.create(
            stock=self.legacy,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("5000.00"),
        )
        self.v8_signal = TradingSignal.objects.create(
            stock=self.v8,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
        )

    def test_dashboard_lists_only_v8_universe_signals(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        tickers = [signal.stock.ticker for signal in response.context["signals"]]
        self.assertEqual(tickers, ["BIL"])
        self.assertNotIn(b"Breakout", response.content)
        self.assertNotIn(b"V10.1", response.content)

    def test_execute_signal_trade_rejects_non_v8_buy(self):
        response = self.client.post(
            reverse("trading:execute_signal_trade", args=[self.legacy_signal.id]),
            {"portfolio_id": self.portfolio.id},
        )
        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertIn("V8 cross-section", payload["error"])

    def test_batch_buy_path_purges_legacy_signals_and_keeps_v8(self):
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
        self.assertTrue(TradingSignal.objects.filter(pk=self.v8_signal.pk).exists())
