from decimal import Decimal
from django.test import Client
from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse
from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings


class UIViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="UI Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def tearDown(self):
        from django.core.cache import cache

        cache.delete("system_settings_singleton")

    def test_personal_portfolio_url_resolves_200(self):
        """Verifies /personal-portfolio/ returns HTTP 200 and resolves to home_portfolio view."""
        response = self.client.get("/legacy/personal-portfolio/")
        self.assertEqual(response.status_code, 200)

    def test_dashboard_renders_authentic_empty_state_without_fake_stocks(self):
        """When positions is empty, dashboard renders clean empty state and no fake holdings table."""
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Authentic empty state text should be rendered
        self.assertIn("No open positions held", content)
        # Should not have fake table mockup rows with COST, SMCI, LLY as fallback positions
        self.assertNotIn("<td><span class=\"ticker-symbol\">SMCI</span>", content)
        self.assertNotIn("<td><span class=\"ticker-symbol\">COST</span>", content)

    def test_accessible_toast_container_present(self):
        """Verifies base template contains accessible toast notification container with aria attributes."""
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="appToastContainer"', content)
        self.assertIn('role="alert"', content)
        self.assertIn('aria-live="assertive"', content)

    def test_dashboard_with_active_position(self):
        """Verifies dashboard renders live active positions cleanly in position cards."""
        stock = Stock.objects.create(
            ticker="TSLA",
            name="Tesla Inc",
            latest_close_price=Decimal("250.00"),
            is_active=True,
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=15,
            average_cost=Decimal("240.00"),
            current_price=Decimal("250.00"),
            current_value=Decimal("3750.00"),
            unrealized_pnl=Decimal("150.00"),
            unrealized_pnl_percent=Decimal("4.17"),
        )
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("TSLA", content)
        self.assertIn("$3750.00", content)

    def test_dashboard_does_not_invent_a_win_rate_without_closed_trades(self):
        """A missing realised win rate must render as missing, not as a fake 68.5%."""
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["win_rate"])
        self.assertNotIn("68.5%", response.content.decode("utf-8"))

    def test_dashboard_does_not_invent_signal_rows_when_queue_is_empty(self):
        """An empty signal queue must render an empty state, not demo tickers."""
        from django.core.cache import cache

        cache.clear()
        response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("No active signals.", content)
        for ticker in ("NVDA", "AMD", "AVGO", "CRWD"):
            self.assertNotIn(f'<span class="ticker-symbol">{ticker}</span>', content)

    def test_portfolio_detail_contains_manual_order_modal_and_names(self):
        """Verifies portfolio detail page renders manual trade modal with proper input names and JS trigger."""
        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="manualTradeModal"', content)
        self.assertIn('openManualTradeModal()', content)
        self.assertIn('name="ticker"', content)
        self.assertIn('name="trade_type"', content)
        self.assertIn('name="order_type"', content)
        self.assertIn('name="quantity"', content)
        self.assertIn('bootstrap.Modal.getOrCreateInstance', content)

    def test_portfolio_detail_shows_why_for_each_trade(self):
        """Each recent trade in the ledger carries the strategy reason that triggered it."""
        from django.utils import timezone
        from portfolio.models import Trade
        from trading.models import TradingSignal

        stock = Stock.objects.create(
            ticker="MSFT", name="Microsoft", latest_close_price=Decimal("400.00"), is_active=True
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            reason="[V10.1 Rotation] Target TQQQ 100% Position Cap: $5,000.00",
        )
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("400.00"),
            status="FILLED",
        )

        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        trade = response.context["recent_trades"][0]
        self.assertIn("Target TQQQ 100%", trade.why)
        self.assertContains(response, "Target TQQQ 100%")

    def test_trade_why_prefers_matching_side_signal(self):
        """A SELL trade is explained by the exit signal, not a newer entry signal."""
        from django.utils import timezone
        from portfolio.models import Trade
        from trading.models import TradingSignal

        stock = Stock.objects.create(
            ticker="XOM", name="Exxon Mobil", latest_close_price=Decimal("110.00"), is_active=True
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="SELL",
            reason="Exit reason: trailing stop hit",
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            reason="Entry reason: rank score 88",
        )
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            order_type="MARKET",
            quantity=5,
            price=Decimal("110.00"),
            status="FILLED",
        )

        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        trade = response.context["recent_trades"][0]
        self.assertEqual(trade.why, "Exit reason: trailing stop hit")

    def test_signals_empty_state_explains_last_engine_run(self):
        """When V10.1 trades nothing, the queue says why instead of implying the engine never ran."""
        from trading.models import AutomationLog

        AutomationLog.objects.create(
            action="CYCLE_RUN",
            status="SUCCESS",
            details="[Strategy V10.1] Cycle complete: 0 sold, 0 bought. Regime: CHOPPY.",
        )
        response = self.client.get(reverse("trading:trading_signals"))
        self.assertContains(response, "Cycle complete: 0 sold, 0 bought")
        self.assertContains(response, "Regime: CHOPPY")

    def test_portfolio_header_shows_configured_per_stock_cap(self):
        """The header must show the real max_capital_per_stock, not a hardcoded $5,000."""
        self.settings.max_capital_per_stock = Decimal("12345.00")
        self.settings.save()

        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertContains(response, "Max $12,345 / Stock")
        self.assertNotContains(response, "Max $5,000 / Stock")

    def test_portfolio_detail_holding_counter_matches_positions(self):
        """The holdings badge counts real positions in the V10.1 one-fund book."""
        stock = Stock.objects.create(
            ticker="ABBV", name="AbbVie Inc.", latest_close_price=Decimal("289.39"), is_active=True
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=37,
            average_cost=Decimal("268.58"),
            current_price=Decimal("289.39"),
            current_value=Decimal("10707.43"),
        )

        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertContains(response, "1 active position")
        self.assertNotContains(response, "of 25 slots used")

    def test_universe_contains_add_stock_modal_and_names(self):
        """Verifies universe page renders add stock modal with proper input names and JS trigger."""
        url = reverse("trading:universe")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="addStockModal"', content)
        self.assertIn('openAddStockModal()', content)
        self.assertIn('name="tickers"', content)
        self.assertIn('bootstrap.Modal.getOrCreateInstance', content)

    def test_save_settings_ajax_persists_to_database(self):
        """Verifies POST /settings/save/ updates SystemSettings and persists in database."""
        url = reverse("trading:save_settings")
        response = self.client.post(
            url,
            {
                "max_capital_per_stock": "7500.00",
                "max_signals": "15",
                "strategy": "v8",
                "execution_interval_minutes": "30",
                "execution_mode": "paper",
                "stop_loss_pct": "3.50",
                "profit_target_pct": "8.00",
                "auto_trading_enabled": "true",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        # Verify database update
        s = SystemSettings.get_settings()
        self.assertEqual(s.max_capital_per_stock, Decimal("7500.00"))
        self.assertEqual(s.max_signals, 15)
        self.assertEqual(s.execution_interval_minutes, 30)
        self.assertEqual(s.stop_loss_pct, Decimal("3.50"))
        self.assertEqual(s.profit_target_pct, Decimal("8.00"))
        self.assertTrue(s.auto_trading_enabled)

        # V8 is the only engine left (V10.1 retired 2026-12-25); an unknown
        # strategy must not overwrite it.
        res2 = self.client.post(
            url,
            {"strategy": "v6"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res2.status_code, 200)
        s.refresh_from_db()
        self.assertEqual(s.strategy, "v8")

        # The retired engine cannot be selected back in either.
        res3 = self.client.post(
            url,
            {"strategy": "v10"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res3.status_code, 200)
        s.refresh_from_db()
        self.assertEqual(s.strategy, "v8")

    def test_broker_error_does_not_fake_filled_trade(self):
        """When in broker mode and connected, a broker error must be returned to the user and never fake a paper fill."""
        from unittest.mock import patch, MagicMock
        from trading.services.order_router import get_order_router
        from portfolio.models import Trade

        self.settings.execution_mode = "broker"
        self.settings.save()

        self.portfolio.snaptrade_user_id = "test_user"
        self.portfolio.snaptrade_account_id = "test_account"
        self.portfolio.snaptrade_user_secret = "test_secret"
        self.portfolio.save()

        stock = Stock.objects.create(ticker="XOM", name="Exxon Mobil", is_active=True)
        from trading.models import PriceData
        from django.utils import timezone
        PriceData.objects.create(
            stock=stock, date=timezone.now().date(), open_price=Decimal("160.00"),
            high=Decimal("160.00"), low=Decimal("160.00"), close=Decimal("160.00"),
            volume=1_000_000,
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=1,
            average_cost=Decimal("165.00"),
            current_price=Decimal("160.00"),
        )

        mock_executor = MagicMock()
        mock_executor.place_advanced_order.side_effect = Exception("insufficient qty available for order (held for orders)")

        with patch("trading.services.order_router._get_broker_executor", return_value=mock_executor):
            url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
            response = self.client.post(
                url,
                {"ticker": "XOM", "trade_type": "SELL", "quantity": "1", "order_type": "MARKET"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 400)
            data = response.json()
            self.assertFalse(data.get("success"))
            # #213: the broker error is surfaced as a safe, useful message; the
            # raw broker/driver text must never reach the operator JSON.
            self.assertIn("could not release the shares", data.get("error", ""))
            self.assertNotIn(
                "insufficient qty available for order", data.get("error", "")
            )

            # Verify NO filled trade was created (no phantom paper fill)
            self.assertFalse(Trade.objects.filter(portfolio=self.portfolio, stock=stock, status="FILLED").exists())

    def test_panic_liquidate_cancels_conflicting_open_orders(self):
        """Liquidating a position must cancel existing open stop-loss/limit orders to free held shares on broker."""
        from trading.services.order_router import get_order_router
        from portfolio.models import Trade

        stock = Stock.objects.create(ticker="CVX", name="Chevron", latest_close_price=Decimal("150.00"), is_active=True)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=2,
            average_cost=Decimal("150.00"),
            current_price=Decimal("150.00"),
        )

        # Existing open stop-loss order reserving shares
        open_stop = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            order_type="STOP",
            quantity=2,
            stop_price=Decimal("140.00"),
            status="SUBMITTED",
        )

        router = get_order_router(self.portfolio)
        liquidated_trade = router.panic_liquidate(stock, portfolio=self.portfolio)

        self.assertIsNotNone(liquidated_trade)
        open_stop.refresh_from_db()
        self.assertEqual(open_stop.status, "CANCELLED")

    def test_liquidate_all_cancels_orphan_orders_and_reports_completion(self):
        """#132/#133: a flat book with a resting SELL still cancels it, and the UI response is truthful."""
        from portfolio.models import Trade

        stock = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.50"),
            is_active=True,
        )
        orphan = Trade.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="SELL",
            order_type="STOP",
            quantity=5,
            stop_price=Decimal("90.00"),
            status="SUBMITTED",
        )

        response = self.client.post(
            reverse(
                "trading:liquidate_all_positions",
                args=[self.portfolio.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertTrue(payload["complete"])
        self.assertEqual(payload["cancel_failures"], [])
        self.assertEqual(payload["remaining_open_orders"], [])
        orphan.refresh_from_db()
        self.assertEqual(orphan.status, "CANCELLED")

    def test_rename_portfolio_ajax_persists_to_database(self):
        """Verifies POST /portfolio/<id>/rename/ updates Portfolio name and persists in database."""
        url = reverse("trading:rename_portfolio", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(
            url,
            {
                "name": "Renamed Alpha Titan",
                "description": "Updated description for systematic strategy",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.name, "Renamed Alpha Titan")
        self.assertEqual(self.portfolio.description, "Updated description for systematic strategy")

    def test_add_custom_stock_persists_to_database(self):
        """Verifies POST /universe/add/ adds ticker to database."""
        from datetime import date
        from unittest.mock import patch

        class _Client:
            def fetch_stock_data(self, ticker, *args, **kwargs):
                return [
                    {
                        "date": date(2026, 11, 25),
                        "open": 100.0,
                        "high": 101.0,
                        "low": 99.0,
                        "close": 100.0,
                        "volume": 1000,
                    }
                ]

        url = reverse("trading:add_custom_stock")
        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_Client(),
        ):
            response = self.client.post(
                url,
                {"tickers": "AAPL, GOOGL"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        self.assertTrue(Stock.objects.filter(ticker="AAPL").exists())
        self.assertTrue(Stock.objects.filter(ticker="GOOGL").exists())


class UICreateAccountTests(TestCase):
    """The rail's "New account" button must not leave the v12 shell.

    It used to point at ``trading:create_portfolio``, which renders a legacy
    template -- so the one action on the new UI dropped the user back into the
    old one.  ``ui:create_account`` is the same creation path with a redirect
    back to the desk.
    """

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.save()

    def tearDown(self):
        from django.core.cache import cache

        cache.delete("system_settings_singleton")

    def test_create_redirects_back_into_the_new_ui(self):
        response = self.client.post(
            reverse("ui:create_account"), {"name": "Second Book"}
        )
        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get(name="Second Book")
        self.assertEqual(
            response.url, f"{reverse('ui:desk')}?created={book.id}"
        )
        self.assertTrue(Portfolio.objects.filter(name="Second Book").exists())

    def test_create_disables_auto_trading_and_targets_the_new_book(self):
        self.client.post(reverse("ui:create_account"), {"name": "Third Book"})
        book = Portfolio.objects.get(name="Third Book")
        settings_obj = SystemSettings.get_settings()
        self.assertFalse(settings_obj.auto_trading_enabled)
        self.assertEqual(settings_obj.target_portfolio_id, book.id)

    def test_create_defaults_capital_and_dedupes_the_name(self):
        self.client.post(reverse("ui:create_account"), {"name": "Dup"})
        self.client.post(reverse("ui:create_account"), {"name": "Dup"})
        self.assertEqual(Portfolio.objects.filter(name__startswith="Dup").count(), 2)
        first = Portfolio.objects.filter(name="Dup").first()
        self.assertEqual(first.initial_cash, Decimal("100000.00"))

    def test_create_rejects_get(self):
        self.assertEqual(
            self.client.get(reverse("ui:create_account")).status_code, 405
        )

    def test_desk_page_posts_to_the_new_route(self):
        body = self.client.get(reverse("ui:desk")).content.decode()
        self.assertIn(reverse("ui:create_account"), body)
        self.assertNotIn("/portfolio/create/", body)
