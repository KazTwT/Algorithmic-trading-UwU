"""UI-B15: backend actions that had no control on the v12 pages.

The routes existed but the pages never offered them: universe add / discover /
remove, signals execute-all / execute-all-sells / rebalance / clear-pending,
ticker search and pagination, simulator random date and reopening a saved run.
These tests pin the controls, their confirmations and the counts they show.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SimulationRun, Stock, TradingSignal
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _stock(ticker: str, *, active: bool = True) -> Stock:
    return Stock.objects.create(
        ticker=ticker, name=f"{ticker} Inc", sector="Technology", is_active=active
    )


def _signal(stock: Stock, *, kind: str = "BUY", executed: bool = False) -> TradingSignal:
    return TradingSignal.objects.create(
        stock=stock,
        signal_date=date(2026, 12, 20),
        signal_type=kind,
        is_executed=executed,
        executed_at=None,
    )


def _book(name: str = "Book A") -> Portfolio:
    return Portfolio.objects.create(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


class UniverseActionTests(TestCase):
    def setUp(self):
        self.plain = _stock("AAA")
        self.locked = _stock("SPY")
        self.html = self.client.get(reverse("ui:universe")).content.decode("utf-8")

    def test_add_form_posts_to_the_add_endpoint(self):
        self.assertIn('data-post-form', self.html)
        self.assertIn(f'action="{reverse("trading:add_custom_stock")}"', self.html)
        self.assertIn('name="tickers"', self.html)

    def test_discover_button_carries_the_discover_url(self):
        self.assertIn(
            f'data-discover="{reverse("trading:discover_market_momentum")}"',
            self.html,
        )
        self.assertIn('id="discover-panel"', self.html)
        self.assertIn('id="discover-add"', self.html)

    def test_every_removable_row_offers_its_delete_url(self):
        self.assertIn(
            f'data-post="{reverse("trading:delete_stock", args=["AAA"])}"',
            self.html,
        )

    def test_reference_asset_rows_are_locked_not_removable(self):
        row = self.html.split(">SPY<", 1)[1].split("</tr>", 1)[0]
        self.assertIn("Locked", row)
        self.assertNotIn("delete", row.lower())

    def test_tracked_tickers_are_embedded_for_the_discover_panel(self):
        match = re.search(
            r'<script id="tracked-tickers" type="application/json">(.*?)</script>',
            self.html,
            re.S,
        )
        self.assertIsNotNone(match)
        self.assertEqual(sorted(json.loads(match.group(1))), ["AAA", "SPY"])


class SignalsActionTests(TestCase):
    def setUp(self):
        self.book = _book()
        self.stock = _stock("AAA")

    def _get(self, **params):
        url = reverse("ui:signals")
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        return self.client.get(url).content.decode("utf-8")

    def test_batch_buttons_post_the_active_portfolio_id(self):
        _signal(self.stock, kind="BUY")
        _signal(self.stock, kind="SELL")
        html = self._get()
        for name in (
            "trading:execute_all_signals",
            "trading:execute_all_sells",
            "trading:execute_all_rebalance",
        ):
            self.assertIn(f'data-post="{reverse(name)}"', html)
        self.assertIn(f'data-post-body="portfolio_id={self.book.id}"', html)

    def test_batch_buttons_are_disabled_when_the_queue_is_empty(self):
        html = self._get()
        for name in (
            "trading:execute_all_signals",
            "trading:execute_all_sells",
            "trading:execute_all_rebalance",
        ):
            block = html.split(f'data-post="{reverse(name)}"', 1)[1].split(">", 1)[0]
            self.assertIn("disabled", block)

    def test_clear_pending_button_is_offered_with_a_confirm(self):
        _signal(self.stock)
        html = self._get()
        self.assertIn(f'data-post="{reverse("trading:delete_pending_signals")}"', html)
        self.assertIn("Delete all 1 pending signal", html)

    def test_ticker_search_input_is_present(self):
        self.assertIn('data-filter="signals"', self._get())

    def test_counts_are_totals_not_the_rendered_slice(self):
        for _ in range(55):
            _signal(self.stock)
        html = self._get()
        self.assertIn("55 open", html)
        self.assertIn("Showing 50 of 55 pending", html)
        self.assertIn("pending_limit=100", html)

    def test_show_more_raises_the_page_size(self):
        for _ in range(55):
            _signal(self.stock)
        html = self._get(pending_limit=100)
        self.assertNotIn("Showing 50 of 55 pending", html)
        self.assertEqual(html.count('data-name="aaa"'), 55)

    def test_show_more_link_is_absent_when_everything_fits(self):
        _signal(self.stock)
        self.assertNotIn("Show ", self._get())

    def test_clear_pending_keeps_executed_history(self):
        _signal(self.stock, executed=False)
        _signal(self.stock, executed=True)
        response = self.client.post(reverse("trading:delete_pending_signals"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TradingSignal.objects.filter(is_executed=False).count(), 0)
        self.assertEqual(TradingSignal.objects.filter(is_executed=True).count(), 1)


class SimulatorActionTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.run = SimulationRun.objects.create(
            name="Sim 1",
            strategy="v10",
            start_date=date(2026, 1, 5),
            end_date=date(2026, 3, 5),
            duration_days=40,
            initial_capital=Decimal("100000.00"),
            final_equity=Decimal("110000.00"),
            total_return_pct=Decimal("10.00"),
            benchmark_return_pct=Decimal("4.00"),
            win_rate_pct=Decimal("50.00"),
            total_trades=2,
            winning_trades=1,
            losing_trades=1,
            max_drawdown_pct=Decimal("5.00"),
            equity_curve_json=json.dumps(
                [
                    {"date": "2026-01-05", "equity": 100000.0},
                    {"date": "2026-03-05", "equity": 110000.0},
                ]
            ),
            trade_log_json=json.dumps([]),
        )

    def test_random_date_button_carries_the_endpoint(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")
        self.assertIn(
            f'data-random-date="{reverse("trading:api_random_simulation_date")}"',
            html,
        )

    def test_saved_run_row_offers_open(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")
        self.assertIn(
            f'data-open-run="{reverse("ui:simulator_run", args=[self.run.id])}"',
            html,
        )

    def test_saved_run_endpoint_returns_the_result_shape(self):
        response = self.client.get(
            reverse("ui:simulator_run", args=[self.run.id])
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        result = payload["result"]
        self.assertEqual(result["final_equity"], 110000.0)
        self.assertEqual(result["total_return_pct"], 10.0)
        self.assertEqual(result["alpha_pct"], 6.0)
        self.assertEqual(result["duration_days"], 40)
        self.assertEqual(len(result["equity_curve"]), 2)
        # A stored run keeps no ratios; the page prints a dash, not 0.00.
        self.assertIsNone(result["sharpe"])
        self.assertIsNone(result["sortino_ratio"])
        self.assertIsNotNone(result["cagr_pct"])

    def test_saved_run_endpoint_404s_for_a_missing_run(self):
        response = self.client.get(reverse("ui:simulator_run", args=[999999]))
        self.assertEqual(response.status_code, 404)
