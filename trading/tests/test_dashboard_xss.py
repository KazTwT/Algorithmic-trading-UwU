"""#66: server text must never reach the dashboard's innerHTML sinks raw."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class DashboardXssTests(SimpleTestCase):
    def _template(self, name):
        return (
            Path(settings.BASE_DIR)
            / "trading"
            / "templates"
            / "trading"
            / name
        ).read_text(encoding="utf-8")

    def test_toast_escapes_message_before_innerhtml(self):
        base = self._template("base.html")
        self.assertIn("function escapeHtml", base)
        self.assertIn("String(value == null ? '' : value)", base)
        self.assertIn("${escapeHtml(message)}", base)
        self.assertNotIn("<span>${message}</span>", base)

    def test_bot_activity_escapes_details_and_title(self):
        dashboard = self._template("dashboard.html")
        self.assertIn("const esc = window.escapeHtml", dashboard)
        self.assertIn("${esc(l.details", dashboard)
        self.assertIn('title="${esc(l.details', dashboard)
        self.assertIn("${esc(l.action)}", dashboard)
        self.assertIn("${esc(l.timestamp)}", dashboard)
        self.assertNotIn('title="${l.details', dashboard)
        self.assertNotIn("${l.details || 'Quant engine routine completed.'}", dashboard)
        self.assertNotIn(">${l.action}<", dashboard)
        self.assertNotIn("${l.details}", dashboard)
        self.assertNotIn("${l.timestamp}", dashboard)
        self.assertNotIn("${l.action}", dashboard)

    def test_trade_popups_escape_server_text(self):
        base = self._template("base.html")
        for needle in (
            "${escapeHtml(trade.portfolio_name || 'Portfolio')}",
            "${escapeHtml(timeAgoFormatted)}",
            "${escapeHtml(itemTooltip)}",
            "${escapeHtml(displayTicker)}",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, base)

    def test_dashboard_fallback_escape_is_not_fail_open(self):
        dashboard = self._template("dashboard.html")
        self.assertIn("replace(/</g, '&lt;')", dashboard)
        self.assertNotIn(
            "window.escapeHtml || ((v) => String(v == null ? '' : v))",
            dashboard,
        )

    def test_escape_function_covers_html_metacharacters(self):
        base = self._template("base.html")
        for needle in (
            ".replace(/&/g, '&amp;')",
            ".replace(/</g, '&lt;')",
            ".replace(/>/g, '&gt;')",
            ".replace(/\"/g, '&quot;')",
            ".replace(/'/g, '&#39;')",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, base)
