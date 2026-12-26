from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from django.core.cache import cache
from django.urls import reverse

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


class ViewSmokeTests(TestCase):
    def test_dashboard_returns_200(self):
        resp = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_dashboard_trade_estimate_uses_v8_prices_not_a_legacy_table(self):
        stock, _ = Stock.objects.get_or_create(
            ticker="BIL", defaults={"name": "BIL", "sector": "ETF"}
        )
        PriceData.objects.create(
            stock=stock,
            date=date(2026, 11, 27),
            open_price=Decimal("91.60"),
            high=Decimal("91.70"),
            low=Decimal("91.50"),
            close=Decimal("91.67"),
            volume=1000,
        )
        body = self.client.get(reverse("trading:dashboard")).content.decode("utf-8")
        self.assertIn('"BIL": 91.67', body)
        # The old hardcoded equity table would estimate a BIL buy at $150.
        self.assertNotIn("'NVDA': 128.50", body)

    def test_dashboard_v8_prices_use_the_latest_close_resolver(self):
        qqq, _ = Stock.objects.get_or_create(
            ticker="QQQ", defaults={"name": "QQQ", "sector": "ETF"}
        )
        # The resolver only reads the V8 cross-section: a ticker with no stored
        # bar is not part of the universe the dashboard prices.
        PriceData.objects.create(
            stock=qqq,
            date=date(2026, 11, 27),
            open_price=Decimal("199.00"),
            high=Decimal("201.00"),
            low=Decimal("198.00"),
            close=Decimal("200.00"),
            volume=1000,
        )

        with patch(
            "trading.views.get_latest_close_prices",
            return_value={qqq.id: Decimal("200.00")},
        ) as resolver:
            response = self.client.get(reverse("trading:dashboard"))

        self.assertEqual(response.status_code, 200)
        v8_calls = [
            call for call in resolver.call_args_list if qqq.id in call.args[0]
        ]
        self.assertTrue(v8_calls)
        self.assertIn(b'"QQQ": 200.0', response.content)

    def test_settings_returns_200(self):
        resp = self.client.get(reverse("trading:settings"))
        self.assertEqual(resp.status_code, 200)

    def test_ui_simulator_returns_200(self):
        enable_dev_tool(self.client)
        resp = self.client.get(reverse("ui:simulator"))
        self.assertEqual(resp.status_code, 200)

    def test_ui_how_returns_200(self):
        resp = self.client.get(reverse("ui:how"))
        self.assertEqual(resp.status_code, 200)

    def test_retired_v10_pages_are_gone(self):
        # V10.1 was retired on 2026-12-25: the old how-it-works and simulator
        # routes must not resolve to anything.
        for name in ("how_it_works", "how_it_works_math", "simulator"):
            with self.subTest(route=name):
                with self.assertRaises(Exception):
                    reverse(f"trading:{name}")


class DisplayRegimeFreshnessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_stale_panel_is_labelled_and_disables_entries(self):
        from trading.services.market_regime import get_display_regime

        selection = SimpleNamespace(
            regime=0.75,
            weights={"TQQQ": 1.0},
            picks=["TQQQ"],
            gross_weight=1.0,
            vol_scale=1.0,
            cap_scale=1.0,
            realised_vol=0.2,
            ranked=["TQQQ"],
        )

        class FakeEngine:
            last_error = ""
            last_replay = None
            universe_size = 1
            config = SimpleNamespace(
                top_n=4,
                rebal=7,
                vol_look=20,
                target_vol=0.2,
                gross_ceiling=3.5,
                windows=(20, 50, 100),
                caps=(),
            )

            def load_panel(self):
                return SimpleNamespace(dates=[pd.Timestamp("2026-11-20")])

            def selection(self, panel):
                return selection

            def load_references(self, dates):
                return {}

            def rebalance_grid_offset(self, panel):
                return None

        with (
            patch(
                "trading.services.engine_v8.V8Engine",
                FakeEngine,
            ),
            patch(
                "trading.services.market_calendar.expected_decision_session",
                return_value=date(2026, 11, 27),
            ),
        ):
            payload = get_display_regime()

        self.assertTrue(payload["data_stale"])
        self.assertFalse(payload["long_entry_allowed"])
        self.assertIn("Data stale", payload["description"])
        self.assertEqual(payload["expected_session"], "2026-11-27")
