"""#197: repo-wide template contract for HTML and inline-handler sinks.

Provider/database strings must never be interpolated into ``innerHTML``,
``insertAdjacentHTML`` or an inline handler without an explicit escape.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TEMPLATE_ROOT = Path(settings.BASE_DIR) / "trading" / "templates"
SINK_START = re.compile(
    r"(?:innerHTML|outerHTML)\s*=\s*`|insertAdjacentHTML\s*\(\s*[^,]+,\s*`"
)
INTERPOLATION = re.compile(r"\$\{([^{}]*)\}")
INLINE_HANDLER_START = re.compile(r"\bon[a-z]+\s*=\s*([\"'])", re.IGNORECASE)
TEMPLATE_VAR = re.compile(r"\{\{(.*?)\}\}")


def _template_literals(text):
    literals = []
    for match in SINK_START.finditer(text):
        start = text.find("`", match.start())
        index = start + 1
        while index < len(text):
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == "`":
                break
            index += 1
        literals.append(text[start : index + 1])
    return literals


def _inline_handler_values(line):
    for match in INLINE_HANDLER_START.finditer(line):
        quote = match.group(1)
        start = match.end()
        end = line.rfind(quote)
        if end > start:
            yield line[start:end]


class TemplateXssContractTests(SimpleTestCase):
    def test_html_sinks_only_interpolate_escaped_values(self):
        failures = []
        for path in sorted(TEMPLATE_ROOT.rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            for literal in _template_literals(text):
                for expression in INTERPOLATION.findall(literal):
                    if not expression.strip().startswith("escapeHtml("):
                        failures.append(
                            f"{path.name}: ${{{expression}}} is not escapeHtml()"
                        )
        self.assertEqual(failures, [])

    def test_inline_handlers_escape_every_template_value(self):
        failures = []
        for path in sorted(TEMPLATE_ROOT.rglob("*.html")):
            for line_number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                for value in _inline_handler_values(line):
                    for expression in TEMPLATE_VAR.findall(value):
                        if "escapejs" not in expression:
                            failures.append(
                                f"{path.name}:{line_number}: {expression.strip()}"
                            )
        self.assertEqual(failures, [])


class DjangoTemplateVarInJsSinkTests(SimpleTestCase):
    """#343: a Django ``{{ var }}`` inside a JS template literal is a sink too.

    The repo-wide contract above cannot see it: the nested braces stop the
    ``${...}`` regex, so the value slipped through unescaped.
    """

    def test_signals_modal_summary_escapes_max_capital_per_stock(self):
        text = (TEMPLATE_ROOT / "trading" / "trading_signals.html").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "escapeHtml({{ system_settings.max_capital_per_stock|default:5000|floatformat:0 }})",
            text,
        )


class MarketDiscoveryXssTests(SimpleTestCase):
    """#196: provider tickers from discovery are DOM text, never HTML."""

    def test_discovery_tables_do_not_template_provider_fields(self):
        universe = (TEMPLATE_ROOT / "trading" / "universe.html").read_text(
            encoding="utf-8"
        )
        momentum = (TEMPLATE_ROOT / "trading" / "momentum_scores.html").read_text(
            encoding="utf-8"
        )

        for name, text in (("universe", universe), ("momentum", momentum)):
            with self.subTest(template=name):
                self.assertNotIn("${g.ticker}", text)
                self.assertIn("textContent = ticker", text)
                self.assertNotIn("addSingleDiscovered('${", text)
                self.assertNotIn("addSingleStockFromScan('${", text)
