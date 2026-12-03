"""A partial broker sync must not be persisted as a fresh successful sync."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.alpaca_client import AlpacaExecutionService
from trading.services.market_calendar import to_eastern_time
from trading.services.snaptrade_client import TradingExecutor


class _Response:
    def __init__(self, body):
        self.body = body


class _PartialBalanceAccountInfo:
    """Positions answer, but every balance/equity endpoint fails."""

    def get_all_account_positions(self, **kwargs):
        return _Response(
            {
                "results": [
                    {
                        "symbol": "BIL",
                        "units": 10,
                        "price": 100.0,
                        "market_value": 1000.0,
                        "average_purchase_price": 100.0,
                    }
                ]
            }
        )

    def get_user_account_balance(self, **kwargs):
        raise RuntimeError("balance endpoint 503")

    def list_all_user_accounts(self, **kwargs):
        raise RuntimeError("accounts endpoint 503")

    def list_user_accounts(self, **kwargs):
        raise RuntimeError("accounts endpoint 503")

    def get_account_details(self, **kwargs):
        raise RuntimeError("details endpoint 503")

    def get_user_account_orders_v2(self, **kwargs):
        return _Response({"orders": []})


class _PartialBalanceSnapTrade:
    def __init__(self):
        self.account_information = _PartialBalanceAccountInfo()


class _CashOnlyBalanceAccountInfo:
    """Re-linked Alpaca Paper shape: cash only, no total/equity anywhere."""

    def get_all_account_positions(self, **kwargs):
        return _Response(
            {
                "results": [
                    {
                        "symbol": "BIL",
                        "units": 10,
                        "price": 100.0,
                        "market_value": 1000.0,
                        "average_purchase_price": 100.0,
                    }
                ]
            }
        )

    def get_user_account_balance(self, **kwargs):
        return _Response({"balances": [{"currency": "USD", "cash": 5000.0}]})

    def list_all_user_accounts(self, **kwargs):
        return _Response(
            [
                {
                    "id": "cash-only-account",
                    "number": "PA123456",
                    "name": "Alpaca Paper",
                    "balance": {"cash": 5000.0},
                }
            ]
        )

    def list_user_accounts(self, **kwargs):
        return self.list_all_user_accounts(**kwargs)

    def get_account_details(self, **kwargs):
        return _Response(
            {
                "id": "cash-only-account",
                "number": "PA123456",
                "is_paper": True,
                "balance": {"cash": 5000.0},
            }
        )

    def get_user_account_orders_v2(self, **kwargs):
        return _Response({"orders": []})


class _CashOnlyBalanceSnapTrade:
    def __init__(self):
        self.account_information = _CashOnlyBalanceAccountInfo()


class SnapTradeCashOnlyBalanceTests(TestCase):
    def setUp(self):
        self.old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)

    def test_cash_plus_positions_confirms_the_book(self):
        portfolio = Portfolio.objects.create(
            name="Cash Only Alpaca Paper",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("5000.00"),
            last_synced_at=self.old_sync,
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _CashOnlyBalanceSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertTrue(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "OK")
        self.assertEqual(portfolio.current_cash, Decimal("5000.00"))
        self.assertEqual(portfolio.broker_total_equity, Decimal("6000.00"))
        self.assertEqual(portfolio.total_value, Decimal("6000.00"))
        self.assertIsNotNone(portfolio.last_synced_at)
        self.assertNotEqual(portfolio.last_synced_at, self.old_sync)

        position = Position.objects.get(
            portfolio=portfolio, stock__ticker="BIL"
        )
        self.assertEqual(position.quantity, 10)


class _TruncatedCashOnlyAccountInfo(_CashOnlyBalanceAccountInfo):
    """Cash-only balance plus a positions list that omits a real holding."""

    def get_all_account_positions(self, **kwargs):
        return _Response(
            {
                "results": [
                    {
                        "symbol": "BIL",
                        "units": 10,
                        "price": 100.0,
                        "market_value": 1000.0,
                        "average_purchase_price": 100.0,
                    }
                ]
            }
        )


class _TruncatedCashOnlySnapTrade:
    def __init__(self):
        self.account_information = _TruncatedCashOnlyAccountInfo()


class SnapTradeTruncatedCashOnlyTests(TestCase):
    def test_truncated_positions_do_not_zero_local_holdings_or_report_ok(self):
        portfolio = Portfolio.objects.create(
            name="Truncated Cash Only",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("7000.00"),
            last_synced_at=timezone.now() - timedelta(hours=2),
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        bil = Stock.objects.create(ticker="BIL", name="T-Bills")
        qqq = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        Position.objects.create(
            portfolio=portfolio,
            stock=bil,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        Position.objects.create(
            portfolio=portfolio,
            stock=qqq,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _TruncatedCashOnlySnapTrade()
        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertFalse(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertIn("cash-only balance", portfolio.broker_sync_error)
        self.assertEqual(
            Position.objects.get(
                portfolio=portfolio, stock=qqq
            ).quantity,
            10,
        )
        self.assertEqual(
            Position.objects.get(
                portfolio=portfolio, stock=bil
            ).quantity,
            10,
        )


class _SoldOutCashOnlyAccountInfo(_CashOnlyBalanceAccountInfo):
    """Cash-only balance, empty positions, and a confirmed filled SELL."""

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response({"balances": [{"currency": "USD", "cash": 6000.0}]})

    def list_all_user_accounts(self, **kwargs):
        return _Response(
            [
                {
                    "id": "cash-only-account",
                    "number": "PA123456",
                    "name": "Alpaca Paper",
                    "balance": {"cash": 6000.0},
                }
            ]
        )

    def get_account_details(self, **kwargs):
        return _Response(
            {
                "id": "cash-only-account",
                "number": "PA123456",
                "is_paper": True,
                "balance": {"cash": 6000.0},
            }
        )

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "ord-sell",
                        "status": "FILLED",
                        "action": "SELL",
                        "symbol": "BIL",
                        "total_quantity": 10,
                        "filled_quantity": 10,
                        "execution_price": 100.0,
                    }
                ]
            }
        )


class _SoldOutCashOnlySnapTrade:
    def __init__(self):
        self.account_information = _SoldOutCashOnlyAccountInfo()


class SnapTradeSoldOutCashOnlyTests(TestCase):
    def test_confirmed_full_sale_closes_the_row_and_sync_recovers(self):
        portfolio = Portfolio.objects.create(
            name="Sold Out Cash Only",
            initial_cash=Decimal("6000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("6000.00"),
            last_synced_at=timezone.now() - timedelta(hours=2),
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        bil = Stock.objects.create(ticker="BIL", name="T-Bills")
        Position.objects.create(
            portfolio=portfolio,
            stock=bil,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        sell = Trade.objects.create(
            portfolio=portfolio,
            stock=bil,
            trade_type="SELL",
            order_type="MARKET",
            quantity=10,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="ord-sell",
            is_settled=False,
        )

        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _SoldOutCashOnlySnapTrade()
        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)
            # A second sync must stay healthy: the phantom row is gone and the
            # imported trade is already settled.
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        sell.refresh_from_db()
        self.assertTrue(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "OK")
        self.assertEqual(portfolio.broker_sync_error, "")
        self.assertEqual(portfolio.current_cash, Decimal("6000.00"))
        self.assertEqual(portfolio.total_value, Decimal("6000.00"))
        self.assertEqual(
            Position.objects.get(
                portfolio=portfolio, stock=bil
            ).quantity,
            0,
        )
        self.assertEqual(sell.status, "FILLED")
        self.assertTrue(sell.is_settled)


class _MalformedOrderAccountInfo(_CashOnlyBalanceAccountInfo):
    """Cash-only book plus one unparseable order ahead of a good one."""

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "bad-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "symbol": "QQQ",
                        "total_quantity": 1e300,
                        "filled_quantity": 1e300,
                        "execution_price": 100.0,
                    },
                    {
                        "brokerage_order_id": "good-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "symbol": "BIL",
                        "total_quantity": 10,
                        "filled_quantity": 10,
                        "execution_price": 100.0,
                    },
                ]
            }
        )


class _MalformedOrderSnapTrade:
    def __init__(self):
        self.account_information = _MalformedOrderAccountInfo()


class SnapTradeMalformedOrderTests(TestCase):
    def test_malformed_order_does_not_abort_import_or_report_ok(self):
        """#288: skip the bad order, keep importing, and fail the sync closed."""
        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Malformed Order Portfolio",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("6000.00"),
            last_synced_at=old_sync,
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _MalformedOrderSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertFalse(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertIn("order import", portfolio.broker_sync_error)
        # A partial sync must not advance the last fully confirmed timestamp.
        self.assertEqual(portfolio.last_synced_at, old_sync)
        self.assertTrue(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="good-order"
            ).exists()
        )
        self.assertFalse(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="bad-order"
            ).exists()
        )


