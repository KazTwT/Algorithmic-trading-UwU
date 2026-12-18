"""#243: dashboard shell exposes nav state and live-region semantics."""

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class DashboardAccessibilityTests(TestCase):
    def setUp(self):
        Portfolio.objects.create(
            name="Accessibility Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = True
        settings_obj.save(update_fields=["auto_trading_enabled"])

    def test_primary_nav_has_labels_and_marks_the_active_page(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        self.assertIn('aria-label="Primary navigation"', html)
        self.assertRegex(
            html,
            r'<a href="/legacy/"[^>]*class="nav-item active"[^>]*aria-current="page"',
        )
        # Inactive entries are explicit ("false"), never left ambiguous.
        self.assertIn('aria-current="false"', html)

    def test_non_dashboard_page_marks_its_own_nav_item_current(self):
        response = self.client.get(reverse("trading:settings"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        self.assertRegex(
            html,
            r'<a href="/legacy/settings/"[^>]*class="nav-item active"'
            r'[^>]*aria-current="page"',
        )
        # The dashboard link must no longer claim to be the current page.
        self.assertRegex(
            html,
            r'<a href="/legacy/"[^>]*aria-current="false"',
        )

    def test_icon_only_notification_controls_have_names_and_live_regions(self):
        response = self.client.get(reverse("trading:dashboard"))
        html = response.content.decode("utf-8")

        self.assertRegex(
            html,
            r'id="sidebarToggleBtn"[^>]*aria-expanded="false"',
        )
        for marker in (
            'aria-label="Trade notifications"',
            'aria-controls="tradeNotificationMenu"',
            'aria-label="Toggle trade sound alerts"',
            'aria-label="Switch theme (dark/light)"',
            'aria-label="Toggle navigation sidebar"',
            'aria-label="Run Strategy V10.1 cycle"',
            'id="tradeNotificationLive"',
            'role="log"',
            'aria-live="polite"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, html)
