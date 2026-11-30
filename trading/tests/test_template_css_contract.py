"""CSS contract guard for the two largest trading templates.

The approved UI direction is flat warm surfaces. Glassmorphism tokens and
backdrop filters are explicitly forbidden; the design system lives in
``app.css`` and the templates must consume its surface tokens, not the old
liquid-glass aliases.
"""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TEMPLATES = (
    "trading/templates/trading/portfolio_detail.html",
    "trading/templates/trading/trading_signals.html",
)


class TemplateCssContractTests(SimpleTestCase):
    def test_primary_templates_do_not_use_glassmorphism(self):
        for relative in TEMPLATES:
            with self.subTest(template=relative):
                source = (Path(settings.BASE_DIR) / relative).read_text(encoding="utf-8")
                self.assertNotIn("liquid-glass", source)
                self.assertNotIn("backdrop-filter", source)

    def test_primary_templates_use_design_system_surface_tokens(self):
        for relative in TEMPLATES:
            with self.subTest(template=relative):
                source = (Path(settings.BASE_DIR) / relative).read_text(encoding="utf-8")
                self.assertIn("var(--card-bg)", source)
                self.assertIn("var(--card-border)", source)
                self.assertIn("var(--card-shadow)", source)
