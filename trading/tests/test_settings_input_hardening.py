"""Hardening for operator-supplied numbers on the settings and account forms.

Three failure modes are covered:

* a finite number that overflows the ``SystemSettings`` column saves fine and
  then raises ``InvalidOperation`` on the next read, bricking every page that
  touches the settings row;
* ``Decimal("NaN")`` / ``Decimal("Infinity")`` pass ``_dec`` and land in a
  money column;
* a partial settings POST that merely mentions ``strategy`` used to rewrite the
  four switches that are absent from it (unchecked checkboxes are not posted),
  and a stale settings page could clear a kill switch that engaged after it
  loaded.
"""

from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.risk_manager import get_risk_manager
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import _dec


class CreateAccountCashTests(TestCase):
    def _create(self, cash):
        return self.client.post(
            reverse("ui:create_account"),
            {"kind": "paper", "name": "Probe Book", "initial_cash": cash},
        )

    def test_overflowing_cash_falls_back_to_the_default(self):
        response = self._create("1e999")

        self.assertEqual(response.status_code, 302)
        book = Portfolio.objects.get(name="Probe Book")
        self.assertEqual(book.initial_cash, Decimal("100000.00"))
        # The book must stay readable: an overflowing column would 500 here.
        self.assertEqual(self.client.get(reverse("ui:desk")).status_code, 200)

    def test_non_finite_cash_falls_back_to_the_default(self):
        for raw in ("NaN", "Infinity", "-Infinity", "sNaN"):
            Portfolio.objects.all().delete()
            response = self._create(raw)
            self.assertEqual(response.status_code, 302, raw)
            book = Portfolio.objects.get(name="Probe Book")
            self.assertEqual(book.initial_cash, Decimal("100000.00"), raw)

    def test_cash_is_quantised_to_cents(self):
        self._create("25000.129")

        book = Portfolio.objects.get(name="Probe Book")
        self.assertEqual(book.initial_cash, Decimal("25000.13"))


class DecHelperTests(TestCase):
    def test_non_finite_values_return_the_default(self):
        for raw in ("NaN", "Infinity", "-Infinity", Decimal("NaN"), Decimal("Inf")):
            self.assertEqual(_dec(raw, "7"), Decimal("7"), raw)

    def test_finite_values_pass_through(self):
        self.assertEqual(_dec("12.5"), Decimal("12.5"))
        self.assertEqual(_dec(Decimal("3.25")), Decimal("3.25"))


class SettingsDecimalCeilingTests(TestCase):
    def _post(self, **data):
        data.setdefault("format", "json")
        return self.client.post(reverse("trading:save_settings"), data)

    def test_overflowing_cap_is_clamped_to_the_column_ceiling(self):
        response = self._post(max_capital_per_stock="1e30")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        row = SystemSettings.get_settings()
        self.assertEqual(row.max_capital_per_stock, Decimal("9999999999.99"))
        # Reading the row back must not raise, and the settings page must render.
        self.assertEqual(self.client.get(reverse("trading:settings")).status_code, 200)

    def test_percentage_fields_are_clamped_to_their_columns(self):
        self._post(
            stop_loss_pct="99999",
            profit_target_pct="1e12",
            trailing_stop_pct="1234.567",
            circuit_breaker_drawdown_pct="100000",
            max_position_pct_portfolio="99999",
            max_short_exposure_pct="99999",
            max_portfolio_margin_ratio="1e9",
        )

        row = SystemSettings.get_settings()
        self.assertEqual(row.stop_loss_pct, Decimal("999.99"))
        self.assertEqual(row.profit_target_pct, Decimal("999.99"))
        self.assertEqual(row.trailing_stop_pct, Decimal("999.99"))
        self.assertEqual(row.circuit_breaker_drawdown_pct, Decimal("999.99"))
        self.assertEqual(row.max_position_pct_portfolio, Decimal("999.99"))
        self.assertEqual(row.max_short_exposure_pct, Decimal("999.99"))
        self.assertEqual(row.max_portfolio_margin_ratio, Decimal("99.99"))

    def test_garbage_still_keeps_the_stored_value(self):
        before = SystemSettings.get_settings().stop_loss_pct
        self._post(stop_loss_pct="not-a-number")

        self.assertEqual(SystemSettings.get_settings().stop_loss_pct, before)

    def test_negative_risk_limits_are_clamped_to_zero(self):
        self._post(
            circuit_breaker_drawdown_pct="-5",
            max_capital_per_stock="-1",
            max_position_pct_portfolio="-10",
            max_portfolio_margin_ratio="-1",
            max_short_exposure_pct="-1",
            stop_loss_pct="-1",
            profit_target_pct="-1",
            trailing_stop_pct="-1",
        )

        row = SystemSettings.get_settings()
        self.assertEqual(row.circuit_breaker_drawdown_pct, Decimal("0.00"))
        self.assertEqual(row.max_capital_per_stock, Decimal("0.00"))
        self.assertEqual(row.max_position_pct_portfolio, Decimal("0.00"))
        self.assertEqual(row.max_portfolio_margin_ratio, Decimal("0.00"))
        self.assertEqual(row.max_short_exposure_pct, Decimal("0.00"))
        self.assertEqual(row.stop_loss_pct, Decimal("0.00"))
        self.assertEqual(row.profit_target_pct, Decimal("0.00"))
        self.assertEqual(row.trailing_stop_pct, Decimal("0.00"))

    def test_non_numeric_max_signals_keeps_the_stored_value(self):
        row = SystemSettings.get_settings()
        row.max_signals = 25
        row.save(update_fields=["max_signals"])

        self._post(max_signals="abc")

        self.assertEqual(SystemSettings.get_settings().max_signals, 25)


