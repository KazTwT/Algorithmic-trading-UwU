"""Regression tests for the V10.1 runtime guards and cash-only policy."""

import uuid
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from trading.tests.support import (
    AuthenticatedTestCase as TestCase,
    lock_held_by_another_process,
)
from django.utils import timezone

from portfolio.models import Portfolio, Trade
from trading.models import PriceData, Stock, SystemSettings, TradingSignal
from trading.services.market_calendar import expected_decision_session
from trading.services.process_lock import (
    InterProcessLock,
    _lock_path,
    pending_order_fill_lock_name,
    portfolio_rebalance_lock_name,
    portfolio_sync_lock,
)
from trading.services.snaptrade_client import (
    TradingExecutor,
    _best_buying_power,
)
from trading.services.v10_history import (
    ensure_v10_history,
    history_is_stale,
    refresh_v10_history_if_stale,
)

ET = dt_timezone.utc  # explicit UTC inputs below avoid local-time ambiguity


class ExpectedDecisionSessionTests(SimpleTestCase):
    def test_pre_open_uses_prior_session(self):
        # Monday 2026-11-30 09:00 ET = 14:00 UTC.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 30, 14, 0, tzinfo=ET)),
            date(2026, 11, 27),
        )

    def test_during_session_still_uses_prior_session(self):
        # Monday 2026-11-30 12:00 ET = 17:00 UTC.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 30, 17, 0, tzinfo=ET)),
            date(2026, 11, 27),
        )

    def test_after_close_uses_just_completed_session(self):
        # Monday 2026-11-30 16:05 ET = 21:05 UTC. The Monday close is final
        # and is the signal for Tuesday's open.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 30, 21, 5, tzinfo=ET)),
            date(2026, 11, 30),
        )

    def test_early_close_is_final_at_one_pm(self):
        # 2026-11-27 is a 13:00 ET early close; 18:05 UTC = 13:05 ET.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 27, 18, 5, tzinfo=ET)),
            date(2026, 11, 27),
        )

    def test_exact_regular_close_is_final(self):
        self.assertEqual(
            # 16:00 ET = 21:00 UTC.
            expected_decision_session(datetime(2026, 11, 30, 21, 0, tzinfo=ET)),
            date(2026, 11, 30),
        )

    def test_exact_early_close_is_final(self):
        # 13:00 ET = 18:00 UTC.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 27, 18, 0, tzinfo=ET)),
            date(2026, 11, 27),
        )

    def test_minute_before_early_close_is_not_stale(self):
        # 12:59 ET = 17:59 UTC; Thanksgiving Nov 26 means the prior session is Nov 25.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 27, 17, 59, tzinfo=ET)),
            date(2026, 11, 25),
        )

    def test_holiday_close_uses_the_last_session(self):
        # Christmas 2026 is a holiday; 16:05 ET = 21:05 UTC.
        self.assertEqual(
            expected_decision_session(datetime(2026, 12, 25, 21, 5, tzinfo=ET)),
            date(2026, 12, 24),
        )

    def test_weekend_uses_friday(self):
        # Saturday 2026-11-28 12:00 ET.
        self.assertEqual(
            expected_decision_session(datetime(2026, 11, 28, 17, 0, tzinfo=ET)),
            date(2026, 11, 27),
        )


class CashOnlyBuyingPowerTests(SimpleTestCase):
    def test_regt_margin_power_is_ignored(self):
        entry = {
            "cash": 4_000,
            "cash_buying_power": 4_000,
            "regt_buying_power": 20_000,
            "buying_power": 20_000,
        }
        self.assertEqual(_best_buying_power([entry], reference_equity=10_000), 4_000)

    def test_equity_is_not_a_cash_source(self):
        self.assertIsNone(
            _best_buying_power(
                [{"regt_buying_power": 50_000, "buying_power": 50_000}],
                reference_equity=100_000,
            )
        )

    def test_absurd_cash_value_is_rejected(self):
        entry = {"cash_buying_power": 50_000_000, "cash": 5_000}
        self.assertEqual(_best_buying_power([entry], reference_equity=10_000), 5_000)

    def test_non_marginable_power_is_a_cash_source(self):
        entry = {
            "non_marginable_buying_power": 3_000,
            "regt_buying_power": 60_000,
        }
        self.assertEqual(_best_buying_power([entry], reference_equity=10_000), 3_000)

    def test_generic_buying_power_is_never_a_cash_source(self):
        """Alpaca reports 2x equity here; it must not size a cash-only order."""
        entry = {"buying_power": 20_000, "regt_buying_power": 20_000}
        self.assertIsNone(_best_buying_power([entry], reference_equity=10_000))


class AvailableCashPolicyTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Cash Policy Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("2500.00"),
            total_value=Decimal("10000.00"),
            broker_total_equity=Decimal("10000.00"),
            broker_buying_power=Decimal("20000.00"),
            is_active=True,
        )
        self.executor = TradingExecutor.__new__(TradingExecutor)

    def test_positive_ledger_cash_wins_over_margin_power(self):
        self.assertEqual(
            self.executor.get_available_cash_for_trading(self.portfolio),
            Decimal("2500.00"),
        )

    def test_negative_cash_does_not_fall_back_to_equity(self):
        self.portfolio.current_cash = Decimal("-500.00")
        self.portfolio.broker_buying_power = Decimal("0.00")
        self.assertEqual(
            self.executor.get_available_cash_for_trading(self.portfolio),
            Decimal("0.00"),
        )


class PortfolioLockedContextTests(TestCase):
    def test_portfolio_locked_refreshes_and_releases(self):
        from trading.services.process_lock import portfolio_locked

        portfolio = Portfolio.objects.create(
            name="Locked Refresh Portfolio",
            initial_cash=Decimal("100.00"),
            current_cash=Decimal("100.00"),
            total_value=Decimal("100.00"),
            is_active=True,
        )
        stale = Portfolio.objects.get(pk=portfolio.pk)
        Portfolio.objects.filter(pk=portfolio.pk).update(current_cash=Decimal("50.00"))

        with portfolio_locked(stale) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(stale.current_cash, Decimal("50.00"))

        # The OS lock must be released for the next cycle.
        from trading.services.process_lock import (
            InterProcessLock,
            portfolio_rebalance_lock_name,
        )

        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        lock.release()


