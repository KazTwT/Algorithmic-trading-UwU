"""UI regressions for the V10.1 cockpit labels and responsive header."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.services.market_calendar import to_eastern_time


class V10DashboardLabelTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Never Synced Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_never_synced_portfolio_does_not_claim_just_now(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Never synced", content)
        self.assertNotIn("Just now", content)
        # Scope the negative assertion to the status element itself; base.html
        # legitimately uses "now" for an unrelated trade-age fallback.
        start = content.index('id="brokerSyncTimestamp"')
        element = content[start : start + 260]
        self.assertNotIn("Just now", element)

    def test_header_actions_wrap_and_keep_sync_visible_on_mobile(self):
        template = (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / "dashboard.html"
        ).read_text(encoding="utf-8")
        self.assertIn("flex-wrap: wrap", template)
        self.assertIn("@media (max-width: 575.98px)", template)
        self.assertIn(".exec-actions { width: 100%; }", template)

    def test_activity_grid_is_aggregated_in_sql(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from trading.models import AutomationLog, Stock
        from portfolio.models import Trade

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="FILLED",
        )
        AutomationLog.objects.create(
            action="CYCLE_RUN",
            status="SUCCESS",
            details="grid test",
        )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("trading:dashboard"))

        self.assertEqual(response.status_code, 200)
        grid = response.context["activity_grid"]
        self.assertEqual(grid[-1]["actions_count"], 2)
        self.assertTrue(
            any(
                "GROUP BY" in query["sql"].upper()
                for query in queries.captured_queries
            )
        )

    def test_warmup_history_is_data_pending_not_a_fabricated_risk_off(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        from django.core.cache import cache

        from trading.models import PriceData, Stock
        from trading.services.market_calendar import get_market_close_minute
        from trading.services.market_regime import get_display_regime

        end = date(2026, 12, 10)
        days = []
        cursor = end
        while len(days) < 100:
            if cursor.weekday() < 5:
                days.append(cursor)
            cursor -= timedelta(days=1)
        days.reverse()
        for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            PriceData.objects.bulk_create(
                [
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=Decimal("300.0000"),
                        high=Decimal("301.0000"),
                        low=Decimal("299.0000"),
                        close=Decimal("300.0000"),
                        adjusted_close=Decimal("300.0000"),
                        volume=1000,
                        session_kind=PriceData.SESSION_RTH,
                        close_minute_et=get_market_close_minute(day),
                    )
                    for day in days
                ]
            )
        cache.clear()

        with patch(
            "trading.services.market_calendar.expected_decision_session",
            return_value=end,
        ):
            payload = get_display_regime(
                calculation_date=end, strategy="v10"
            )

        self.assertEqual(payload["label"], "Data pending")
        self.assertEqual(payload["status"], "DATA_PENDING")
        self.assertIsNone(payload["qqq_close"])
        self.assertIsNone(payload["qqq_sma200"])
        self.assertIsNone(payload["qqq_vol20"])
        self.assertNotEqual(payload["target"], "BIL 100%")
        self.assertIn("Waiting for the V8 price panel", payload["description"])

    def test_sync_timestamp_is_rendered_in_eastern_time(self):
        """#60: the stored timestamp is UTC; the UI must shift it to ET."""
        dashboard = (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / "dashboard.html"
        ).read_text(encoding="utf-8")
        detail = (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / "portfolio_detail.html"
        ).read_text(encoding="utf-8")
        self.assertIn('timezone:"America/New_York"', dashboard)
        self.assertIn('timezone:"America/New_York"', detail)

    def test_sync_response_without_timestamp_never_uses_client_clock(self):
        """A partial sync must not relabel a never-synced book as 'just now'."""
        template = (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / "dashboard.html"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "data.last_synced_at || 'Never synced'",
            template,
        )
        self.assertNotIn("now.toTimeString()", template)

    def test_dashboard_sync_timestamp_includes_the_date(self):
        """#104: a three-day-old sync must not look like today's time."""
        synced_at = timezone.now() - timedelta(days=3)
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=synced_at
        )

        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        expected_date = to_eastern_time(synced_at).strftime("%Y-%m-%d")
        self.assertIn("Last Synced:", content)
        self.assertIn(expected_date, content)


