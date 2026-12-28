"""E13: real-money consent and safety for the Paper <-> Broker switch.

Switching ``execution_mode`` from paper to broker is the one settings change
that can lose real money.  It is gated by a typed confirmation phrase, a
broker-connected target book, and an ``AutomationLog`` audit row for every
attempt (allowed or refused).  Switching back to paper is always allowed and
always audited.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import AutomationLog, SystemSettings
from trading.services.live_mode import (
    LIVE_CONFIRM_PHRASE,
    confirmation_matches,
    is_live_transition,
    live_enable_blocker,
)
from trading.tests.support import AuthenticatedTestCase as TestCase


def _connected_book(name="Live Book", **overrides):
    fields = dict(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        snaptrade_user_id="snap-user",
        snaptrade_account_id="snap-account",
        snaptrade_user_secret="snap-secret",
        is_active=True,
    )
    fields.update(overrides)
    return Portfolio.objects.create(**fields)


class LiveModeHelperTests(TestCase):
    def test_is_live_transition_only_flags_paper_to_broker(self):
        self.assertTrue(is_live_transition("paper", "broker"))
        self.assertTrue(is_live_transition("", "broker"))
        self.assertFalse(is_live_transition("broker", "broker"))
        self.assertFalse(is_live_transition("broker", "paper"))
        self.assertFalse(is_live_transition("paper", "paper"))

    def test_confirmation_matches_is_exact(self):
        self.assertTrue(confirmation_matches(LIVE_CONFIRM_PHRASE))
        self.assertTrue(confirmation_matches(f"  {LIVE_CONFIRM_PHRASE}  "))
        self.assertFalse(confirmation_matches(""))
        self.assertFalse(confirmation_matches(None))
        self.assertFalse(confirmation_matches(LIVE_CONFIRM_PHRASE.lower()))
        self.assertFalse(confirmation_matches("ENABLE LIVE"))
        self.assertFalse(confirmation_matches("ENABLE  LIVE TRADING"))

    def test_live_enable_blocker_requires_an_active_connected_book(self):
        self.assertIn("target account", live_enable_blocker(None))

        paper = Portfolio.objects.create(
            name="Paper Book",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.assertIn("no broker connection", live_enable_blocker(paper))

        inactive = _connected_book(name="Inactive Live", is_active=False)
        self.assertIn("not active", live_enable_blocker(inactive))

        connected = _connected_book(name="Connected Live")
        self.assertEqual(live_enable_blocker(connected), "")


class LiveModeSwitchTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.target_portfolio = None
        self.settings.save(update_fields=["execution_mode", "target_portfolio"])
        self.paper = Portfolio.objects.create(
            name="Paper Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.live = _connected_book()

    def _post(self, **data):
        data.setdefault("format", "json")
        return self.client.post(reverse("trading:save_settings"), data)

    def _mode(self):
        return SystemSettings.get_settings().execution_mode

    def _mode_logs(self):
        return AutomationLog.objects.filter(action="MODE_CHANGE").order_by("id")

    def test_paper_to_broker_without_phrase_is_refused(self):
        response = self._post(
            execution_mode="broker", target_portfolio_id=self.live.id
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        self.assertIn(LIVE_CONFIRM_PHRASE, response.json()["error"])
        self.assertEqual(self._mode(), "paper")
        log = self._mode_logs().get()
        self.assertEqual(log.status, "BLOCKED")
        self.assertIn("paper -> broker", log.details)

    def test_paper_to_broker_with_wrong_phrase_is_refused(self):
        response = self._post(
            execution_mode="broker",
            target_portfolio_id=self.live.id,
            live_confirm_phrase=LIVE_CONFIRM_PHRASE.lower(),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._mode(), "paper")
        self.assertEqual(self._mode_logs().get().status, "BLOCKED")

    def test_paper_to_broker_without_connected_target_is_refused(self):
        response = self._post(
            execution_mode="broker",
            target_portfolio_id=self.paper.id,
            live_confirm_phrase=LIVE_CONFIRM_PHRASE,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("no broker connection", response.json()["error"])
        self.assertEqual(self._mode(), "paper")
        self.assertEqual(self._mode_logs().get().status, "BLOCKED")

    def test_paper_to_broker_without_target_is_refused(self):
        response = self._post(
            execution_mode="broker", live_confirm_phrase=LIVE_CONFIRM_PHRASE
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("target account", response.json()["error"])
        self.assertEqual(self._mode(), "paper")

    def test_paper_to_broker_with_phrase_and_connected_target_succeeds(self):
        response = self._post(
            execution_mode="broker",
            target_portfolio_id=self.live.id,
            live_confirm_phrase=LIVE_CONFIRM_PHRASE,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        row = SystemSettings.get_settings()
        self.assertEqual(row.execution_mode, "broker")
        self.assertEqual(row.target_portfolio_id, self.live.id)
        log = self._mode_logs().get()
        self.assertEqual(log.status, "SUCCESS")
        self.assertIn("paper -> broker", log.details)
        self.assertIn(self.operator.get_username(), log.details)

    def test_refused_switch_leaves_every_other_setting_untouched(self):
        before = SystemSettings.get_settings().max_capital_per_stock

        response = self._post(
            execution_mode="broker",
            target_portfolio_id=self.live.id,
            max_capital_per_stock="12345",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(SystemSettings.get_settings().max_capital_per_stock, before)
        self.assertEqual(self._mode(), "paper")

    def test_broker_to_paper_needs_no_phrase_and_is_audited(self):
        self.settings.execution_mode = "broker"
        self.settings.target_portfolio = self.live
        self.settings.save(update_fields=["execution_mode", "target_portfolio"])

        response = self._post(execution_mode="paper")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._mode(), "paper")
        log = self._mode_logs().get()
        self.assertEqual(log.status, "SUCCESS")
        self.assertIn("broker -> paper", log.details)

    def test_resaving_broker_mode_is_not_a_transition(self):
        self.settings.execution_mode = "broker"
        self.settings.target_portfolio = self.live
        self.settings.save(update_fields=["execution_mode", "target_portfolio"])

        response = self._post(
            execution_mode="broker", target_portfolio_id=self.live.id
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._mode(), "broker")
        self.assertFalse(self._mode_logs().exists())

    def test_form_post_refusal_redirects_with_an_error_message(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {"execution_mode": "broker", "target_portfolio_id": self.live.id},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._mode(), "paper")
        self.assertEqual(self._mode_logs().get().status, "BLOCKED")

    def test_non_staff_operator_cannot_switch_mode(self):
        user = get_user_model().objects.create_user(
            username="not-staff", password=None, is_staff=False
        )
        client = Client()
        client.force_login(user)

        response = client.post(
            reverse("trading:save_settings"),
            {
                "format": "json",
                "execution_mode": "broker",
                "target_portfolio_id": self.live.id,
                "live_confirm_phrase": LIVE_CONFIRM_PHRASE,
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._mode(), "paper")
        self.assertFalse(self._mode_logs().exists())

    def test_another_operators_book_cannot_be_targeted(self):
        other = get_user_model().objects.create_user(
            username="other-owner", password=None, is_staff=True
        )
        foreign = _connected_book(name="Foreign Live", owner=other)

        response = self._post(
            execution_mode="broker",
            target_portfolio_id=foreign.id,
            live_confirm_phrase=LIVE_CONFIRM_PHRASE,
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._mode(), "paper")

    def test_settings_page_renders_the_confirmation_field(self):
        response = self.client.get(reverse("trading:settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="live_confirm_phrase"')
        self.assertContains(response, LIVE_CONFIRM_PHRASE)
        # The client-side gate reads the same phrase and the current mode.
        self.assertContains(response, "const wasBroker = false;")

    def test_settings_page_skips_the_gate_when_already_in_broker_mode(self):
        self.settings.execution_mode = "broker"
        self.settings.target_portfolio = self.live
        self.settings.save(update_fields=["execution_mode", "target_portfolio"])

        response = self.client.get(reverse("trading:settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "const wasBroker = true;")

    def test_v12_settings_page_renders_the_live_confirm_row(self):
        response = self.client.get(reverse("ui:settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="live_confirm_phrase"')
        self.assertContains(response, LIVE_CONFIRM_PHRASE)
        self.assertContains(response, "data-live-confirm")
        self.assertContains(response, 'data-was-broker="0"')

    def test_v12_settings_page_marks_broker_mode_as_no_transition(self):
        self.settings.execution_mode = "broker"
        self.settings.target_portfolio = self.live
        self.settings.save(update_fields=["execution_mode", "target_portfolio"])

        response = self.client.get(reverse("ui:settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-was-broker="1"')
