"""UI-A11: a save that changes trading state asks first.

``Save changes`` on Settings can flip auto-trading, execution mode, the kill
switch and every risk limit in one POST, and ``Generate signals`` runs a full
cycle with ``force=True`` (which bypasses the auto-trading switch).  Both now
confirm before they fire:

* the settings form diffs every trading-affecting field against its value at
  page load and lists the changes in a ``window.confirm`` before posting;
* the Generate signals button carries a ``data-confirm`` naming the book, the
  pending counts and the fact that the cycle may place orders.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings, TradingSignal


def _v12_js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _trading_field_names() -> list[str]:
    js = _v12_js()
    block = js.split("var TRADING_FIELDS = {", 1)[1].split("};", 1)[0]
    return re.findall(r"^\s*([a-z_]+):", block, re.M)


class SettingsSaveConfirmTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="kaz", password="devpass123")
        self.client.force_login(self.user)
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )

    def test_every_field_in_the_js_diff_exists_in_the_settings_form(self):
        body = self.client.get(reverse("ui:settings")).content.decode()
        names = _trading_field_names()
        self.assertGreaterEqual(len(names), 20)
        for name in names:
            self.assertIn(f'name="{name}"', body, name)

    def test_the_diff_covers_the_high_impact_fields(self):
        names = set(_trading_field_names())
        for name in (
            "auto_trading_enabled",
            "execution_mode",
            "kill_switch_active",
            "strategy",
            "overnight_execution_mode",
            "max_portfolio_margin_ratio",
        ):
            self.assertIn(name, names)

    def test_save_confirms_before_posting_trading_changes(self):
        js = _v12_js()
        self.assertIn("Save these trading changes?", js)
        self.assertIn("tradingChanges()", js)
        self.assertIn("They apply to the next cycle.", js)
        # the confirm must gate the POST, not run after it
        submit_block = js.split("form.addEventListener('submit'", 1)[1]
        self.assertLess(
            submit_block.index("window.confirm("),
            submit_block.index("post(form.action"),
        )

    def test_high_impact_changes_explain_themselves(self):
        js = _v12_js()
        self.assertIn("the engine will place orders on its own schedule", js)
        self.assertIn("the engine stops placing orders on its own", js)
        self.assertIn("orders go to the connected broker account", js)
        self.assertIn("orders fill against the local ledger", js)
        self.assertIn("blocks every new order immediately", js)
        self.assertIn("new orders are allowed again", js)

    def test_reading_preferences_are_not_in_the_trading_diff(self):
        names = set(_trading_field_names())
        self.assertNotIn("developer_mode", names)
        self.assertNotIn("slippage_alert_cap_bps", names)


class GenerateSignalsConfirmTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="kaz", password="devpass123")
        self.client.force_login(self.user)
        self.book = Portfolio.objects.create(
            name="Core Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.user,
        )
        SystemSettings.objects.update_or_create(
            pk=1,
            defaults={
                "auto_trading_enabled": False,
                "auto_unpend_signals": True,
                "target_portfolio": self.book,
            },
        )
        self.stock = Stock.objects.create(ticker="AAPL", name="Apple")

    def _signal(self, kind: str, ticker: str = "AAPL"):
        stock = self.stock
        if ticker != "AAPL":
            stock = Stock.objects.create(ticker=ticker, name=ticker)
        return TradingSignal.objects.create(
            stock=stock,
            signal_date=date(2026, 12, 18),
            signal_type=kind,
            target_value=Decimal("1000.00"),
        )

    def _generate_button(self) -> str:
        body = self.client.get(reverse("ui:signals")).content.decode()
        match = re.search(
            r'<button[^>]*data-post="[^"]*generate[^"]*"[^>]*>', body, re.S
        )
        self.assertIsNotNone(match, "Generate signals button not found")
        return match.group(0)

    def test_generate_signals_confirms_with_counts_and_the_book(self):
        self._signal("BUY")
        self._signal("BUY", ticker="MSFT")
        self._signal("SELL", ticker="QQQ")

        button = self._generate_button()
        self.assertIn("data-confirm=", button)
        self.assertIn("Generate signals now?", button)
        self.assertIn("may place orders in Core Book", button)
        self.assertIn("3 pending signals (2 buy, 1 sell)", button)
        self.assertIn("will be replaced", button)

    def test_singular_count_reads_naturally(self):
        self._signal("BUY")
        button = self._generate_button()
        self.assertIn("1 pending signal (1 buy, 0 sell)", button)

    def test_confirm_says_pending_stay_queued_when_auto_unpend_is_off(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_unpend_signals = False
        settings_obj.save(update_fields=["auto_unpend_signals"])
        self._signal("BUY")

        button = self._generate_button()
        self.assertIn("stay queued", button)
        self.assertNotIn("will be replaced", button)

    def test_confirm_warns_even_when_auto_trading_is_off(self):
        # generate_signals calls run_cycle(force=True), which bypasses the
        # auto-trading switch — the confirm must not soften when it is off.
        settings_obj = SystemSettings.get_settings()
        self.assertFalse(settings_obj.auto_trading_enabled)
        button = self._generate_button()
        self.assertIn("may place orders", button)

    def test_confirm_falls_back_when_there_is_no_active_book(self):
        Portfolio.objects.all().delete()
        button = self._generate_button()
        self.assertIn("may place orders in the active book", button)