class _MissingTickerOrderAccountInfo(_CashOnlyBalanceAccountInfo):
    """An order whose symbol cannot be resolved must not disappear silently."""

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "no-ticker-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "total_quantity": 5,
                        "filled_quantity": 5,
                        "execution_price": 100.0,
                    },
                    {
                        "brokerage_order_id": "good-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "symbol": "BIL",
                        "total_quantity": 10,
                        "filled_quantity": 10,
                        "execution_price": 100.0,
                    },
                ]
            }
        )


class _MissingTickerOrderSnapTrade:
    def __init__(self):
        self.account_information = _MissingTickerOrderAccountInfo()


class SnapTradeMissingTickerOrderTests(TestCase):
    def test_order_without_ticker_fails_the_sync_closed(self):
        """#288: an unresolvable order is a partial import, not a silent skip."""
        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Missing Ticker Portfolio",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("6000.00"),
            last_synced_at=old_sync,
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _MissingTickerOrderSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            with self.assertLogs(
                "trading.services.snaptrade_client", level="WARNING"
            ) as logs:
                executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertFalse(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertIn("no-ticker-order", portfolio.broker_sync_error)
        self.assertEqual(portfolio.last_synced_at, old_sync)
        self.assertTrue(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="good-order"
            ).exists()
        )
        self.assertFalse(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="no-ticker-order"
            ).exists()
        )
        self.assertTrue(
            any("without a resolvable ticker" in line for line in logs.output)
        )


