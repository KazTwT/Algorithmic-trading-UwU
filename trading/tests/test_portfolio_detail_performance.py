"""#72: the portfolio page must not load unbounded signal history."""

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from trading.tests.support import AuthenticatedTestCase as TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock, TradingSignal


class PortfolioDetailSignalWindowTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Detail Performance Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )

    def test_stale_signals_do_not_become_the_trade_explanation(self):
        stale = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date() - timedelta(days=90),
            signal_type="BUY",
            reason="STALE_SIGNAL_REASON",
        )
        TradingSignal.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(days=90)
        )

        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("STALE_SIGNAL_REASON", response.content.decode("utf-8"))
        trade = next(
            t for t in response.context["recent_trades"] if t.pk == self.trade.pk
        )
        self.assertEqual(trade.why, "Manual order")

    def test_recent_signal_is_used_as_the_explanation(self):
        signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            reason="RECENT_SIGNAL_REASON",
        )
        # The explanation must precede the trade in time.
        TradingSignal.objects.filter(pk=signal.pk).update(
            created_at=self.trade.created_at - timedelta(minutes=1)
        )

        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )

        trade = next(
            t for t in response.context["recent_trades"] if t.pk == self.trade.pk
        )
        self.assertEqual(trade.why, "RECENT_SIGNAL_REASON")
