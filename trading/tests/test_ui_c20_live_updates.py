"""UI-C20: live refresh for trading events.

The v12 pages are rendered once.  Fills, open orders, pending signals, the
activity feed and the topbar status pill used to stay frozen until a manual
reload, so ``/ui/live/`` returns a small snapshot and ``v12.js`` polls it:

* the snapshot is scoped to the active account and is read-only;
* a ``fingerprint`` moves when a fill, order, signal, activity row or the
  status pill changes, so the client compares one string;
* the toast is a polite live region outside every form and modal, sits below
  the modal layer, and never reloads the page on its own;
* the poll pauses while the tab is hidden and gives up after two failures,
  leaving the page on manual refresh with a visible notice.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from portfolio.models import Portfolio, Trade
from trading.models import AutomationLog, Stock, SystemSettings, TradingSignal
from trading.tests.support import AuthenticatedTestCase as TestCase


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _book(name: str = "Live Book") -> Portfolio:
    return Portfolio.objects.create(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


def _stock(ticker: str = "AAPL") -> Stock:
    return Stock.objects.create(
        ticker=ticker, name=f"{ticker} Inc", sector="Tech", is_active=True
    )


def _trade(portfolio, stock, **kwargs) -> Trade:
    defaults = {
        "trade_type": "BUY",
        "quantity": Decimal("10"),
        "price": Decimal("100.00"),
        "filled_price": Decimal("101.25"),
        "status": "FILLED",
    }
    defaults.update(kwargs)
    return Trade.objects.create(portfolio=portfolio, stock=stock, **defaults)


class LiveEndpointTests(TestCase):
    def setUp(self):
        self.book = _book()
        self.stock = _stock()
        session = self.client.session
        session["active_account_id"] = self.book.pk
        session.save()

    def _get(self):
        response = self.client.get(reverse("ui:live"))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_live_endpoint_requires_login(self):
        response = Client().get(reverse("ui:live"))
        self.assertEqual(response.status_code, 302)

    def test_live_endpoint_rejects_post(self):
        self.assertEqual(self.client.post(reverse("ui:live")).status_code, 405)

    def test_snapshot_has_the_expected_shape(self):
        data = self._get()
        for key in (
            "fingerprint",
            "as_of",
            "account",
            "last_fill",
            "open_orders",
            "pending_signals",
            "activity",
            "status",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["account"]["id"], self.book.pk)
        self.assertEqual(data["account"]["name"], self.book.name)
        self.assertIn(data["status"]["tone"], ("ok", "warn", "bad"))

    def test_last_fill_is_the_newest_filled_trade_of_the_active_account(self):
        _trade(self.book, self.stock, filled_price=Decimal("101.25"))
        newer = _trade(
            self.book,
            self.stock,
            trade_type="SELL",
            quantity=Decimal("4"),
            filled_price=Decimal("110.50"),
        )
        # an open order is not a fill
        _trade(self.book, self.stock, status="PENDING", filled_price=None)
        data = self._get()
        self.assertEqual(data["last_fill"]["id"], newer.id)
        self.assertEqual(data["last_fill"]["side"], "SELL")
        self.assertEqual(data["last_fill"]["ticker"], "AAPL")
        self.assertIn("Sell 4 AAPL", data["last_fill"]["text"])
        self.assertIn("$110.50", data["last_fill"]["text"])

    def test_last_fill_ignores_another_account(self):
        other = _book("Other Book")
        _trade(other, self.stock, filled_price=Decimal("99.00"))
        data = self._get()
        self.assertIsNone(data["last_fill"])

    def test_open_orders_counts_only_open_statuses(self):
        _trade(self.book, self.stock, status="PENDING", filled_price=None)
        _trade(self.book, self.stock, status="SUBMITTED", filled_price=None)
        _trade(self.book, self.stock, status="FILLED")
        _trade(self.book, self.stock, status="CANCELLED", filled_price=None)
        self.assertEqual(self._get()["open_orders"], 2)

    def test_pending_signals_counts_unexecuted_rows(self):
        TradingSignal.objects.create(
            stock=self.stock, signal_date=date(2026, 12, 22), signal_type="BUY"
        )
        TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date(2026, 12, 22),
            signal_type="SELL",
            is_executed=True,
        )
        self.assertEqual(self._get()["pending_signals"], 1)

    def test_activity_is_the_latest_log_row(self):
        AutomationLog.objects.create(
            action="CYCLE_RUN", status="SUCCESS", details="Cycle complete"
        )
        latest = AutomationLog.objects.create(
            action="ORDER_EXEC", status="SUCCESS", details="Bought 10 AAPL"
        )
        data = self._get()
        self.assertEqual(data["activity"]["id"], latest.id)
        self.assertEqual(data["activity"]["event"], "Order Execution")
        self.assertEqual(data["activity"]["detail"], "Bought 10 AAPL")

    def test_fingerprint_moves_when_a_fill_lands(self):
        before = self._get()["fingerprint"]
        _trade(self.book, self.stock)
        after = self._get()["fingerprint"]
        self.assertNotEqual(before, after)

    def test_fingerprint_is_stable_without_changes(self):
        _trade(self.book, self.stock)
        self.assertEqual(self._get()["fingerprint"], self._get()["fingerprint"])

    def test_status_mirrors_the_topbar_pill(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.kill_switch_active = True
        settings_obj.save(update_fields=["kill_switch_active"])
        data = self._get()
        self.assertEqual(data["status"]["label"], "Halted")
        self.assertEqual(data["status"]["tone"], "bad")

    def test_no_account_returns_an_empty_snapshot(self):
        Portfolio.objects.all().delete()
        data = self._get()
        self.assertIsNone(data["account"])
        self.assertIsNone(data["last_fill"])
        self.assertEqual(data["open_orders"], 0)

    def test_a_poll_is_read_only(self):
        _trade(self.book, self.stock)
        before = (
            Trade.objects.count(),
            TradingSignal.objects.count(),
            AutomationLog.objects.count(),
            Portfolio.objects.get(pk=self.book.pk).total_value,
        )
        self._get()
        after = (
            Trade.objects.count(),
            TradingSignal.objects.count(),
            AutomationLog.objects.count(),
            Portfolio.objects.get(pk=self.book.pk).total_value,
        )
        self.assertEqual(before, after)

    def test_a_poll_stays_cheap(self):
        _trade(self.book, self.stock)
        with CaptureQueriesContext(connection) as queries:
            self._get()
        self.assertLessEqual(len(queries.captured_queries), 12)


class LiveHooksTests(TestCase):
    def setUp(self):
        self.book = _book()
        session = self.client.session
        session["active_account_id"] = self.book.pk
        session.save()
        self.body = self.client.get(reverse("ui:desk")).content.decode("utf-8")

    def test_desk_page_ships_the_live_hooks(self):
        self.assertIn(f'data-live-url="{reverse("ui:live")}"', self.body)
        self.assertIn("data-live-interval=", self.body)
        self.assertIn("data-live-msg", self.body)
        self.assertIn("data-live-reload", self.body)
        self.assertIn("data-live-dismiss", self.body)

    def test_toast_is_outside_every_form_and_modal(self):
        at = self.body.index('id="live-toast"')
        self.assertEqual(
            self.body[:at].count("<form"),
            self.body[:at].count("</form>"),
            "the live toast must not sit inside a form",
        )
        self.assertGreater(at, self.body.rindex('class="modal"'))

    def test_toast_message_is_a_polite_live_region(self):
        at = self.body.index('id="live-toast"')
        block = self.body[at : self.body.index("</div>", at)]
        self.assertIn('role="status"', block)
        self.assertIn('aria-live="polite"', block)
        # the buttons stay outside the live region so a screen reader does not
        # read them as part of the announcement
        msg_at = block.index("data-live-msg")
        self.assertLess(msg_at, block.index("data-live-reload"))

    def test_status_pill_has_a_label_hook(self):
        self.assertIn("data-status-label", self.body)

    def test_toast_sits_below_the_modal_layer(self):
        css = _asset("v12.css")
        toast = css.split(".live-toast{", 1)[1].split("}", 1)[0]
        modal = css.split(".modal{", 1)[1].split("}", 1)[0]
        toast_z = int(toast.split("z-index:", 1)[1].split(";", 1)[0])
        modal_z = int(modal.split("z-index:", 1)[1].split(";", 1)[0])
        self.assertLess(toast_z, modal_z)

    def test_toast_is_hidden_until_a_change_lands(self):
        self.assertIn('id="live-toast" hidden', self.body)
        css = _asset("v12.css")
        self.assertIn(".live-toast[hidden]{display:none}", css)

    def test_script_polls_pauses_and_falls_back(self):
        js = _asset("v12.js")
        section = js.split("/* ---------- 9. live updates", 1)[1]
        self.assertIn("data-live-url", section)
        self.assertIn("setInterval", section)
        self.assertIn("visibilitychange", section)
        self.assertIn("document.hidden", section)
        self.assertIn("data-status-label", section)
        self.assertIn("Live updates paused", section)
        self.assertIn("failures >= 2", section)

    def test_script_never_reloads_on_its_own(self):
        js = _asset("v12.js")
        section = js.split("/* ---------- 9. live updates", 1)[1]
        self.assertEqual(section.count("location.reload"), 1)
        line = [ln for ln in section.splitlines() if "location.reload" in ln][0]
        self.assertIn("addEventListener('click'", line)

    def test_poll_interval_is_not_aggressive(self):
        at = self.body.index("data-live-interval=")
        value = self.body[at:].split('"', 2)[1]
        self.assertGreaterEqual(int(value), 15000)