class _RetryMalformedOrderAccountInfo(_CashOnlyBalanceAccountInfo):
    """The first payload is unparseable; a later sync can repair it."""

    def __init__(self):
        self.bad_quantity = 1e300

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "bad-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "symbol": "QQQ",
                        "total_quantity": self.bad_quantity,
                        "filled_quantity": self.bad_quantity,
                        "execution_price": 100.0,
                    },
                    {
                        "brokerage_order_id": "good-order",
                        "status": "FILLED",
                        "action": "BUY",
                        "symbol": "BIL",
                        "total_quantity": 10,
                        "filled_quantity": 10,
                        "execution_price": 100.0,
                    },
                ]
            }
        )


class _RetryMalformedOrderSnapTrade:
    def __init__(self):
        self.account_information = _RetryMalformedOrderAccountInfo()


class SnapTradeMalformedOrderRetryTests(TestCase):
    def test_failed_order_is_retried_without_duplicating_good_orders(self):
        """#288: the next sync imports the repaired order exactly once."""
        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Malformed Order Retry Portfolio",
            initial_cash=Decimal("5000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("6000.00"),
            last_synced_at=old_sync,
            snaptrade_user_id="cash-only-user",
            snaptrade_account_id="cash-only-account",
            snaptrade_user_secret="cash-only-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _RetryMalformedOrderSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertFalse(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="bad-order"
            ).exists()
        )
        self.assertEqual(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="good-order"
            ).count(),
            1,
        )

        executor.snaptrade.account_information.bad_quantity = 5
        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertTrue(portfolio._broker_sync_ok)
        self.assertEqual(portfolio.sync_status, "OK")
        self.assertNotEqual(portfolio.last_synced_at, old_sync)
        self.assertEqual(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="bad-order"
            ).count(),
            1,
        )
        self.assertEqual(
            Trade.objects.filter(
                portfolio=portfolio, external_order_id="good-order"
            ).count(),
            1,
        )


