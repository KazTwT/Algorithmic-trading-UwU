"""The V10.1 concentration carve-out is gone (V10.1 retired 2026-12-25).

V10.1 was a one-ETF rotation that needed a 100 % single-name allowance for
TQQQ/QLD/QQQ and the BIL cash sleeve, plus a 1.0x margin clamp.  With V10.1
retired, every BUY order -- whatever the ticker or the caller's strategy
context -- is capped by the configured per-name concentration and dollar
limits, and the margin setting is honoured as stored.
"""

from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.services.risk_manager import (
    MARGIN_CEILING_EXCEEDED,
    PORTFOLIO_CONCENTRATION_EXCEEDED,
    POSITION_LIMIT_EXCEEDED,
    get_risk_manager,
)


class ConcentrationPolicyTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v8"
        self.settings.max_position_pct_portfolio = Decimal("30.00")
        self.settings.max_capital_per_stock = Decimal("300000.00")
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Concentration Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.risk = get_risk_manager()

    def _validate(self, ticker, **kwargs):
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
            **kwargs,
        )

    def test_bil_cash_sleeve_is_capped_like_any_other_name(self):
        # The V10.1 risk-off target was BIL 100 %; that carve-out is retired.
        result = self._validate("BIL")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_rotation_etf_is_capped_like_any_other_name(self):
        result = self._validate("TQQQ")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_equity_hits_the_30_percent_limit(self):
        result = self._validate("AAPL")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_retired_v10_context_cannot_unlock_a_100_percent_order(self):
        # A caller still passing the retired context gets no carve-out.
        result = self._validate("BIL", strategy_context="v10")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_multi_slot_context_cannot_unlock_a_100_percent_equity_order(self):
        result = self._validate("AAPL", strategy_context="multi_slot")
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_v8_context_uses_the_v8_per_name_cap(self):
        # V8's own per-name cap is gross_ceiling / top_n of equity (0.875x),
        # so the audited 4-name book is not rejected by the 30 % rule.
        stock = Stock.objects.create(
            ticker="AAPL", name="AAPL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=800,
            price=Decimal("100.00"),
            total_value=Decimal("80000.00"),
            strategy_context="v8",
        )
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_v9_context_uses_the_v9_per_name_cap(self):
        # V9 is the same 4-name book with a higher ceiling (lev 3.85x), so its
        # per-name cap is 0.9625x equity -- above V8's 0.875x.
        stock = Stock.objects.create(
            ticker="AAPL", name="AAPL", latest_close_price=Decimal("100.00")
        )
        result = self.risk.validate_order(
            portfolio=self.portfolio,
            stock=stock,
            order_type="BUY",
            quantity=900,
            price=Decimal("100.00"),
            total_value=Decimal("90000.00"),
            strategy_context="v9",
        )
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_v9_context_still_caps_above_its_own_ceiling(self):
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
            strategy_context="v9",
        )
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, PORTFOLIO_CONCENTRATION_EXCEEDED)

    def test_etf_cannot_exceed_the_legacy_dollar_cap(self):
        # The old $300k per-stock cap still applies once equity is above it.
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
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, POSITION_LIMIT_EXCEEDED)

    def test_margin_setting_is_honoured_as_stored(self):
        # The V10.1 1.0x clamp is gone: a stored 1.50x ceiling is what the
        # gate applies, so a 1.2x book is approved.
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
        self.assertTrue(result.is_approved, result.rejection_reason)

    def test_margin_ceiling_still_blocks_above_the_stored_ratio(self):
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
            quantity=600,
            price=Decimal("100.00"),
            total_value=Decimal("60000.00"),
            strict_cash_check=False,
        )
        self.assertFalse(result.is_approved)
        self.assertEqual(result.risk_code, MARGIN_CEILING_EXCEEDED)
