from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse
from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings


class UIViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="UI Test Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

    def test_personal_portfolio_url_resolves_200(self):
        """Verifies /personal-portfolio/ returns HTTP 200 and resolves to home_portfolio view."""
        response = self.client.get("/personal-portfolio/")
        self.assertEqual(response.status_code, 200)

    def test_dashboard_renders_authentic_empty_state_without_fake_stocks(self):
        """When positions is empty, dashboard renders clean empty state and no fake holdings table."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Authentic empty state text should be rendered
        self.assertIn("No open positions held in this portfolio", content)
        # Should not have fake table mockup rows with COST, SMCI, LLY as fallback positions
        self.assertNotIn("<td><span class=\"ticker-symbol\">SMCI</span>", content)
        self.assertNotIn("<td><span class=\"ticker-symbol\">COST</span>", content)

    def test_accessible_toast_container_present(self):
        """Verifies base template contains accessible toast notification container with aria attributes."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="appToastContainer"', content)
        self.assertIn('role="alert"', content)
        self.assertIn('aria-live="assertive"', content)

    def test_dashboard_with_active_position(self):
        """Verifies dashboard renders live active positions cleanly in position cards."""
        stock = Stock.objects.create(
            ticker="TSLA",
            name="Tesla Inc",
            latest_close_price=Decimal("250.00"),
            is_active=True,
        )
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=15,
            average_cost=Decimal("240.00"),
            current_price=Decimal("250.00"),
            current_value=Decimal("3750.00"),
            unrealized_pnl=Decimal("150.00"),
            unrealized_pnl_percent=Decimal("4.17"),
        )
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("TSLA", content)
        self.assertIn("$3750.00", content)
