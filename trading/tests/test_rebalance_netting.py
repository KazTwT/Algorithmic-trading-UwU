from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock
from trading.services.order_router import get_order_router


class RebalanceNettingTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Netting Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.bil = Stock.objects.create(
            ticker="BIL",
            name="SPDR Bloomberg 1-3 Month T-Bill ETF",
            latest_close_price=Decimal("91.67"),
            is_active=True,
        )
        self.router = get_order_router(self.portfolio)

    def _position(self, quantity, stock=None):
        return Position.objects.create(
            portfolio=self.portfolio,
            stock=stock or self.bil,
            quantity=quantity,
            average_cost=Decimal("91.67"),
            current_price=Decimal("91.67"),
            current_value=Decimal(str(quantity)) * Decimal("91.67"),
        )

    def test_net_delta_produces_one_sell_and_no_buy(self):
        self._position(10)
        with patch.object(self.router, "route_order") as route:
            route.side_effect = lambda **kwargs: type(
                "T", (), {"stock": kwargs["stock"], "quantity": kwargs["quantity"]}
            )()
            result = self.router.rebalance({self.bil: 5}, portfolio=self.portfolio)

        self.assertEqual(len(result["sells"]), 1)
        self.assertEqual(result["sells"][0].quantity, 5)
        self.assertEqual(result["buys"], [])

    def test_strategy_context_is_forwarded_to_every_order(self):
        # The risk gate must be able to tell a V10.1 rotation from a manual
        # order for the same ETF; otherwise a stale settings row re-introduces
        # the repeated BIL concentration rejection.
        self._position(10)
        seen = []

        def _capture(**kwargs):
            seen.append((kwargs["action"], kwargs.get("strategy_context")))
            return type(
                "T", (), {"stock": kwargs["stock"], "quantity": kwargs["quantity"]}
            )()

        with patch.object(self.router, "route_order", side_effect=_capture):
            self.router.rebalance(
                {self.bil: 5}, portfolio=self.portfolio, strategy_context="v10"
            )

        self.assertEqual(seen, [("SELL", "v10")])

    def test_open_order_blocks_new_rebalance_order(self):
        self._position(10)
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="BUY",
            quantity=1,
            status="SUBMITTED",
            is_settled=False,
        )
        with patch.object(self.router, "route_order") as route:
            result = self.router.rebalance({self.bil: 5}, portfolio=self.portfolio)

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})

    def test_open_sell_blocks_automated_buy(self):
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="SELL",
            quantity=1,
            status="SUBMITTED",
            is_settled=False,
        )
        with patch.object(self.router, "route_order") as route:
            result = self.router.rebalance({self.bil: 5}, portfolio=self.portfolio)

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})

    def test_one_share_delta_is_skipped(self):
        self._position(10)
        with patch.object(self.router, "route_order") as route:
            result = self.router.rebalance({self.bil: 11}, portfolio=self.portfolio)

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})

    def test_stale_unsettled_order_still_locks_the_symbol(self):
        # Age must not turn an unsettled broker order into permission for a
        # second order.  The row is surfaced, but the symbol stays locked until
        # it settles or is explicitly reconciled/cancelled.
        from datetime import timedelta

        from django.utils import timezone

        self._position(10)
        stale = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="BUY",
            quantity=1,
            status="SUBMITTED",
            is_settled=False,
        )
        Trade.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(minutes=31)
        )
        with patch.object(self.router, "route_order") as route:
            result = self.router.rebalance({self.bil: 5}, portfolio=self.portfolio)

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})

    def test_partially_filled_order_locks_the_symbol(self):
        self._position(10)
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="SELL",
            quantity=5,
            filled_quantity=2,
            status="PARTIALLY_FILLED",
            is_settled=False,
        )
        with patch.object(self.router, "route_order") as route:
            result = self.router.rebalance({self.bil: 0}, portfolio=self.portfolio)

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})
