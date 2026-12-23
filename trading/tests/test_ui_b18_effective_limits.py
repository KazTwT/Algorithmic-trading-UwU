"""UI-B18: Settings must say what the risk gate actually enforces.

The live V8 row holds ``max_portfolio_margin_ratio=1.00``,
``max_position_pct_portfolio=30`` and ``max_capital_per_stock=$300k``, but
``RiskGatekeeper`` raises those to the V8 engine caps (3.50x gross, 3.50x /
top_n per name) and clamps V10.1 to 1.00x.  Settings showed the raw numbers
with no note, so the fields looked meaningless.  Overnight tolerance/spread
fields also stayed enabled with overnight execution off, and max short exposure
stayed enabled with short selling off.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase

OVERNIGHT_FIELDS = (
    "overnight_entry_tolerance_pct",
    "overnight_exit_tolerance_pct",
    "overnight_max_spread_bps",
    "overnight_exit_max_spread_bps",
)


class EffectiveLimitsTests(TestCase):
    def setUp(self):
        self.settings_obj = SystemSettings.get_settings()
        self.settings_obj.auto_trading_enabled = False
        self.settings_obj.target_portfolio = None
        self.settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])

    def _set(self, **fields):
        for name, value in fields.items():
            setattr(self.settings_obj, name, value)
        self.settings_obj.save()

    def _body(self) -> str:
        response = self.client.get(reverse("ui:settings"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _limits(self, body: str) -> str:
        self.assertIn('id="effective-limits"', body)
        block = body.split('id="effective-limits"', 1)[1].split("</section>", 1)[0]
        return " ".join(block.split())

    def _input(self, body: str, name: str) -> str:
        match = re.search(rf'<input[^>]*name="{name}"[^>]*>', body, re.S)
        self.assertIsNotNone(match, f"input {name} not found")
        return match.group(0)

    # -- effective limits ---------------------------------------------------

    def test_v8_shows_the_engine_caps_not_the_raw_row(self):
        self._set(
            strategy="v8",
            max_portfolio_margin_ratio=Decimal("1.00"),
            max_position_pct_portfolio=Decimal("30.00"),
            max_capital_per_stock=Decimal("300000.00"),
        )
        block = self._limits(self._body())
        self.assertIn("Effective limits for V8", block)
        self.assertIn("3.50×", block)
        self.assertIn("87.5% of equity", block)
        self.assertIn("V8 engine cap", block)
        self.assertIn("$300,000.00", block)

    def test_v8_setting_above_the_cap_wins(self):
        self._set(strategy="v8", max_portfolio_margin_ratio=Decimal("4.00"))
        block = self._limits(self._body())
        self.assertIn("<b>4.00×</b>", block)
        self.assertNotIn("<b>3.50×</b>", block)

    def test_v10_clamps_margin_to_cash(self):
        self._set(strategy="v10", max_portfolio_margin_ratio=Decimal("3.50"))
        block = self._limits(self._body())
        self.assertIn("Effective limits for V10.1", block)
        self.assertIn("<b>1.00×</b>", block)
        self.assertNotIn("<b>3.50×</b>", block)
        self.assertIn("clamped to 1.00×", block)

    def test_v10_shows_the_stored_per_name_limits(self):
        self._set(
            strategy="v10",
            max_position_pct_portfolio=Decimal("25.00"),
            max_capital_per_stock=Decimal("150000.00"),
        )
        block = self._limits(self._body())
        self.assertIn("25.0% of equity", block)
        self.assertIn("$150,000.00", block)

    # -- inactive fields ----------------------------------------------------

    def test_overnight_fields_disabled_when_mode_off(self):
        self._set(overnight_execution_mode="off")
        body = self._body()
        for name in OVERNIGHT_FIELDS:
            self.assertIn("disabled", self._input(body, name), name)
        self.assertIn("Ignored while overnight execution is off.", body)

    def test_overnight_fields_enabled_when_mode_on(self):
        self._set(overnight_execution_mode="guarded")
        body = self._body()
        for name in OVERNIGHT_FIELDS:
            self.assertNotIn("disabled", self._input(body, name), name)
        self.assertNotIn("Ignored while overnight execution is off.", body)

    def test_short_exposure_disabled_when_short_selling_off(self):
        self._set(short_selling_enabled=False)
        body = self._body()
        self.assertIn("disabled", self._input(body, "max_short_exposure_pct"))
        self.assertIn("Ignored while short selling is off.", body)

    def test_short_exposure_enabled_when_short_selling_on(self):
        self._set(short_selling_enabled=True)
        body = self._body()
        self.assertNotIn("disabled", self._input(body, "max_short_exposure_pct"))
        self.assertNotIn("Ignored while short selling is off.", body)

    def test_unrelated_fields_stay_enabled(self):
        self._set(overnight_execution_mode="off", short_selling_enabled=False)
        body = self._body()
        for name in ("slippage_alert_cap_bps", "max_portfolio_margin_ratio", "max_signals"):
            self.assertNotIn("disabled", self._input(body, name), name)

    def test_saving_with_inactive_fields_disabled_keeps_their_values(self):
        """A disabled input is not posted; the save view must keep the stored value."""
        self._set(
            overnight_execution_mode="off",
            short_selling_enabled=False,
            overnight_entry_tolerance_pct=Decimal("0.50"),
            overnight_exit_tolerance_pct=Decimal("2.00"),
            overnight_max_spread_bps=25,
            overnight_exit_max_spread_bps=60,
            max_short_exposure_pct=Decimal("10.00"),
        )
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "strategy": "v8",
                "overnight_execution_mode": "off",
                "short_selling_enabled": "",
                "max_portfolio_margin_ratio": "1.00",
            },
        )
        self.assertIn(response.status_code, (200, 302))
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.overnight_entry_tolerance_pct, Decimal("0.50"))
        self.assertEqual(self.settings_obj.overnight_exit_tolerance_pct, Decimal("2.00"))
        self.assertEqual(self.settings_obj.overnight_max_spread_bps, 25)
        self.assertEqual(self.settings_obj.overnight_exit_max_spread_bps, 60)
        self.assertEqual(self.settings_obj.max_short_exposure_pct, Decimal("10.00"))
