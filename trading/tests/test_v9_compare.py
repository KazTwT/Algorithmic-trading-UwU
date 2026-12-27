"""V8 vs V9 — the published comparison, the binding bar and the promotion gate.

Every number on /compare/ is the published research (``services/v9_compare``),
not a live recomputation.  These tests pin the figures to the research
artifacts, prove the promotion gate refuses while the flag is off or the
isolated paper book is missing/shared/broker-connected, and prove the operator
promotion and rollback are explicit, logged and never automatic.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.test import SimpleTestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import AutomationLog, PriceData, Stock, SystemSettings
from trading.services import v9_compare
from trading.tests.support import AuthenticatedTestCase as TestCase

DOC = Path(django_settings.BASE_DIR) / "docs" / "v9_research_decision.md"
ITER12 = Path(django_settings.BASE_DIR) / "results" / "v9_iter12.json"


class PublishedNumbersTests(SimpleTestCase):
    def test_v8_headline_matches_the_frozen_baseline(self):
        v8 = v9_compare.V8_HEADLINE
        self.assertEqual(v8["cagr"], 53.80)
        self.assertEqual(v8["sharpe"], 1.4859)
        self.assertEqual(v8["maxdd"], -25.85)
        self.assertEqual(v8["vol"], 32.52)
        self.assertEqual(v8["underwater_pct"], 88.3)
        self.assertEqual(v8["longest_underwater"], 371)
        self.assertEqual(v8["worst_12m"], -11.67)
        self.assertEqual(v8["financing_cagr"], 52.50)
        self.assertEqual(v8["cost2x_cagr"], 52.55)
        self.assertEqual(v8["covid"], -3.80)
        self.assertEqual(v8["y2022"], 0.88)
        self.assertEqual(v8["momcrash"], 6.74)
        self.assertEqual(v8["mean_lev"], 1.475)

    def test_v9_headline_matches_the_iteration_12_go_candidate(self):
        v9 = v9_compare.V9_HEADLINE
        self.assertEqual(v9["cagr"], 55.18)
        self.assertEqual(v9["sharpe"], 1.6055)
        self.assertEqual(v9["maxdd"], -23.51)
        self.assertEqual(v9["vol"], 30.20)
        self.assertEqual(v9["underwater_pct"], 87.6)
        self.assertEqual(v9["longest_underwater"], 211)
        self.assertEqual(v9["worst_12m"], -4.50)
        self.assertEqual(v9["p5"], 0.0374)
        self.assertEqual(v9["turnover"], 0.6357)
        self.assertEqual(v9["financing_cagr"], 54.21)
        self.assertEqual(v9["cost2x_cagr"], 53.94)
        self.assertEqual(v9["covid"], -3.54)
        self.assertEqual(v9["y2022"], 4.08)
        self.assertEqual(v9["momcrash"], 9.48)
        self.assertEqual(v9["mean_lev"], 1.3772)

    def test_headlines_match_the_research_artifact(self):
        if not ITER12.exists():
            self.skipTest("results/v9_iter12.json is not on this host")
        data = json.loads(ITER12.read_text(encoding="utf-8"))
        base = data["base"]
        run = data["runs"]["H33:t0.18_h1.1"]
        self.assertEqual(v9_compare.V8_HEADLINE["cagr"], base["cagr"])
        self.assertEqual(v9_compare.V8_HEADLINE["sharpe"], base["sharpe"])
        self.assertEqual(v9_compare.V8_HEADLINE["maxdd"], base["maxdd"])
        self.assertEqual(v9_compare.V8_HEADLINE["vol"], base["vol"])
        self.assertEqual(
            v9_compare.V8_HEADLINE["underwater_pct"], base["time_underwater_pct"]
        )
        self.assertEqual(
            v9_compare.V8_HEADLINE["longest_underwater"], base["longest_underwater"]
        )
        self.assertEqual(v9_compare.V8_HEADLINE["worst_12m"], base["worst_12m"])
        self.assertEqual(v9_compare.V9_HEADLINE["cagr"], run["cagr"])
        self.assertEqual(v9_compare.V9_HEADLINE["sharpe"], run["sharpe"])
        self.assertEqual(v9_compare.V9_HEADLINE["maxdd"], run["maxdd"])
        self.assertEqual(v9_compare.V9_HEADLINE["vol"], run["vol"])
        self.assertEqual(
            v9_compare.V9_HEADLINE["underwater_pct"], run["time_underwater_pct"]
        )
        self.assertEqual(
            v9_compare.V9_HEADLINE["longest_underwater"], run["longest_underwater"]
        )
        self.assertEqual(v9_compare.V9_HEADLINE["worst_12m"], run["worst_12m"])
        self.assertEqual(v9_compare.V9_HEADLINE["p5"], run["boot"]["p5"])
        self.assertEqual(v9_compare.V9_HEADLINE["turnover"], run["turnover_per_rebal"])
        self.assertEqual(v9_compare.V9_HEADLINE["mean_lev"], run["avg_lev"])

    def test_document_states_the_same_numbers(self):
        text = DOC.read_text(encoding="utf-8")
        for token in ("55.18", "1.6055", "\u221223.51", "0.0374", "53.80", "1.4859"):
            self.assertIn(token, text)

    def test_the_bar_has_every_clause_and_all_cleared(self):
        ids = [row["id"] for row in v9_compare.BAR]
        self.assertEqual(ids, ["B1", "B1b", "B2", "B3", "B4", "B5", "boot", "flat"])
        self.assertTrue(all(row["passed"] for row in v9_compare.BAR))

    def test_knobs_name_the_one_change(self):
        names = [row["name"] for row in v9_compare.KNOBS]
        self.assertIn("Correlation multiplier", names)
        self.assertIn("Drawdown gate", names)
        self.assertEqual(v9_compare.PROMOTE_PHRASE, "PROMOTE V9")


class PromotionBlockerTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v8"
        self.settings.v9_enabled = False
        self.settings.v9_portfolio = None
        self.settings.v9_forward_start = None
        self.settings.save()
        self.v8_book = Portfolio.objects.create(
            name="V8 Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.v8_book
        self.settings.save()

    def _book(self, name="V9 Paper", **kwargs):
        defaults = {
            "initial_cash": Decimal("100000.00"),
            "current_cash": Decimal("100000.00"),
            "is_active": True,
        }
        defaults.update(kwargs)
        return Portfolio.objects.create(name=name, **defaults)

    def _ready(self):
        book = self._book()
        self.settings.v9_enabled = True
        self.settings.v9_portfolio = book
        self.settings.save()
        return book

    def test_flag_off_is_a_blocker(self):
        self._ready()
        self.settings.v9_enabled = False
        self.settings.save()
        blockers = v9_compare.promotion_blockers(self.settings)
        self.assertTrue(any("v9_enabled" in b for b in blockers))

    def test_no_book_is_a_blocker(self):
        self.settings.v9_enabled = True
        self.settings.save()
        blockers = v9_compare.promotion_blockers(self.settings)
        self.assertTrue(any("no isolated V9 paper book" in b for b in blockers))

    def test_inactive_book_is_a_blocker(self):
        book = self._ready()
        book.is_active = False
        book.save(update_fields=["is_active"])
        blockers = v9_compare.promotion_blockers(self.settings)
        self.assertTrue(any("inactive" in b for b in blockers))

    def test_the_v8_target_book_is_a_blocker(self):
        self.settings.v9_enabled = True
        self.settings.v9_portfolio = self.v8_book
        self.settings.save()
        blockers = v9_compare.promotion_blockers(self.settings)
        self.assertTrue(any("V8 target book" in b for b in blockers))

    def test_a_broker_connected_book_is_a_blocker(self):
        book = self._ready()
        book.snaptrade_user_id = "user-123"
        book.snaptrade_account_id = "acct-123"
        book.snaptrade_user_secret = "secret-123"
        book.save(
            update_fields=[
                "snaptrade_user_id",
                "snaptrade_account_id",
                "snaptrade_user_secret",
            ]
        )
        blockers = v9_compare.promotion_blockers(self.settings)
        self.assertTrue(any("broker-connected" in b for b in blockers))

    def test_a_clean_setup_has_no_blockers(self):
        self._ready()
        self.assertEqual(v9_compare.promotion_blockers(self.settings), [])


class ForwardGateTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.v9_forward_start = None
        self.settings.save()

    def _spy(self, n: int, start: date = date(2026, 12, 28)):
        spy = Stock.objects.create(ticker="SPY")
        days = []
        day = start
        while len(days) < n:
            if day.weekday() < 5:
                days.append(day)
            day += timedelta(days=1)
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=spy,
                    date=d,
                    open_price=1,
                    high=1,
                    low=1,
                    close=1,
                    volume=1,
                )
                for d in days
            ]
        )
        return days

    def test_before_the_first_cycle_the_gate_is_closed(self):
        gate = v9_compare.forward_gate(self.settings)
        self.assertFalse(gate["started"])
        self.assertFalse(gate["cleared"])
        self.assertEqual(gate["sessions"], 0)
        self.assertEqual(gate["stage"], "not_due")

    def test_sessions_are_counted_from_the_start(self):
        self._spy(10)
        self.settings.v9_forward_start = date(2026, 12, 28)
        self.settings.save()
        gate = v9_compare.forward_gate(self.settings)
        self.assertTrue(gate["started"])
        self.assertEqual(gate["sessions"], 10)
        self.assertEqual(gate["stage"], "not_due")
        self.assertEqual(gate["sessions_to_interim"], 116)
        self.assertFalse(gate["cleared"])

    def test_the_gate_clears_only_at_the_decision_point(self):
        self._spy(252)
        self.settings.v9_forward_start = date(2026, 12, 28)
        self.settings.save()
        gate = v9_compare.forward_gate(self.settings)
        self.assertEqual(gate["sessions"], 252)
        self.assertEqual(gate["stage"], "decision")
        self.assertTrue(gate["cleared"])
        self.assertEqual(gate["sessions_to_decision"], 0)


class PromotionStateTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v8"
        self.settings.v9_enabled = False
        self.settings.v9_portfolio = None
        self.settings.v9_forward_start = None
        self.settings.save()

    def test_v8_is_live_and_the_override_is_needed(self):
        state = v9_compare.promotion_state(self.settings)
        self.assertFalse(state["is_v9"])
        self.assertFalse(state["ready"])
        self.assertTrue(state["needs_override"])
        self.assertEqual(state["phrase"], "PROMOTE V9")

    def test_v9_live_is_reported(self):
        self.settings.strategy = "v9"
        self.settings.v9_enabled = True
        self.settings.save()
        state = v9_compare.promotion_state(self.settings)
        self.assertTrue(state["is_v9"])


class CompareViewTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v8"
        self.settings.v9_enabled = False
        self.settings.v9_portfolio = None
        self.settings.v9_forward_start = None
        self.settings.save()
        self.v8_book = Portfolio.objects.create(
            name="V8 Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.v8_book
        self.settings.save()

    def _ready(self):
        book = Portfolio.objects.create(
            name="V9 Paper",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.v9_enabled = True
        self.settings.v9_portfolio = book
        self.settings.save()
        return book

    def _page(self):
        return self.client.get(reverse("ui:compare"))

    def test_the_page_renders_the_published_comparison(self):
        response = self._page()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("V8 vs V9", html)
        self.assertIn("55.18", html)
        self.assertIn("53.80", html)
        self.assertIn("1.6055", html)
        self.assertIn("not a live recomputation", html)
        self.assertIn("The binding bar", html)
        self.assertIn("Pre-registered forward test", html)
        self.assertIn("Promotion gate", html)

    def test_the_nav_link_is_on_the_page(self):
        html = self._page().content.decode("utf-8")
        self.assertIn('href="/compare/"', html)
        self.assertIn('aria-current="page"', html)

    def test_anonymous_is_redirected_to_login(self):
        from django.test import Client

        response = Client().get(reverse("ui:compare"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_blockers_are_listed_and_the_button_is_disabled(self):
        html = self._page().content.decode("utf-8")
        self.assertIn("Blocked", html)
        self.assertIn("v9_enabled", html)
        self.assertIn("disabled", html)

    def test_promote_is_refused_while_the_gate_is_closed(self):
        response = self.client.post(
            reverse("ui:compare_promote"),
            {"phrase": "PROMOTE V9", "override": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("err=blocked", response["Location"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")

    def test_promote_needs_the_exact_phrase(self):
        self._ready()
        response = self.client.post(
            reverse("ui:compare_promote"), {"phrase": "promote v9", "override": "on"}
        )
        self.assertIn("err=phrase", response["Location"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")

    def test_promote_needs_the_override_before_the_decision_point(self):
        self._ready()
        response = self.client.post(
            reverse("ui:compare_promote"), {"phrase": "PROMOTE V9"}
        )
        self.assertIn("err=override", response["Location"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")

    def test_promote_with_phrase_and_override_switches_and_logs(self):
        self._ready()
        before = AutomationLog.objects.count()
        response = self.client.post(
            reverse("ui:compare_promote"),
            {"phrase": "PROMOTE V9", "override": "on"},
        )
        self.assertIn("promoted=1", response["Location"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v9")
        self.assertEqual(AutomationLog.objects.count(), before + 1)
        log = AutomationLog.objects.order_by("-id").first()
        self.assertEqual(log.action, "STRATEGY_SWITCH")
        self.assertIn("V9 promoted", log.details)

    def test_promote_is_a_post_only_endpoint(self):
        response = self.client.get(reverse("ui:compare_promote"))
        self.assertEqual(response.status_code, 405)

    def test_rollback_switches_back_to_v8_and_logs(self):
        self._ready()
        self.settings.strategy = "v9"
        self.settings.save()
        before = AutomationLog.objects.count()
        response = self.client.post(reverse("ui:compare_rollback"))
        self.assertIn("rolledback=1", response["Location"])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")
        self.assertEqual(AutomationLog.objects.count(), before + 1)
        log = AutomationLog.objects.order_by("-id").first()
        self.assertEqual(log.action, "STRATEGY_SWITCH")
        self.assertIn("rolled back", log.details)

    def test_rollback_when_already_v8_logs_nothing(self):
        before = AutomationLog.objects.count()
        response = self.client.post(reverse("ui:compare_rollback"))
        self.assertIn("rolledback=1", response["Location"])
        self.assertEqual(AutomationLog.objects.count(), before)

    def test_the_error_flash_is_shown(self):
        html = self.client.get(reverse("ui:compare") + "?err=phrase").content.decode(
            "utf-8"
        )
        self.assertIn("type the confirmation phrase", html)

    def test_the_success_flash_is_shown(self):
        html = self.client.get(reverse("ui:compare") + "?promoted=1").content.decode(
            "utf-8"
        )
        self.assertIn("V9 is now the live strategy", html)
