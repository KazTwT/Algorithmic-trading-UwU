from datetime import date, timedelta
from decimal import Decimal

from trading.tests.support import AuthenticatedTestCase as TestCase
from portfolio.models import Portfolio, Position
from trading.models import MomentumScore, PriceData, Stock, SystemSettings
from trading.services.multi_slot import MultiSlotEngine


class MultiSlotEngineTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.slot_mode = "multi_slot"
        self.settings.core_slots = 5
        self.settings.active_slots = 20
        self.settings.slot_max_weight = Decimal("0.0400")
        self.settings.core_keep_rank = 10
        self.settings.active_keep_rank = 40
        self.settings.active_min_hold_days = 0
        self.settings.active_max_changes = 5
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Multi Slot Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.today = date.today()
        self.stocks = []
        for idx in range(30):
            stock = Stock.objects.create(
                ticker=f"SLOT{idx:02d}",
                name=f"Slot {idx}",
                is_active=True,
                latest_close_price=Decimal("100.00"),
            )
            PriceData.objects.create(
                stock=stock,
                date=self.today,
                open_price=Decimal("100.00"),
                high=Decimal("101.00"),
                low=Decimal("99.00"),
                close=Decimal("100.00"),
                volume=1_000_000,
            )
            MomentumScore.objects.create(
                stock=stock,
                calculation_date=self.today,
                momentum_score=Decimal(str(1.0 - idx / 100.0)),
                period_start=self.today - timedelta(days=365),
                period_end=self.today,
            )
            self.stocks.append(stock)

    def test_default_slot_mode_is_v10_single(self):
        # The field default is pinned separately from the test row above.
        self.assertEqual(
            SystemSettings._meta.get_field("slot_mode").get_default(),
            "v10_single",
        )

    def test_multi_slot_allocates_5_core_20_active_and_caps_each_slot(self):
        plan = MultiSlotEngine(self.portfolio, self.settings).plan()
        self.assertTrue(plan["ready"], plan.get("message"))
        self.assertEqual(len(plan["core_ids"]), 5)
        self.assertEqual(len(plan["targets"]), 25)
        self.assertTrue(all(t["weight"] <= 0.04 for t in plan["targets"]))
        self.assertLessEqual(sum(t["weight"] for t in plan["targets"]), 0.951)
        self.assertLessEqual(
            max(t["weight"] for t in plan["targets"]),
            0.04,
        )

    def test_existing_core_is_kept_inside_keep_rank(self):
        core_stock = self.stocks[7]
        Position.objects.create(
            portfolio=self.portfolio,
            stock=core_stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("10000.00"),
            is_long_term=True,
        )
        plan = MultiSlotEngine(self.portfolio, self.settings).plan()
        self.assertIn(core_stock.id, plan["core_ids"])

    def test_active_turnover_is_capped(self):
        self.settings.active_keep_rank = 5
        self.settings.active_max_changes = 2
        self.settings.save()
        for stock in self.stocks[20:30]:
            Position.objects.create(
                portfolio=self.portfolio,
                stock=stock,
                quantity=10,
                average_cost=Decimal("100.00"),
                current_price=Decimal("100.00"),
                current_value=Decimal("1000.00"),
            )
        plan = MultiSlotEngine(self.portfolio, self.settings).plan()
        active_targets = [t for t in plan["targets"] if t["slot"] == "active"]
        self.assertLessEqual(len(active_targets), 2)

    def test_missing_scores_returns_not_ready(self):
        MomentumScore.objects.all().delete()
        plan = MultiSlotEngine(self.portfolio, self.settings).plan()
        self.assertFalse(plan["ready"])
        self.assertIn("momentum scores", plan["message"])

    def test_settings_post_cannot_enable_multi_slot(self):
        # #100: multi-slot is research-only and must never become the live
        # strategy through the settings form.
        response = self.client.post(
            "/settings/save/",
            {
                "strategy": "v10",
                "slot_mode": "multi_slot",
                "core_slots": "5",
                "active_slots": "20",
                "slot_max_weight": "0.0400",
                "max_capital_per_stock": "5000",
            },
        )
        self.assertIn(response.status_code, (200, 302))
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.slot_mode, "v10_single")
        # Research knobs are harmless and may still be recorded.
        self.assertEqual(self.settings.core_slots, 5)
        self.assertEqual(self.settings.active_slots, 20)
