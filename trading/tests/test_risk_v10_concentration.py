from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.risk_manager import (
    MARGIN_CEILING_EXCEEDED,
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

    def test_v10_ignores_a_stale_higher_margin_setting(self):
        self.settings.max_portfolio_margin_ratio = Decimal("1.50")
        self.settings.max_position_pct_portfolio = Decimal("200.00")
        self.settings.save()
        stock = Stock.objects.create(
            ticker="AAPL", name="Apple Inc.", latest_close_price=Decimal("100.00")
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=1000,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("100000.00"),
        )
        self.portfolio.current_cash = Decimal("0.00")
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.save()

        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=200,
            price=Decimal("100.00"),
            total_value=Decimal("20000.00"),
            strict_cash_check=False,
        )
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, MARGIN_CEILING_EXCEEDED)

    def test_v10_etf_can_exceed_the_legacy_dollar_cap(self):
        # The old $300k per-stock cap would also reject a 100% ETF allocation
        # once equity is above $300k; the V10 carve-out must cover both checks.
        self.portfolio.current_cash = Decimal("500000.00")
        self.portfolio.total_value = Decimal("500000.00")
        self.portfolio.save()
        stock = Stock.objects.create(
            ticker="BIL", name="BIL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=4950,
            price=Decimal("100.00"),
            total_value=Decimal("495000.00"),
        )
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_stale_strategy_row_does_not_block_a_v10_cycle(self):
        # A deployment can hold a legacy settings row while the only strategy
        # the daemon runs is V10.1.  The internal rebalance context must be
        # authoritative, otherwise the audited BIL/TQQQ allocation is rejected
        # every RapidFire iteration with PORTFOLIO_CONCENTRATION_EXCEEDED.
        SystemSettings.objects.filter(pk=self.settings.pk).update(strategy="v7")
        stock = Stock.objects.create(
            ticker="BIL", name="BIL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=990,
            price=Decimal("100.00"),
            total_value=Decimal("99000.00"),
            strategy_context="v10",
        )
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_manual_bil_order_without_context_still_hits_the_30_percent_limit(self):
        # The carve-out is a strategy capability, not a ticker-wide bypass.
        SystemSettings.objects.filter(pk=self.settings.pk).update(strategy="v7")
        stock = Stock.objects.create(
            ticker="BIL", name="BIL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=990,
            price=Decimal("100.00"),
            total_value=Decimal("99000.00"),
        )
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_non_v10_context_cannot_unlock_a_100_percent_equity_order(self):
        stock = Stock.objects.create(
            ticker="AAPL", name="AAPL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=990,
            price=Decimal("100.00"),
            total_value=Decimal("99000.00"),
            strategy_context="multi_slot",
        )
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)
