"""The simulator date picker carries the stored history bounds."""

from datetime import date
from decimal import Decimal

from django.urls import reverse

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


class SimulatorDateInputBoundsTests(TestCase):
    """The date picker carries the stored range so the browser blocks bad dates."""

    def test_date_input_has_min_and_max_from_stored_history(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        enable_dev_tool(self.client)
        stock = Stock.objects.create(ticker="QQQ", name="QQQ ETF", sector="ETF")
        for day in (date(2026, 1, 2), date(2026, 1, 5)):
            PriceData.objects.create(
                stock=stock,
                date=day,
                open_price=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100"),
                adjusted_close=Decimal("100"),
                volume=1000,
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=960,
            )

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn('min="2026-01-02"', html)
        self.assertIn('max="2026-01-05"', html)
