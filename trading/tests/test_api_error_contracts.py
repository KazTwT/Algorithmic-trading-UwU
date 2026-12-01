"""#75/#76: bounded momentum data and non-leaky JSON error contracts."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from trading.tests.support import AuthenticatedTestCase as TestCase

from trading.models import MomentumScore, Stock


class MomentumDataBoundTests(TestCase):
    def test_response_is_limited_to_v10_tickers_and_one_year(self):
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

    def test_missing_portfolio_signal_execution_is_404(self):
        from trading.models import TradingSignal

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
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