class _PartialAlpacaClient:
    is_paper = True

    def get_account(self):
        # Cash is present, equity is missing: the account is not confirmed.
        return {"cash": "1000.00"}

    def list_positions(self):
        return []


class SnapTradePartialSyncTests(TestCase):
    def setUp(self):
        self.old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        self.portfolio = Portfolio.objects.create(
            name="Partial SnapTrade Portfolio",
            initial_cash=Decimal("534.21"),
            current_cash=Decimal("534.21"),
            total_value=Decimal("1534.21"),
            broker_total_equity=Decimal("2000.00"),
            broker_buying_power=Decimal("534.21"),
            last_synced_at=self.old_sync,
            snaptrade_user_id="snap-partial-user",
            snaptrade_account_id="snap-partial-account",
            snaptrade_user_secret="snap-partial-secret",
            is_active=True,
        )

    def test_partial_sync_is_not_persisted_as_ok(self):
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _PartialBalanceSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(self.portfolio)

        self.assertFalse(self.portfolio._broker_sync_ok)
        self.assertIn("balance", self.portfolio._broker_sync_error)

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.sync_status, "PARTIAL")
        self.assertEqual(self.portfolio.last_synced_at, self.old_sync)
        # The reason is persisted, so it survives a daemon restart.
        self.assertIn("balance", self.portfolio.broker_sync_error)
        self.assertIsNotNone(self.portfolio.last_sync_attempt_at)
        self.assertFalse(self.portfolio.last_sync_attempt_ok)
        self.assertIn("balance", self.portfolio.last_sync_attempt_error)
        restarted = Portfolio.objects.get(pk=self.portfolio.pk)
        self.assertIn("balance", restarted.broker_sync_error)
        # The failed balance endpoint must not invent equity from stale cash.
        self.assertEqual(self.portfolio.broker_total_equity, Decimal("2000.00"))
        self.assertEqual(self.portfolio.current_cash, Decimal("534.21"))

        # Positions that the broker did confirm are still reconciled.
        position = Position.objects.get(
            portfolio=self.portfolio, stock__ticker="BIL"
        )
        self.assertEqual(position.quantity, 10)

        logs = AutomationLog.objects.filter(action="BROKER_SYNC").order_by("-id")
        self.assertFalse(logs.filter(status="SUCCESS").exists())
        latest = logs.first()
        self.assertIsNotNone(latest)
        self.assertEqual(latest.status, "WARNING")
        self.assertIn("Partial broker sync", latest.details)


class _EmptyPartialAccountInfo(_PartialBalanceAccountInfo):
    """Positions answer with an empty list, but every balance endpoint fails."""

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})


class _EmptyPartialSnapTrade:
    def __init__(self):
        self.account_information = _EmptyPartialAccountInfo()