class V10PortfolioDetailTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="V10 One Fund Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_detail_uses_v10_one_fund_language_instead_of_the_slot_matrix(self):
        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        for legacy in (
            "25-Holding Slot Architecture",
            "of 25 slots used",
            "Slot Grid (25)",
            "All 25 Slots",
            "Available Cash Slot",
            "Open slots are ready for momentum signals",
            "No Active Holdings in 25-Slot Matrix",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, content)
        self.assertIn("No active V8 position", content)
        self.assertIn("V8 holds cash until the next confirmed rebalance signal.", content)

    def test_detail_shows_the_never_synced_state(self):
        response = self.client.get(
            reverse("trading:portfolio_detail", args=[self.portfolio.id])
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Last Synced:", content)
        self.assertIn("Never synced", content)


class V10SignalsPageTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Signals Label Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_signals_page_no_data_is_pending_without_fake_telemetry(self):
        """A fresh DB with no QQQ/SPY bars must not render the legacy bull fallback."""
        from django.utils import timezone
        from trading.models import Stock, TradingSignal

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=2,
        )

        response = self.client.get(reverse("trading:trading_signals"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        payload = response.context["market_regime_data"]

        self.assertEqual(payload["label"], "Data pending")
        self.assertEqual(payload["status"], "DATA_PENDING")
        self.assertTrue(payload["data_stale"])
        self.assertFalse(payload["long_entry_allowed"])
        self.assertIsNone(payload["qqq_close"])
        self.assertIsNone(payload["qqq_sma200"])
        self.assertIsNone(payload["qqq_vol20_pct"])

        self.assertIn("Data pending", content)
        self.assertNotIn("Systematic Baseline", content)
        self.assertNotIn("<strong>$</strong>", content)
        self.assertNotIn("<strong>%</strong>", content)
        for signal in response.context["signals"]:
            self.assertIsNone(getattr(signal, "computed_target_price", None))
            self.assertIsNone(getattr(signal, "computed_stop_price", None))

    def test_float_latest_close_is_coerced_for_the_display_only(self):
        from unittest.mock import patch

        from django.utils import timezone
        from trading.models import PriceData, Stock, TradingSignal

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        # The signals page only lists names in the V8 cross-section, which is
        # every ticker with a stored bar.
        PriceData.objects.create(
            stock=stock,
            date=timezone.now().date(),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            volume=1000,
        )
        signal = TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=2,
            target_value=Decimal("0"),
        )

        with patch(
            "trading.views.get_latest_close_prices",
            return_value={stock.id: 100.0},
        ):
            response = self.client.get(reverse("trading:trading_signals"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["signals"][0].target_value, Decimal("200.00")
        )
        signal.refresh_from_db()
        self.assertEqual(signal.target_value, Decimal("0"))

    def test_signals_page_hides_non_v10_rows_without_deleting_them(self):
        """A GET must not purge the signal table; retired rows are hidden."""
        from django.utils import timezone
        from trading.models import Stock, TradingSignal

        legacy = Stock.objects.create(ticker="MSFT", name="Microsoft")
        TradingSignal.objects.create(
            stock=legacy,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=1,
        )

        response = self.client.get(reverse("trading:trading_signals"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(TradingSignal.objects.filter(stock=legacy).exists())
        self.assertNotIn(
            legacy.id,
            {signal.stock_id for signal in response.context["signals"]},
        )

    def test_signals_page_has_no_legacy_momentum_scanner_fields(self):
        response = self.client.get(reverse("trading:trading_signals"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        for legacy in (
            "Market Cap",
            "Momentum Ranking",
            "Quantitative Momentum Model",
            "Rank-Weighted Signals",
            "Legacy Display",
            "25-slot capacity",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, content)
        self.assertIn("V8 Regime Vote", content)
        self.assertIn("V8 Target Book", content)


class RetiredScannerSurfaceTests(TestCase):
    """#64/#65: the V10.1 UI/deploy must not seed or link the old scanner."""

    def test_sidebar_does_not_link_the_retired_momentum_scanner(self):
        base = (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / "base.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn("trading:momentum_scores", base)
        self.assertNotIn("Trend Strength", base)

    def test_deploy_script_does_not_seed_the_sp500_universe(self):
        script = (Path(settings.BASE_DIR) / "render_start.sh").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("update_stock_universe", script)
        # V10.1 was retired on 2026-12-25: the four-ETF rotation history is no
        # longer seeded at boot.
        self.assertNotIn("ensure_v10_history", script)


class V10SignalsRegressionTests(TestCase):
    """#8/#9/#14/#15: the V10.1 cockpit must not render retired scanner data."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Signals Regression Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_signals_page_is_free_of_retired_fields_and_fake_prices(self):
        from django.utils import timezone
        from trading.models import Stock, TradingSignal

        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=2,
        )

        response = self.client.get(reverse("trading:trading_signals"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        for legacy in (
            "Momentum Ranking",
            "Market Cap",
            "12-1M",
            "Systematic Baseline",
            "Bull Trend",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, content)
        for signal in response.context["signals"]:
            self.assertIsNone(getattr(signal, "computed_target_price", None))
            self.assertIsNone(getattr(signal, "computed_stop_price", None))

    def test_dashboard_header_wraps_on_mobile(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("flex-wrap: wrap", content)
        self.assertIn("@media (max-width: 575.98px)", content)
