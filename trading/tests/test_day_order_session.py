"""#59: DAY orders belong to a NYSE session, not a UTC calendar date."""

from datetime import date, datetime
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.market_calendar import (
    day_order_session,
    get_eastern_tz_for_date,
    next_trading_session,
)


class DayOrderSessionTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Day Order Session",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def test_after_hours_order_belongs_to_the_next_session(self):
        created = datetime(
            2026, 12, 1, 18, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        self.assertEqual(day_order_session(created), date(2026, 12, 2))

    def test_holiday_order_belongs_to_the_next_session(self):
        # Christmas 2026 is a market holiday.
        created = datetime(
            2026, 12, 25, 12, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 25)),
        )
        self.assertEqual(day_order_session(created), date(2026, 12, 28))

    def test_exact_early_close_boundary_belongs_to_next_session(self):
        created = datetime(
            2026, 12, 24, 13, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 24)),
        )
        self.assertEqual(day_order_session(created), date(2026, 12, 28))

    def test_after_christmas_eve_early_close_belongs_to_next_session(self):
        created = datetime(
            2026, 12, 24, 14, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 24)),
        )
        self.assertEqual(day_order_session(created), date(2026, 12, 28))

    def test_pre_open_on_an_early_close_day_is_that_session(self):
        created = datetime(
            2026, 11, 27, 8, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
        )
        self.assertEqual(day_order_session(created), date(2026, 11, 27))

    def test_after_an_early_close_belongs_to_the_next_session(self):
        # Black Friday 2026-11-27 closes at 13:00 ET; 14:00 is after the close.
        created = datetime(
            2026, 11, 27, 14, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
        )
        self.assertEqual(day_order_session(created), date(2026, 11, 30))

    def test_pre_open_order_belongs_to_that_same_session(self):
        monday = datetime(
            2026, 11, 30, 8, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 30)),
        )
        self.assertEqual(day_order_session(monday), date(2026, 11, 30))

    def test_sunday_order_belongs_to_monday(self):
        sunday = datetime(
            2026, 11, 29, 12, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 29)),
        )
        self.assertEqual(day_order_session(sunday), date(2026, 11, 30))

    def test_weekend_order_belongs_to_monday(self):
        saturday = datetime(
            2026, 11, 28, 12, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 28)),
        )
        self.assertEqual(day_order_session(saturday), date(2026, 11, 30))
        self.assertEqual(
            next_trading_session(date(2026, 11, 27)), date(2026, 11, 30)
        )

    def _order(self, *, external_order_id, created_at):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            time_in_force="DAY",
            status="PENDING",
            is_settled=False,
            external_order_id=external_order_id,
        )
        Trade.objects.filter(pk=trade.pk).update(created_at=created_at)
        return trade

    def test_saturday_order_fills_at_monday_open(self):
        from unittest.mock import patch

        from trading.services.order_router import get_order_router

        saturday = datetime(
            2026, 11, 28, 12, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 28)),
        )
        order = self._order(external_order_id="", created_at=saturday)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 11, 30, 9, 30,
                tzinfo=get_eastern_tz_for_date(date(2026, 11, 30)),
            ),
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("99.00")}
            )

        self.assertEqual([t.pk for t in filled], [order.pk])
        order.refresh_from_db()
        self.assertEqual(order.status, "FILLED")

    def test_paper_day_order_expires_at_its_session_close(self):
        from unittest.mock import patch

        from trading.services.order_router import get_order_router

        created = datetime(
            2026, 12, 1, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        order = self._order(external_order_id="", created_at=created)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 1, 17, 0,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("99.00")}
            )

        self.assertEqual(filled, [])
        order.refresh_from_db()
        self.assertEqual(order.status, "CANCELLED")
        self.assertIn("end of session", order.error_message)

    def test_paper_day_order_still_fills_before_its_session_close(self):
        from unittest.mock import patch

        from trading.services.order_router import get_order_router

        created = datetime(
            2026, 12, 1, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        order = self._order(external_order_id="", created_at=created)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 1, 15, 0,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("99.00")}
            )

        self.assertEqual([t.pk for t in filled], [order.pk])
        order.refresh_from_db()
        self.assertEqual(order.status, "FILLED")

    def test_paper_day_order_expires_at_an_early_close(self):
        from unittest.mock import patch

        from trading.services.order_router import get_order_router

        # Black Friday 2026-11-27 closes at 13:00 ET.
        created = datetime(
            2026, 11, 27, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
        )
        order = self._order(external_order_id="", created_at=created)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 11, 27, 14, 0,
                tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
            ),
        ):
            filled = get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("99.00")}
            )

        self.assertEqual(filled, [])
        order.refresh_from_db()
        self.assertEqual(order.status, "CANCELLED")

    def test_day_expiry_sweeper_uses_the_session_close_not_midnight(self):
        from unittest.mock import patch

        created = datetime(
            2026, 12, 1, 10, 10,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        order = self._order(external_order_id="", created_at=created)

        with patch(
            "trading.services.autotrader.timezone.now",
            return_value=datetime(
                2026, 12, 1, 10, 12,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ), patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 1, 17, 0,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ):
            AutoTraderService(portfolio=self.portfolio).sync_pending_trades()

        order.refresh_from_db()
        self.assertEqual(order.status, "EXPIRED")
        self.assertIn("end of session", order.error_message)

    def test_future_session_day_order_is_not_filled_before_its_open(self):
        from unittest.mock import patch

        from trading.services.order_router import get_order_router

        created = datetime(
            2026, 12, 1, 16, 30,
            tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
        )
        order = self._order(external_order_id="", created_at=created)
        router = get_order_router(self.portfolio)

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 1, 18, 58,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ):
            filled = router.evaluate_pending_orders(
                self.portfolio,
                ticks={"QQQ": Decimal("100.00")},
                session_guard=True,
            )

        self.assertEqual(filled, [])
        order.refresh_from_db()
        self.assertEqual(order.status, "PENDING")

        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 2, 9, 31,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 2)),
            ),
        ):
            filled = router.evaluate_pending_orders(
                self.portfolio,
                ticks={"QQQ": Decimal("99.00")},
                session_guard=True,
            )

        self.assertEqual([t.pk for t in filled], [order.pk])
        order.refresh_from_db()
        self.assertEqual(order.status, "FILLED")

    def test_evaluator_does_not_locally_expire_a_broker_day_order(self):
        from unittest.mock import MagicMock, patch

        from trading.services.order_router import get_order_router

        old = datetime(
            2026, 11, 27, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
        )
        self.settings.execution_mode = "broker"
        self.settings.save(update_fields=["execution_mode"])
        order = self._order(external_order_id="alp-live-1", created_at=old)
        executor = MagicMock()
        executor.update_trade_status.return_value = False

        with patch(
            "trading.services.order_router._is_broker_connected",
            return_value=True,
        ), patch(
            "trading.services.order_router._get_broker_executor",
            return_value=executor,
        ), patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=datetime(
                2026, 12, 1, 10, 0,
                tzinfo=get_eastern_tz_for_date(date(2026, 12, 1)),
            ),
        ):
            get_order_router(self.portfolio).evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": Decimal("100.00")}
            )

        order.refresh_from_db()
        # Not locally expired: the broker still owns the order.
        self.assertEqual(order.status, "PENDING")

    def test_sweeper_does_not_locally_expire_a_broker_day_order(self):
        old = datetime(
            2026, 11, 27, 10, 0,
            tzinfo=get_eastern_tz_for_date(date(2026, 11, 27)),
        )
        broker_order = self._order(external_order_id="alp-live-1", created_at=old)

        AutoTraderService(portfolio=self.portfolio).sync_pending_trades()

        broker_order.refresh_from_db()
        self.assertEqual(broker_order.status, "PENDING")


