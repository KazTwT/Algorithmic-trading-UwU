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

    def test_stale_open_order_does_not_block_forever(self):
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
            route.side_effect = lambda **kwargs: type(
                "T", (), {"stock": kwargs["stock"], "quantity": kwargs["quantity"]}
            )()
            result = self.router.rebalance({self.bil: 5}, portfolio=self.portfolio)

        self.assertEqual(len(result["sells"]), 1)
        self.assertEqual(result["sells"][0].quantity, 5)
