"""UI-B16: account/action affordances that read wrong.

Four defects this pins down:

* The accounts page offered ``Switch`` on the book you were already looking at.
* The account switcher sheet had no visible Cancel control, and Escape dropped
  focus to ``<body>`` instead of the button that opened it.
* The account page showed ``Liquidate all`` in the header and a per-holding
  ``Sell all`` on every row — both liquidated the whole book.
* Book health printed raw numbers for buying power and margin debit.
"""

from __future__ import annotations

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class AccountAffordanceTestCase(TestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.book = Portfolio.objects.create(
            name="Main Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            broker_buying_power=Decimal("348.44"),
        )
        self.other = Portfolio.objects.create(
            name="Second Book",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        settings_obj.target_portfolio = self.book
        settings_obj.save(update_fields=["target_portfolio"])
        self.stock = Stock.objects.create(
            ticker="BIL", name="SPDR Bloomberg 1-3 Month T-Bill ETF"
        )
        Position.objects.create(
            portfolio=self.book,
            stock=self.stock,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("110.00"),
            current_value=Decimal("1100.00"),
            unrealized_pnl=Decimal("100.00"),
            unrealized_pnl_percent=Decimal("10.00"),
        )


class AccountsSwitchAffordanceTests(AccountAffordanceTestCase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(reverse("ui:accounts")).content.decode("utf-8")

    def _card(self, name):
        marker = f'data-name="{name.lower()}"'
        self.assertIn(marker, self.html)
        return self.html.split(marker, 1)[1].split("</section>", 1)[0]

    def test_current_card_has_no_switch_button(self):
        card = self._card("Main Book")
        self.assertIn("Current", card)
        self.assertNotIn(">Switch</button>", card)
        self.assertNotIn(
            reverse("ui:switch_account", args=[self.book.id]), card
        )

    def test_other_card_keeps_its_switch_button(self):
        card = self._card("Second Book")
        self.assertIn(reverse("ui:switch_account", args=[self.other.id]), card)
        self.assertIn(">Switch</button>", card)


class AccountSwitcherModalTests(AccountAffordanceTestCase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(reverse("ui:desk")).content.decode("utf-8")

    def _modal(self):
        self.assertIn('id="acct-modal"', self.html)
        return self.html.split('id="acct-modal"', 1)[1].split(
            'id="new-acct-modal"', 1
        )[0]

    def test_modal_footer_offers_a_visible_cancel(self):
        self.assertIn("data-close>Cancel</button>", self._modal())

    def test_escape_restores_focus_to_the_opener(self):
        self.assertIn(
            "if (opener && document.contains(opener)) opener.focus();", self.html
        )
        self.assertIn("const src = from || document.activeElement;", self.html)
        self.assertIn("if (!opener || !src.closest('.modal')) opener = src;", self.html)

    def test_switch_account_item_opens_the_modal_with_the_menu_button_as_opener(self):
        # The popover closes on the way to the sheet, so the visible #acct
        # button is the opener — focus would land on a hidden item otherwise.
        self.assertIn(
            "openModal(document.getElementById('acct-modal'), acctBtn)", self.html
        )
        self.assertIn("const acctBtn = document.getElementById('acct');", self.html)


class AccountLiquidateAffordanceTests(AccountAffordanceTestCase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")

    def test_header_button_names_the_whole_book(self):
        self.assertIn("Liquidate book", self.html)
        self.assertNotIn("Liquidate all", self.html)

    def test_confirm_names_the_position_count(self):
        self.assertIn("every one of the 1 position in Main Book", self.html)

    def test_holdings_rows_do_not_offer_a_second_liquidate_button(self):
        url = reverse("trading:liquidate_all_positions", args=[self.book.id])
        self.assertEqual(self.html.count(f'data-post="{url}"'), 1)
        self.assertNotIn(">Sell all</button>", self.html)


class BookHealthFormattingTests(AccountAffordanceTestCase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")

    def test_buying_power_is_currency_formatted(self):
        self.assertIn("<span>Buying power</span><b>$348.44</b>", self.html)

    def test_margin_debit_is_currency_formatted(self):
        self.assertIn("<span>Margin debit</span><b>$0.00</b>", self.html)

    def test_missing_buying_power_renders_a_dash(self):
        self.book.broker_buying_power = None
        self.book.save(update_fields=["broker_buying_power"])
        html = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")
        self.assertIn("<span>Buying power</span><b>\u2014</b>", html)