class SnapTradeEmptyPartialBookTests(TestCase):
    def test_empty_partial_positions_do_not_zero_the_local_book(self):
        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Empty Partial Portfolio",
            initial_cash=Decimal("534.21"),
            current_cash=Decimal("534.21"),
            total_value=Decimal("1534.21"),
            broker_total_equity=Decimal("2000.00"),
            broker_buying_power=Decimal("534.21"),
            last_synced_at=old_sync,
            snaptrade_user_id="snap-empty-user",
            snaptrade_account_id="snap-empty-account",
            snaptrade_user_secret="snap-empty-secret",
            is_active=True,
        )
        stock = Stock.objects.create(ticker="BIL", name="SPDR 1-3 Month T-Bill ETF")
        Position.objects.create(
            portfolio=portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _EmptyPartialSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertFalse(portfolio._broker_sync_ok)
        self.assertIn("balance", portfolio._broker_sync_error)
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertEqual(portfolio.last_synced_at, old_sync)
        # The empty positions answer came with an unconfirmed balance; it
        # cannot be trusted to mean "the account is flat".
        position = Position.objects.get(portfolio=portfolio, stock=stock)
        self.assertEqual(position.quantity, 10)


class PartialSyncViewTests(TestCase):
    def test_sync_view_does_not_arm_partial_sync(self):
        settings = SystemSettings.get_settings()
        settings.execution_mode = "paper"
        settings.auto_trading_enabled = False
        settings.rapid_fire_enabled = False
        settings.target_portfolio = None
        settings.save()

        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Partial View Portfolio",
            initial_cash=Decimal("534.21"),
            current_cash=Decimal("534.21"),
            total_value=Decimal("1534.21"),
            broker_total_equity=Decimal("2000.00"),
            last_synced_at=old_sync,
            snaptrade_user_id="snap-view-user",
            snaptrade_account_id="snap-view-account",
            snaptrade_user_secret="snap-view-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _PartialBalanceSnapTrade()

        with (
            patch(
                "trading.services.snaptrade_client.get_trading_executor",
                return_value=executor,
            ),
            patch("trading.services.autotrader.AutoTrader"),
        ):
            response = self.client.post(
                reverse("trading:sync_portfolio", args=[portfolio.id])
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertTrue(payload["partial"])
        self.assertEqual(payload["sync_status"], "PARTIAL")
        self.assertNotIn("fully synced", payload["message"].lower())
        self.assertEqual(
            payload["last_synced_at"],
            to_eastern_time(old_sync).strftime("%Y-%m-%d %H:%M:%S ET"),
        )

        settings.refresh_from_db()
        self.assertFalse(settings.auto_trading_enabled)
        self.assertFalse(settings.rapid_fire_enabled)
        self.assertEqual(settings.execution_mode, "paper")
        self.assertIsNone(settings.target_portfolio_id)
        portfolio.refresh_from_db()
        self.assertEqual(portfolio.last_synced_at, old_sync)


class _PositionsDownAccountInfo:
    def get_all_account_positions(self, **kwargs):
        raise RuntimeError("positions endpoint 503")


class _PositionsDownSnapTrade:
    def __init__(self):
        self.account_information = _PositionsDownAccountInfo()


class SnapTradePositionsOutageAttemptTests(TestCase):
    def test_positions_outage_is_recorded_as_a_failed_attempt(self):
        portfolio = Portfolio.objects.create(
            name="Positions Outage Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-pos-user",
            snaptrade_account_id="snap-pos-account",
            snaptrade_user_secret="snap-pos-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _PositionsDownSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertIsNotNone(portfolio.last_sync_attempt_at)
        self.assertFalse(portfolio.last_sync_attempt_ok)
        self.assertIn("positions", portfolio.last_sync_attempt_error)


class SyncEndpointDoesNotArmTradingTests(TestCase):
    def test_confirmed_sync_does_not_reenable_automation(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.auto_trading_enabled = False
        settings_obj.rapid_fire_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save()

        portfolio = Portfolio.objects.create(
            name="Sync Does Not Arm",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="sync-arm-user",
            snaptrade_account_id="sync-arm-account",
            snaptrade_user_secret="sync-arm-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _StableOrdersSnapTrade()

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch("trading.services.autotrader.AutoTrader"),
        ):
            response = self.client.post(
                reverse("trading:sync_portfolio", args=[portfolio.id])
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])

        settings_obj.refresh_from_db()
        self.assertFalse(settings_obj.auto_trading_enabled)
        self.assertFalse(settings_obj.rapid_fire_enabled)
        self.assertEqual(settings_obj.execution_mode, "broker")
        self.assertEqual(settings_obj.target_portfolio_id, portfolio.id)


class AlpacaPartialSyncTests(TestCase):
    def test_missing_equity_is_partial_not_ok(self):
        old_sync = timezone.now().replace(microsecond=0) - timedelta(hours=2)
        portfolio = Portfolio.objects.create(
            name="Partial Alpaca Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            broker_total_equity=Decimal("5000.00"),
            last_synced_at=old_sync,
            is_active=True,
        )
        service = AlpacaExecutionService(client=_PartialAlpacaClient())

        service.sync_portfolio_positions(portfolio)

        self.assertFalse(portfolio._broker_sync_ok)
        self.assertIn("cash/equity", portfolio._broker_sync_error)

        portfolio.refresh_from_db()
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertEqual(portfolio.last_synced_at, old_sync)
        self.assertEqual(portfolio.broker_total_equity, Decimal("5000.00"))


class _OrdersFailAccountInfo:
    """Book and balance answer, but the trade-history endpoint fails."""

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response([{"cash": 1000.0, "total": 1000.0}])

    def get_user_account_orders_v2(self, **kwargs):
        raise RuntimeError("orders endpoint 503")


class _OrdersFailSnapTrade:
    def __init__(self):
        self.account_information = _OrdersFailAccountInfo()


class SnapTradeOrdersOutageTests(TestCase):
    def test_orders_outage_is_not_reported_as_a_full_sync(self):
        portfolio = Portfolio.objects.create(
            name="Orders Outage Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-orders-user",
            snaptrade_account_id="snap-orders-account",
            snaptrade_user_secret="snap-orders-secret",
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _OrdersFailSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertFalse(portfolio._broker_sync_ok)
        self.assertIn("orders", portfolio._broker_sync_error)
        self.assertEqual(portfolio.sync_status, "PARTIAL")


class _StableOrdersAccountInfo:
    """Positions and balance confirm; the same FILLED order is returned."""

    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response([{"cash": 1000.0, "total": 1000.0}])

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "ord-777",
                        "symbol": {"symbol": {"raw_symbol": "QQQ"}},
                        "action": "BUY",
                        "status": "EXECUTED",
                        "total_quantity": 1,
                        "filled_quantity": 1,
                        "execution_price": 100.0,
                    }
                ]
            }
        )