class CrossProcessRebalanceLockTests(TestCase):
    def test_only_one_process_can_hold_the_same_lock(self):
        name = portfolio_rebalance_lock_name("lock-test")
        first = InterProcessLock(name)
        second = InterProcessLock(name)
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
        finally:
            first.release()
            second.release()
        third = InterProcessLock(name)
        try:
            self.assertTrue(third.acquire())
        finally:
            third.release()

    def test_rebalance_skips_when_another_process_holds_the_lock(self):
        from trading.services.autotrader import AutoTraderService

        portfolio = Portfolio.objects.create(
            name="Locked Rebalance Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        service = AutoTraderService(portfolio=portfolio)
        cache.delete(f"autotrader_rebalance_lock_{portfolio.pk}")
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            with patch.object(service.order_router, "rebalance") as route:
                result = service.rebalance({})
            route.assert_not_called()
            self.assertEqual(result, {"sells": [], "buys": []})
        finally:
            lock.release()

    def test_sor_order_lock_is_os_backed_not_locmem(self):
        from trading.services import order_router as router_module

        key = f"sor-regression-{uuid.uuid4().hex}"
        # Before #135 this path used cache.add; LocMem is per-process and a
        # daemon/web pair could both route the same symbol.  It must not depend
        # on the cache any more.
        with patch.object(router_module.cache, "add", return_value=False):
            acquired, token = router_module._acquire_sor_lock(key)

        self.assertTrue(acquired)
        self.assertNotEqual(token, "reentrant")
        try:
            contender = InterProcessLock(f"sor:{key}")
            self.assertFalse(contender.acquire())
            contender.release()
        finally:
            router_module._release_sor_lock(key, token)

        again = InterProcessLock(f"sor:{key}")
        self.assertTrue(again.acquire())
        again.release()

    def test_guarded_overnight_execution_skips_when_the_portfolio_lock_is_held(self):
        from trading.services.autotrader import AutoTraderService

        portfolio = Portfolio.objects.create(
            name="Locked Overnight Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        service = AutoTraderService(portfolio=portfolio)
        plan = {
            "strategy": "v10",
            "regime": "RISK_ON",
            "holdings": "QQQ",
            "targets": [],
            "equity": Decimal("10000.00"),
            "as_of": date(2026, 12, 1),
            "notes": [],
            "allocations": {},
        }
        engine = SimpleNamespace(latest_quotes=lambda: {})

        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            with patch(
                "trading.services.overnight_execution.OvernightExecutionService"
            ) as overnight_cls:
                result = service._execute_guarded_overnight(plan, engine)
        finally:
            lock.release()

        overnight_cls.return_value.execute.assert_not_called()
        self.assertFalse(result["success"])
        self.assertEqual(result["overnight"]["code"], "REBALANCE_LOCK_HELD")

    def test_manual_rebalance_endpoint_returns_409_when_lock_is_held(self):
        from django.urls import reverse

        portfolio = Portfolio.objects.create(
            name="Locked Manual Rebalance Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            response = self.client.post(
                reverse("trading:execute_all_rebalance"),
                {"portfolio_id": portfolio.id},
            )
        finally:
            lock.release()
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["success"])
        self.assertFalse(Trade.objects.filter(portfolio=portfolio).exists())

    def test_manual_rebalance_syncs_after_sells_inside_its_own_lock(self):
        """#278: the view's post-sell sync must reuse the lock it already holds."""
        from django.urls import reverse

        portfolio = Portfolio.objects.create(
            name="Manual Rebalance Sync Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "broker"
        settings_obj.save(update_fields=["execution_mode"])

        class _SyncRecordingExecutor:
            def __init__(self):
                self.sync_calls = 0

            @portfolio_sync_lock
            def sync_portfolio_positions(self, portfolio, user_secret=None):
                self.sync_calls += 1
                return list(portfolio.positions.all())

        executor = _SyncRecordingExecutor()
        risk = SimpleNamespace(
            is_kill_switch_active=lambda: (False, ""),
            check_circuit_breaker=lambda p: {"triggered": False},
        )
        sold = [{"id": 1, "ticker": "QQQ"}]

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
            patch(
                "trading.services.risk_manager.get_risk_manager",
                return_value=risk,
            ),
            patch(
                "trading.views._execute_portfolio_sells_batch",
                return_value=(sold, [], None),
            ),
            patch(
                "trading.views._execute_portfolio_buys_batch",
                return_value=([], [], Decimal("0.00"), None),
            ),
        ):
            response = self.client.post(
                reverse("trading:execute_all_rebalance"),
                {"portfolio_id": portfolio.id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(executor.sync_calls, 1)

    def test_batch_endpoints_share_the_rebalance_lock(self):
        from django.urls import reverse

        portfolio = Portfolio.objects.create(
            name="Locked Batch Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        for url_name in ("trading:execute_all_signals", "trading:execute_all_sells"):
            lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
            self.assertTrue(lock.acquire())
            try:
                response = self.client.post(
                    reverse(url_name),
                    {"portfolio_id": portfolio.id},
                )
            finally:
                lock.release()
            self.assertEqual(response.status_code, 409, url_name)
            self.assertFalse(response.json()["success"])
            self.assertFalse(Trade.objects.filter(portfolio=portfolio).exists())

    def test_manual_order_endpoint_returns_409_when_lock_is_held(self):
        from django.urls import reverse

        portfolio = Portfolio.objects.create(
            name="Locked Manual Order Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="MSFT",
            name="Microsoft Corp.",
        )
        PriceData.objects.create(
            stock=stock,
            date="2026-11-30",
            open_price=Decimal("400.00"),
            high=Decimal("402.00"),
            low=Decimal("398.00"),
            close=Decimal("400.00"),
            volume=1000,
        )
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            response = self.client.post(
                reverse("trading:execute_trade", args=[portfolio.id]),
                {
                    "ticker": stock.ticker,
                    "trade_type": "BUY",
                    "order_type": "MARKET",
                    "quantity": 1,
                },
            )
        finally:
            lock.release()
        self.assertEqual(
            response.status_code, 409, response.content.decode("utf-8")
        )
        self.assertFalse(response.json()["success"])
        self.assertFalse(Trade.objects.filter(portfolio=portfolio).exists())

    def test_liquidation_endpoint_returns_409_when_lock_is_held(self):
        from django.urls import reverse

        from portfolio.models import Position

        portfolio = Portfolio.objects.create(
            name="Locked Liquidation Portfolio",
            initial_cash=Decimal("0.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corp.",
            latest_close_price=Decimal("100.00"),
        )
        Position.objects.create(
            portfolio=portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            response = self.client.post(
                reverse("trading:liquidate_all_positions", args=[portfolio.id])
            )
        finally:
            lock.release()
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["success"])
        self.assertFalse(Trade.objects.filter(portfolio=portfolio).exists())

    def test_pending_fills_share_the_rebalance_lock(self):
        self.assertEqual(
            pending_order_fill_lock_name(7),
            portfolio_rebalance_lock_name(7),
        )
        portfolio = Portfolio.objects.create(
            name="Shared Fill Lock Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ Trust",
            latest_close_price=Decimal("100.00"),
        )
        Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="PENDING",
            time_in_force="GTC",
        )
        from trading.services.order_router import get_order_router

        router = get_order_router(portfolio)
        lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
        self.assertTrue(lock.acquire())
        try:
            filled = router.evaluate_pending_orders(
                portfolio, ticks={"QQQ": Decimal("99.00")}
            )
        finally:
            lock.release()
        self.assertEqual(filled, [])
        self.assertEqual(
            Trade.objects.filter(portfolio=portfolio, status="PENDING").count(),
            1,
        )

    def test_test_runtime_lock_namespace_is_per_process(self):
        """Parallel guarded runs must not hold each other's fill locks."""
        from unittest.mock import patch

        from trading.services import process_lock

        with patch.object(process_lock.os, "getpid", return_value=11111):
            first = process_lock._lock_path("rebalance:portfolio:1")
        with patch.object(process_lock.os, "getpid", return_value=22222):
            second = process_lock._lock_path("rebalance:portfolio:1")

        self.assertNotEqual(first, second)

    def test_lock_namespace_is_scoped_to_the_database(self):
        from django.db import connection

        original = connection.settings_dict.get("NAME")
        try:
            connection.settings_dict["NAME"] = "database-a"
            first = _lock_path(portfolio_rebalance_lock_name(1))
            connection.settings_dict["NAME"] = "database-b"
            second = _lock_path(portfolio_rebalance_lock_name(1))
        finally:
            connection.settings_dict["NAME"] = original

        self.assertNotEqual(first, second)
        self.assertEqual(
            pending_order_fill_lock_name(1),
            pending_order_fill_lock_name(1),
        )

    def test_lock_is_exclusive_across_real_os_processes(self):
        """The lock must stop the daemon and the web process, not just threads.

        Two handles in one interpreter do not prove cross-process exclusion:
        reproduce it with a child interpreter that really holds the OS lock.
        """
        name = portfolio_rebalance_lock_name("xproc-lock")
        with lock_held_by_another_process(name) as lock_path:
            contender = InterProcessLock(name)
            contender.path = lock_path
            self.assertFalse(contender.acquire())
            self.assertFalse(contender.is_locked)

        # The child's process exit must free the same OS path for the next
        # cycle (this is the path the helper pinned, not a fresh namespace).
        # Windows can lag briefly while the terminated child's handle closes,
        # so poll the same path instead of racing the teardown.
        import time

        after = InterProcessLock(name)
        after.path = lock_path
        deadline = time.monotonic() + 20.0
        try:
            while not after.acquire():
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            self.assertTrue(after.is_locked)
        finally:
            after.release()


class SymbolOrderLockLeakTests(TestCase):
    def test_preflight_probe_failure_releases_the_symbol_lock(self):
        """#279: an exception before the try/finally must not leak the OS lock."""
        from trading.services.order_router import (
            _local,
            _sor_lock_name,
            get_order_router,
        )

        portfolio = Portfolio.objects.create(
            name="Symbol Lock Leak Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="BIL", name="BIL", latest_close_price=Decimal("100.00")
        )
        router = get_order_router(portfolio)
        lock_key = f"sor_lock_{portfolio.id}_{stock.id}_BUY"

        def _probe_raises(self):
            raise RuntimeError("pre-lock position probe failed")

        try:
            with patch.object(Portfolio, "positions", new=property(_probe_raises)):
                with self.assertRaises(RuntimeError):
                    router.route_order(
                        portfolio=portfolio,
                        stock=stock,
                        action="BUY",
                        order_type="MARKET",
                        quantity=1,
                    )

            # A leaked lock would still be cached in this thread (so the same
            # thread silently bypasses it) and the host lock would stay held.
            self.assertNotIn(lock_key, getattr(_local, "held_locks", {}))
            probe_lock = InterProcessLock(_sor_lock_name(lock_key))
            self.assertTrue(probe_lock.acquire())
            probe_lock.release()
        finally:
            held = getattr(_local, "held_locks", None) or {}
            leaked = held.pop(lock_key, None)
            if leaked is not None:
                leaked.release()


class V10HistoryTargetBackfillTests(TestCase):
    def test_missing_target_etf_is_reported_and_fetched(self):
        from trading.models import PriceData

        expected = date(2024, 1, 3)
        bar = (expected, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)
        for ticker in ("QQQ", "QLD", "BIL"):
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            PriceData.objects.create(
                stock=stock,
                date=expected,
                open_price=Decimal("100.00"),
                high=Decimal("101.00"),
                low=Decimal("99.00"),
                close=Decimal("100.00"),
                adjusted_close=Decimal("100.00"),
                volume=1000,
            )

        with patch(
            "trading.services.v10_history.expected_decision_session",
            return_value=expected,
        ):
            self.assertTrue(history_is_stale())
            fetched = []

            def fetcher(ticker, start, end):
                fetched.append(ticker)
                return [bar]

            result = ensure_v10_history(
                min_rows=1,
                end=date(2024, 1, 10),
                fetcher=fetcher,
            )

        self.assertEqual(result["missing"], ["TQQQ"])
        self.assertEqual(fetched, ["TQQQ"])
        self.assertEqual(result["fetched"], {"TQQQ": 1})

    def test_refresh_path_backfills_a_missing_non_qqq_target(self):
        from trading.models import PriceData
        from trading.services import v10_history

        expected = date(2024, 1, 3)
        days = []
        cursor = expected
        while len(days) < 210:
            if cursor.weekday() < 5:
                days.append(cursor)
            cursor -= timedelta(days=1)
        days = sorted(days)

        for ticker in ("QQQ", "QLD", "BIL"):
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            PriceData.objects.bulk_create(
                [
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=Decimal("100.00"),
                        high=Decimal("101.00"),
                        low=Decimal("99.00"),
                        close=Decimal("100.00"),
                        adjusted_close=Decimal("100.00"),
                        volume=1000,
                    )
                    for day in days
                ]
            )

        bars = [
            (day, 100.0, 101.0, 99.0, 100.0, 1000, 100.0) for day in days
        ]
        old_attempt = v10_history._LAST_REFRESH_ATTEMPT
        try:
            v10_history._LAST_REFRESH_ATTEMPT = 0.0
            with patch(
                "trading.services.v10_history.expected_decision_session",
                return_value=expected,
            ):
                result = refresh_v10_history_if_stale(
                    fetcher=lambda ticker, start, end: bars,
                    cooldown_seconds=0,
                )
        finally:
            v10_history._LAST_REFRESH_ATTEMPT = old_attempt

        self.assertTrue(result["attempted"])
        self.assertEqual(result["missing"], ["TQQQ"])
        self.assertTrue(
            PriceData.objects.filter(stock__ticker="TQQQ").exists()
        )


class BrokerSyncCashOnlyTests(TestCase):
    class _AccountInfo:
        def get_all_account_positions(self, **kwargs):
            class R:
                body = {"results": []}
            return R()

        def get_user_account_balance(self, **kwargs):
            class R:
                body = [{
                    "cash": 5000.0,
                    "total": 10000.0,
                    "regt_buying_power": 20000.0,
                    "buying_power": 20000.0,
                }]
            return R()

        def get_account_details(self, **kwargs):
            class R:
                body = {"balance": {"cash": 5000.0, "total": 10000.0}}
            return R()

        def get_user_account_orders_v2(self, **kwargs):
            class R:
                body = {"orders": []}
            return R()

    class _SnapTrade:
        def __init__(self):
            self.account_information = BrokerSyncCashOnlyTests._AccountInfo()

    def test_sync_overwrites_stale_margin_buying_power_with_cash(self):
        portfolio = Portfolio.objects.create(
            name="Stale Margin Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="snap-cash-user",
            snaptrade_account_id="snap-cash-account",
            snaptrade_user_secret="snap-cash-secret",
            broker_buying_power=Decimal("20000.00"),
            is_active=True,
        )
        executor = TradingExecutor.__new__(TradingExecutor)
        executor.snaptrade = self._SnapTrade()

        with patch("trading.services.autotrader.AutoTrader"):
            executor.sync_portfolio_positions(portfolio)

        portfolio.refresh_from_db()
        self.assertEqual(portfolio.current_cash, Decimal("5000.00"))
        self.assertEqual(portfolio.broker_buying_power, Decimal("5000.00"))


class NoInventedExecutionPriceTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="No Quote Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
            target_quantity=2,
        )

    def test_signal_trade_refuses_missing_quote(self):
        from django.urls import reverse

        response = self.client.post(
            reverse("trading:execute_signal_trade", args=[self.signal.id]),
            {"portfolio_id": self.portfolio.id},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("No usable market price", response.json()["error"])
        self.assertFalse(Trade.objects.filter(portfolio=self.portfolio).exists())

    def test_batch_buy_refuses_missing_quote_and_does_not_use_total_equity(self):
        from trading.services.risk_manager import get_risk_manager
        from trading.views import _execute_portfolio_buys_batch

        executed, failed, _total, message = _execute_portfolio_buys_batch(
            self.portfolio,
            user_secret="",
            use_broker=False,
            trading_executor=None,
            risk_mgr=get_risk_manager(),
            sys_settings=SystemSettings.get_settings(),
        )
        self.assertEqual(executed, [])
        self.assertTrue(any("No usable market price" in item["error"] for item in failed), failed)
        self.assertFalse(Trade.objects.filter(portfolio=self.portfolio).exists())

    def test_paper_batch_does_not_convert_total_equity_into_cash(self):
        from datetime import date

        from trading.models import PriceData
        from trading.services.risk_manager import get_risk_manager
        from trading.views import _execute_portfolio_buys_batch

        broke = Portfolio.objects.create(
            name="No Cash But Equity Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        quoted = Stock.objects.create(ticker="QLD", name="ProShares Ultra QQQ")
        PriceData.objects.create(
            stock=quoted,
            date=date.today(),
            open_price=Decimal("80.00"),
            high=Decimal("80.00"),
            low=Decimal("80.00"),
            close=Decimal("80.00"),
            volume=1000,
        )
        TradingSignal.objects.create(
            stock=quoted,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
            target_quantity=10,
        )

        executed, failed, _total, _message = _execute_portfolio_buys_batch(
            broke,
            user_secret="",
            use_broker=False,
            trading_executor=None,
            risk_mgr=get_risk_manager(),
            sys_settings=SystemSettings.get_settings(),
        )

        self.assertEqual(executed, [])
        self.assertTrue(
            any("Insufficient available capital" in item["error"] for item in failed),
            failed,
        )
        self.assertFalse(Trade.objects.filter(portfolio=broke).exists())

    def test_market_cap_is_not_invented(self):
        aapl = Stock.objects.create(ticker="AAPL", name="Apple Inc.")
        self.assertEqual(aapl.formatted_market_cap, "—")
        self.assertEqual(self.stock.formatted_market_cap, "ETF Fund")
        etf = Stock.objects.create(ticker="TQQQ", name="ProShares UltraPro QQQ")
        self.assertEqual(etf.formatted_market_cap, "ETF Fund")
        zero_cap = Stock.objects.create(
            ticker="ZZZZ", name="No Cap Metadata", market_cap=0
        )
        self.assertEqual(zero_cap.formatted_market_cap, "—")

    def test_snaptrade_executor_refuses_a_missing_price(self):
        from trading.services.snaptrade_client import TradingExecutor

        executor = TradingExecutor.__new__(TradingExecutor)
        unquoted = Stock.objects.create(ticker="NOQ", name="No Quote Corp")
        with self.assertRaises(ValueError):
            executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=unquoted,
                action="BUY",
                order_type="MARKET",
                quantity=1,
            )
        self.assertFalse(Trade.objects.filter(portfolio=self.portfolio).exists())

    def test_pending_order_refuses_a_missing_price(self):
        unquoted = Stock.objects.create(ticker="NOQ2", name="No Quote Corp 2")
        with self.assertRaises(ValueError):
            Trade.create_pending_order(
                portfolio=self.portfolio,
                stock=unquoted,
                trade_type="BUY",
                quantity=1,
                order_type="LIMIT",
            )
        self.assertFalse(Trade.objects.filter(portfolio=self.portfolio).exists())

    def test_order_router_refuses_a_missing_price(self):
        from trading.services.order_router import get_order_router
        from trading.services.risk_manager import RiskViolationError

        router = get_order_router(self.portfolio)
        with self.assertRaises(RiskViolationError) as ctx:
            router.route_order(
                portfolio=self.portfolio,
                stock=self.stock,
                action="BUY",
                order_type="MARKET",
                quantity=1,
            )
        self.assertEqual(ctx.exception.risk_code, "NO_MARKET_PRICE")
        self.assertFalse(Trade.objects.filter(portfolio=self.portfolio).exists())


class TestRuntimeIsolationTests(TestCase):
    def test_autotrader_boot_does_not_seed_the_retired_scanner_universe(self):
        source = (
            Path(settings.BASE_DIR)
            / "trading"
            / "management"
            / "commands"
            / "run_autotrader.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("universe_seeder", source)
        self.assertNotIn("ensure_universe_seeded", source)
        # A future boot path must not reintroduce the retired scanner under a
        # different helper name.
        for forbidden in (
            "SP500_UNIVERSE",
            "update_stock_universe",
            "hydrate_missing_price_history",
            "seed_universe",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)
        self.assertFalse(
            (Path(settings.BASE_DIR) / "trading" / "services" / "universe_seeder.py").exists()
        )

    def test_audit_and_state_files_are_not_in_the_production_tree(self):
        self.assertNotEqual(Path(settings.AUDIT_LOG_DIR), Path(settings.BASE_DIR) / "logs")
        self.assertNotEqual(Path(settings.DATA_DIR), Path(settings.BASE_DIR) / "data")
        self.assertNotEqual(
            Path(settings.TRADE_AUDIT_LOG_FILE),
            Path(settings.BASE_DIR) / "logs" / "trade_execution_audit.jsonl",
        )

    def test_both_audit_writers_resolve_inside_the_isolated_runtime(self):
        """Audit paths are captured at import; prove both point at the temp runtime."""
        from trading.services import audit_logger, trade_audit_logger

        audit_file = Path(audit_logger.DEFAULT_AUDIT_FILE).resolve()
        data_file = Path(trade_audit_logger.get_default_audit_log_path()).resolve()
        self.assertTrue(
            str(audit_file).startswith(str(Path(settings.AUDIT_LOG_DIR).resolve()))
        )
        self.assertTrue(
            str(data_file).startswith(str(Path(settings.DATA_DIR).resolve()))
        )
        self.assertNotEqual(audit_file, Path(settings.BASE_DIR) / "logs" / "trade_execution_audit.jsonl")
        self.assertNotEqual(data_file, Path(settings.BASE_DIR) / "data" / "audit_trades.jsonl")

    def test_creating_a_trade_does_not_append_to_the_production_audit_log(self):
        production_log = Path(settings.BASE_DIR) / "logs" / "trade_execution_audit.jsonl"
        production_data_log = Path(settings.BASE_DIR) / "data" / "audit_trades.jsonl"
        before = production_log.stat().st_size if production_log.exists() else 0
        before_data = production_data_log.stat().st_size if production_data_log.exists() else 0
        audit_file = Path(settings.TRADE_AUDIT_LOG_FILE)
        data_file = Path(settings.DATA_DIR) / "audit_trades.jsonl"
        before_audit = audit_file.read_text(encoding="utf-8") if audit_file.exists() else ""

        portfolio = Portfolio.objects.create(
            name="Audit Isolation Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="BIL", name="BIL")
        # Audit writes are deferred with transaction.on_commit while a
        # TestCase wraps the test in an atomic block.  Execute them before the
        # assertions so the isolated writers are proven to receive the events
        # (and the production paths are proven untouched).
        with self.captureOnCommitCallbacks(execute=True):
            created = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type="BUY",
                quantity=1,
                status="FILLED",
                is_settled=True,
            )
            # A filled trade also exercises the second, data/ audit writer.
            filled = Trade.record_filled_trade(
                portfolio=portfolio,
                stock=stock,
                trade_type="BUY",
                quantity=1,
                price=Decimal("91.67"),
            )

        after = production_log.stat().st_size if production_log.exists() else 0
        after_data = production_data_log.stat().st_size if production_data_log.exists() else 0
        self.assertEqual(after, before)
        self.assertEqual(after_data, before_data)

        self.assertTrue(audit_file.exists())
        self.assertTrue(data_file.exists())
        # #315: the deferred on_commit writers must have actually received the
        # events, not merely left the production tree untouched.  Only inspect
        # the bytes appended by this test: earlier tests share the runtime log.
        audit_text = audit_file.read_text(encoding="utf-8")
        new_audit = audit_text[len(before_audit):]
        self.assertIn("ORDER_CREATED", new_audit)
        self.assertIn("BIL", new_audit)
        self.assertIn("BIL", data_file.read_text(encoding="utf-8"))
        # The deferred writer must fire exactly once per created trade: a
        # duplicate ORDER_CREATED record would corrupt the hash-chain ledger.
        self.assertEqual(
            new_audit.count(f'"trade_id": {created.pk},'),
            1,
        )
        # The TradeFill post_save receiver is deferred separately.  It must
        # also fire exactly once after commit: a duplicate FILL_EXECUTED record
        # would double-count the fill in the replay/reconciliation report.
        self.assertEqual(
            new_audit.count(f'"trade_id": {filled.pk},'),
            2,  # ORDER_CREATED + FILL_EXECUTED, exactly once each
        )
        self.assertEqual(
            new_audit.count('"event_type": "FILL_EXECUTED"'),
            1,
        )


class AuditCommitIsolationTests(TransactionTestCase):
    """#315: a real commit writes exactly one lifecycle record.

    ``TestRuntimeIsolationTests`` captures deferred callbacks inside
    ``TestCase``; this companion lets the transaction commit for real so the
    post_save hook runs through its production branch and proves it neither
    suppresses nor duplicates the append.
    """

    reset_sequences = True

    def test_committed_trade_writes_exactly_one_audit_record(self):
        audit_file = Path(settings.TRADE_AUDIT_LOG_FILE)
        before = audit_file.read_text(encoding="utf-8") if audit_file.exists() else ""

        portfolio = Portfolio.objects.create(
            name="Audit Commit Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="BIL", name="BIL")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=1,
            status="FILLED",
            is_settled=True,
        )

        new_audit = audit_file.read_text(encoding="utf-8")[len(before):]
        self.assertEqual(new_audit.count(f'"trade_id": {trade.pk},'), 1)
        self.assertEqual(new_audit.count('"event_type": "ORDER_CREATED"'), 1)
