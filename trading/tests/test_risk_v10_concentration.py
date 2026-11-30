from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services.risk_manager import (
    PORTFOLIO_CONCENTRATION_EXCEEDED,
    get_risk_manager,
)


class V10ConcentrationPolicyTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v10"
        self.settings.max_position_pct_portfolio = Decimal("30.00")
        self.settings.max_capital_per_stock = Decimal("300000.00")
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="V10 Concentration Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.risk = get_risk_manager()

    def _validate(self, ticker):
        stock = Stock.objects.create(
            ticker=ticker, name=ticker, latest_close_price=Decimal("100.00")
        )
        return self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=990,
            price=Decimal("100.00"),
            total_value=Decimal("99000.00"),
        )

    def test_v10_bil_cash_sleeve_can_be_100_percent(self):
        # V10.1 risk-off target is BIL 100%; the 30% single-stock rule must not
        # turn the audited cash allocation into a repeated RapidFire rejection.
        result = self._validate("BIL")
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_v10_risk_asset_can_be_100_percent(self):
        result = self._validate("TQQQ")
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_non_v10_equity_still_hits_the_30_percent_limit(self):
        result = self._validate("AAPL")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)
