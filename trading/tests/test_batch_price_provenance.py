"""#184: batch executors must price from a verified RTH close."""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import PriceData, Stock, SystemSettings, TradingSignal
from trading.services.risk_manager import get_risk_manager
from trading.views import (
    _execute_portfolio_buys_batch,
    _latest_verified_stored_close,
)


class BatchPriceProvenanceTests(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.max_capital_per_stock = Decimal("5000.00")
        settings_obj.save()
        self.portfolio = Portfolio.objects.create(
            name="Batch Provenance",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ", latest_close_price=Decimal("50.00")
        )
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 11, 25),
            open_price=Decimal("91.67"),
            high=Decimal("91.67"),
            low=Decimal("91.67"),
            close=Decimal("91.67"),
            adjusted_close=Decimal("91.67"),
            volume=1000,
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=16 * 60,
        )
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 11, 26),
            open_price=Decimal("50.00"),
            high=Decimal("50.00"),
            low=Decimal("50.00"),
            close=Decimal("50.00"),
            adjusted_close=Decimal("50.00"),
            volume=1000,
            session_kind=PriceData.SESSION_OVERNIGHT,
            close_minute_et=20 * 60,
        )

    def test_helper_returns_the_verified_close(self):
        self.assertEqual(
            _latest_verified_stored_close(self.stock.id),
            Decimal("91.67"),
        )

    def test_batch_buy_prices_at_the_verified_close(self):
        TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date(2026, 11, 25),
            signal_type="BUY",
            target_quantity=1,
        )

        _execute_portfolio_buys_batch(
            self.portfolio,
            None,
            False,
            None,
            get_risk_manager(),
            SystemSettings.get_settings(),
        )

        trade = Trade.objects.filter(
            portfolio=self.portfolio, stock=self.stock
        ).first()
        self.assertIsNotNone(trade)
        self.assertEqual(trade.price, Decimal("91.67"))