class _StableOrdersSnapTrade:
    def __init__(self):
        self.account_information = _StableOrdersAccountInfo()


class SnapTradeUnchangedOrderTests(TestCase):
    def test_unchanged_order_is_not_re_saved(self):
        from trading.models import Stock

        portfolio = Portfolio.objects.create(
            name="Stable Orders Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-stable-user",
            snaptrade_account_id="snap-stable-account",
            snaptrade_user_secret="snap-stable-secret",
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="ord-777",
            is_settled=False,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _StableOrdersSnapTrade()

        def audit_count():
            import json
            from pathlib import Path

            path = Path(settings.TRADE_AUDIT_LOG_FILE)
            if not path.exists():
                return 0
            count = 0
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                if record.get("trade_id") == trade.id:
                    count += 1
            return count

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)
            trade.refresh_from_db()
            self.assertEqual(trade.status, "FILLED")
            first_count = audit_count()

            executor.sync_portfolio_positions(portfolio)
            trade.refresh_from_db()

        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(audit_count(), first_count)


class _CancelledPartialAccountInfo:
    def get_all_account_positions(self, **kwargs):
        return _Response({"results": []})

    def get_user_account_balance(self, **kwargs):
        return _Response([{"cash": 1000.0, "total": 1000.0}])

    def get_user_account_orders_v2(self, **kwargs):
        return _Response(
            {
                "orders": [
                    {
                        "brokerage_order_id": "ord-cancel-1",
                        "symbol": {"symbol": {"raw_symbol": "QQQ"}},
                        "action": "BUY",
                        "status": "CANCELED",
                        "total_quantity": 1,
                        "filled_quantity": 1,
                        "execution_price": 100.0,
                    }
                ]
            }
        )


class _CancelledPartialSnapTrade:
    def __init__(self):
        self.account_information = _CancelledPartialAccountInfo()


class SnapTradeTerminalPartialTests(TestCase):
    def test_terminal_partial_is_marked_settled_when_positions_confirm(self):
        from trading.models import Stock

        portfolio = Portfolio.objects.create(
            name="Cancelled Partial Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-cancel-user",
            snaptrade_account_id="snap-cancel-account",
            snaptrade_user_secret="snap-cancel-secret",
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            external_order_id="ord-cancel-1",
            filled_quantity=1,
            filled_price=Decimal("100.00"),
            is_settled=False,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = _CancelledPartialSnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")
        self.assertTrue(trade.is_settled)
