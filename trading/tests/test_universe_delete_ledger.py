"""Removing a universe symbol must never cascade into the portfolio ledger."""

from datetime import date
from decimal import Decimal

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio, Position, Trade
from trading.models import MomentumScore, PriceData, Stock, TradingSignal


class UniverseDeleteLedgerTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Ledger Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="AAPL", name="Apple Inc.", is_active=True
        )
        self.position = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
        )
        self.trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=100,
            price=Decimal("100.00"),
            filled_quantity=100,
            filled_price=Decimal("100.00"),
            status="FILLED",
            is_settled=True,
        )
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 11, 25),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )
        TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date(2026, 11, 25),
            signal_type="BUY",
            target_quantity=1,
        )
        MomentumScore.objects.create(
            stock=self.stock,
            calculation_date=date(2026, 11, 25),
            momentum_score=Decimal("1.00"),
            period_start=date(2026, 1, 1),
            period_end=date(2026, 11, 25),
        )

    def test_remove_held_ticker_pauses_instead_of_deleting_the_ledger(self):
        response = self.client.post(
            reverse("trading:delete_stock", args=["AAPL"])
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertFalse(payload["removed"])
        self.assertTrue(payload["paused"])

        self.stock.refresh_from_db()
        self.assertFalse(self.stock.is_active)
        self.assertTrue(Trade.objects.filter(pk=self.trade.pk).exists())
        self.assertTrue(Position.objects.filter(pk=self.position.pk).exists())
        self.assertTrue(
            PriceData.objects.filter(stock=self.stock, date=date(2026, 11, 25)).exists()
        )
        self.assertTrue(TradingSignal.objects.filter(stock=self.stock).exists())
        self.assertTrue(MomentumScore.objects.filter(stock=self.stock).exists())

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("0.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("10000.00"))

    def test_v10_etf_without_ledger_keeps_its_price_history(self):
        # #102: QQQ while the book holds BIL has no Position/Trade, but its
        # bars are the regime history.  The locked basket must not be deleted.
        qqq = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust", is_active=True)
        for day in range(5):
            PriceData.objects.create(
                stock=qqq,
                date=date(2026, 11, 20 + day),
                open_price=Decimal("400.00"),
                high=Decimal("401.00"),
                low=Decimal("399.00"),
                close=Decimal("400.00"),
                adjusted_close=Decimal("400.00"),
                volume=1000,
            )

        response = self.client.post(
            reverse("trading:delete_stock", args=["QQQ"])
        )

        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertFalse(payload["removed"])
        self.assertFalse(payload["paused"])
        self.assertTrue(payload["protected"])

        qqq.refresh_from_db()
        self.assertTrue(qqq.is_active)
        self.assertEqual(PriceData.objects.filter(stock=qqq).count(), 5)

    def test_history_bearing_non_v10_ticker_is_paused_not_deleted(self):
        stock = Stock.objects.create(ticker="MSFT", name="Microsoft Corp.", is_active=True)
        PriceData.objects.create(
            stock=stock,
            date=date(2026, 11, 25),
            open_price=Decimal("200.00"),
            high=Decimal("201.00"),
            low=Decimal("199.00"),
            close=Decimal("200.00"),
            adjusted_close=Decimal("200.00"),
            volume=1000,
        )

        response = self.client.post(
            reverse("trading:delete_stock", args=["MSFT"])
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertFalse(payload["removed"])
        self.assertTrue(payload["paused"])

        stock.refresh_from_db()
        self.assertFalse(stock.is_active)
        self.assertEqual(PriceData.objects.filter(stock=stock).count(), 1)

    def test_unreferenced_ticker_is_still_deleted(self):
        stock = Stock.objects.create(ticker="ZZZZ", name="Unused Ticker")

        response = self.client.post(
            reverse("trading:delete_stock", args=["ZZZZ"])
        )

        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertTrue(payload["removed"])
        self.assertFalse(Stock.objects.filter(pk=stock.pk).exists())
