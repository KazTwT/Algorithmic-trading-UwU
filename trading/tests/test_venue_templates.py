"""#242: venue labels must be backend-agnostic and show Alpaca-direct accounts."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class VenueTemplateTests(SimpleTestCase):
    def _text(self, name):
        return (
            Path(settings.BASE_DIR) / "trading" / "templates" / "trading" / name
        ).read_text(encoding="utf-8")

    def test_templates_do_not_hardcode_alpaca_as_the_venue(self):
        for template in ("base.html", "portfolio_detail.html", "trading_signals.html"):
            with self.subTest(template=template):
                self.assertNotIn("Alpaca", self._text(template))

    def test_signals_broker_pill_is_not_gated_on_snaptrade(self):
        text = self._text("trading_signals.html")

        self.assertNotIn(
            "execution_mode == 'broker' and selected_portfolio.snaptrade_account_id",
            text,
        )
        self.assertIn("execution_mode == 'broker'", text)
