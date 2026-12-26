"""#75/#76: bounded momentum data and non-leaky JSON error contracts."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from trading.tests.support import AuthenticatedTestCase as TestCase

from trading.models import MomentumScore, PriceData, Stock


class MomentumDataBoundTests(TestCase):
    def test_response_is_limited_to_v8_tickers_and_one_year(self):
        today = date.today()
        for ticker in ("QQQ", "AAPL"):
            stock = Stock.objects.create(ticker=ticker, name=ticker)
            MomentumScore.objects.create(
                stock=stock,
                calculation_date=today,
                momentum_score=Decimal("1.000000"),
                period_start=today,
                period_end=today,
            )
        # The chart only reads the V8 cross-section: every ticker with a stored
        # bar.  QQQ is in it, AAPL is not.
        PriceData.objects.create(
            stock=Stock.objects.get(ticker="QQQ"),
            date=today,
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            volume=1000,
        )

        response = self.client.get(
            reverse("trading:api_momentum_data"), {"days": 4000}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        tickers = {
            entry["ticker"]
            for entries in payload.values()
            for entry in entries
        }
        self.assertEqual(tickers, {"QQQ"})


class JsonErrorContractTests(TestCase):
    def test_refresh_stock_failure_is_500_without_raw_exception_text(self):
        Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

        class _ExplodingClient:
            def fetch_stock_data(self, *args, **kwargs):
                raise RuntimeError("db-host-secret")

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_ExplodingClient(),
        ):
            response = self.client.post(
                reverse("trading:refresh_stock", args=["QQQ"])
            )

        self.assertEqual(response.status_code, 500)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertNotIn("db-host-secret", response.content.decode("utf-8"))

    def test_manual_cycle_failure_does_not_return_raw_exception_text(self):
        with patch(
            "trading.services.autotrader.AutoTraderService.run_cycle",
            side_effect=RuntimeError("db-host-secret user=admin"),
        ):
            response = self.client.post(
                reverse("trading:api_trigger_autotrade_cycle")
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertNotIn("db-host-secret", response.content.decode("utf-8"))
        self.assertNotIn("user=admin", response.content.decode("utf-8"))
        self.assertIn("server log", payload["error"])

    def test_refresh_stock_empty_provider_result_is_not_reported_as_success(self):
        # #110: both providers failing returns []; the UI must not go green.
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

        class _EmptyClient:
            def fetch_stock_data(self, *args, **kwargs):
                return []

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_EmptyClient(),
        ):
            response = self.client.post(
                reverse("trading:refresh_stock", args=["QQQ"])
            )

        self.assertEqual(response.status_code, 502)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertIn("both price providers failed", payload["error"])
        self.assertEqual(PriceData.objects.filter(stock=stock).count(), 0)

    def test_refresh_stock_empty_result_keeps_existing_bars(self):
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        PriceData.objects.create(
            stock=stock,
            date=date(2026, 11, 25),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )

        class _EmptyClient:
            def fetch_stock_data(self, *args, **kwargs):
                return []

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_EmptyClient(),
        ):
            response = self.client.post(
                reverse("trading:refresh_stock", args=["QQQ"])
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(PriceData.objects.filter(stock=stock).count(), 1)
        self.assertIn("left unchanged", response.json()["error"])

    def test_refresh_all_stocks_with_no_active_stocks_is_an_error(self):
        Stock.objects.create(ticker="ZZZI", name="Paused Ticker", is_active=False)

        response = self.client.post(reverse("trading:refresh_all_stocks"))

        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertIn("No active stocks", payload["error"])

    def test_refresh_all_stocks_empty_provider_result_is_an_error(self):
        Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust", is_active=True)

        class _EmptyClient:
            def fetch_stock_data(self, *args, **kwargs):
                return []

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_EmptyClient(),
        ):
            response = self.client.post(reverse("trading:refresh_all_stocks"))

        self.assertEqual(response.status_code, 502)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertIn("not started", payload["error"])

    def test_missing_portfolio_signal_execution_is_404(self):
        from trading.models import TradingSignal

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        # The signal must be in the V8 cross-section, else the buy is rejected
        # with a 400 before the portfolio lookup runs.
        PriceData.objects.create(
            stock=stock,
            date=date.today(),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            volume=1000,
        )
        signal = TradingSignal.objects.create(
            stock=stock,
            signal_date=date.today(),
            signal_type="BUY",
            target_quantity=1,
        )
        response = self.client.post(
            reverse("trading:execute_signal_trade", args=[signal.id]),
            {"portfolio_id": 999999},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.json()["success"])
