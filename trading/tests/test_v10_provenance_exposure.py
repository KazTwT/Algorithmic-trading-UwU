"""#185: expose the latest V10 bar provenance in the dashboard and health."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase
from trading.models import PriceData, Stock
from trading.services.engine_v10 import V10Engine
from trading.services.watchdog import check_system_health


class V10ProvenanceExposureTests(AuthenticatedTestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Provenance Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        day = date(2026, 11, 25)
        qqq = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=day,
            open_price=Decimal("100"),
            high=Decimal("101"),
            low=Decimal("99"),
            close=Decimal("100"),
            adjusted_close=Decimal("100"),
            volume=1000,
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=16 * 60,
        )
        tqqq = Stock.objects.create(ticker="TQQQ", name="ProShares TQQQ")
        PriceData.objects.create(
            stock=tqqq,
            date=date(2026, 11, 27),
            open_price=Decimal("50"),
            high=Decimal("51"),
            low=Decimal("49"),
            close=Decimal("50"),
            adjusted_close=Decimal("50"),
            volume=1000,
            session_kind=PriceData.SESSION_OVERNIGHT,
            close_minute_et=20 * 60,
        )

    def test_engine_reports_date_kind_minute_and_verified_flag(self):
        provenance = V10Engine(portfolio=self.portfolio).latest_provenance()

        self.assertTrue(provenance["QQQ"]["verified"])
        self.assertEqual(provenance["QQQ"]["session_kind"], "rth")
        self.assertEqual(provenance["QQQ"]["close_minute_et"], 16 * 60)
        self.assertFalse(provenance["TQQQ"]["verified"])
        self.assertEqual(provenance["TQQQ"]["session_kind"], "overnight")

    def test_dashboard_and_health_expose_provenance(self):
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        dashboard = response.context["v10_price_provenance"]
        self.assertTrue(dashboard["QQQ"]["verified"])
        self.assertFalse(dashboard["TQQQ"]["verified"])

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        self.assertIn("QQQ", health["v10_data"])
        self.assertTrue(health["v10_data"]["QQQ"]["verified"])
        self.assertFalse(health["v10_data"]["TQQQ"]["verified"])