class PartialSettingsPostTests(TestCase):
    def setUp(self):
        row = SystemSettings.get_settings()
        row.auto_trading_enabled = True
        row.auto_unpend_signals = True
        row.market_hours_only = True
        row.low_bandwidth_mode = True
        row.save()

    def test_a_partial_post_mentioning_strategy_keeps_the_switches(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {"strategy": "v8", "format": "json"},
        )

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.get_settings()
        self.assertEqual(row.strategy, "v8")
        self.assertTrue(row.auto_trading_enabled)
        self.assertTrue(row.auto_unpend_signals)
        self.assertTrue(row.market_hours_only)
        self.assertTrue(row.low_bandwidth_mode)

    def test_the_full_form_still_clears_unchecked_switches(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "full_form": "1",
                "strategy": "v8",
                "auto_trading_enabled": "",
                "auto_unpend_signals": "",
                "market_hours_only": "",
                "low_bandwidth_mode": "",
                "format": "json",
            },
        )

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.get_settings()
        self.assertFalse(row.auto_trading_enabled)
        self.assertFalse(row.auto_unpend_signals)
        self.assertFalse(row.market_hours_only)
        self.assertFalse(row.low_bandwidth_mode)

    def test_both_settings_templates_post_the_full_form_marker(self):
        for url in (reverse("trading:settings"), reverse("ui:settings")):
            body = self.client.get(url).content.decode("utf-8")
            self.assertIn('name="full_form"', body, url)


class RapidFireIntervalParseTests(TestCase):
    def test_a_non_numeric_interval_does_not_abort_the_save(self):
        row = SystemSettings.get_settings()
        row.rapid_fire_interval_seconds = 7
        row.save()

        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "rapid_fire_interval_seconds": "abc",
                "max_signals": "17",
                "format": "json",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        row = SystemSettings.get_settings()
        self.assertEqual(row.rapid_fire_interval_seconds, 7)
        self.assertEqual(row.max_signals, 17)


class StaleKillSwitchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.risk = get_risk_manager()
        self.risk.reset_kill_switch(cleared_by="test_setup")
        cache.clear()

    def tearDown(self):
        self.risk.reset_kill_switch(cleared_by="test_teardown")
        cache.clear()

    def _post(self, **data):
        data.setdefault("format", "json")
        return self.client.post(reverse("trading:save_settings"), data)

    def test_a_stale_off_does_not_clear_an_engaged_kill_switch(self):
        self.risk.trigger_kill_switch("anomaly", anomaly_type="TEST")
        cache.clear()

        # The page was rendered while the switch was off, so both the posted
        # value and the rendered marker are blank.
        self._post(kill_switch_active="", kill_switch_rendered="")

        row = SystemSettings.get_settings()
        self.assertTrue(row.kill_switch_active)
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_an_actual_toggle_off_still_clears_it(self):
        self.risk.trigger_kill_switch("anomaly", anomaly_type="TEST")
        cache.clear()

        self._post(kill_switch_active="", kill_switch_rendered="on")

        row = SystemSettings.get_settings()
        self.assertFalse(row.kill_switch_active)
        self.assertFalse(self.risk.is_kill_switch_active()[0])

    def test_an_actual_toggle_on_still_engages_it(self):
        self._post(kill_switch_active="on", kill_switch_rendered="")

        row = SystemSettings.get_settings()
        self.assertTrue(row.kill_switch_active)
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_the_settings_page_renders_the_rendered_marker(self):
        body = self.client.get(reverse("ui:settings")).content.decode("utf-8")
        self.assertIn('name="kill_switch_rendered"', body)
