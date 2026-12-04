"""#313: cycle and symbol locks must follow the broker account, not the row.

Two ``Portfolio`` rows can be active for one live broker account (a reconnect
or re-import creates a new row), and direct-Alpaca connectivity is process
wide.  A ``Portfolio.pk`` lock let those aliases submit overlapping legs to the
same broker book.
"""

import os
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.tests.support import lock_held_by_another_process
from trading.services.autotrader import AutoTraderService
from trading.services.process_lock import (
    InterProcessLock,
    broker_account_key,
    pending_order_fill_lock_name,
    portfolio_rebalance_lock_name,
)


class AccountScopedLockTests(TestCase):
    def _portfolio(self, name, account_id=""):
        return Portfolio.objects.create(
            name=name,
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="shared-user" if account_id else "",
            snaptrade_account_id=account_id,
            snaptrade_user_secret="shared-secret" if account_id else "",
            is_active=True,
        )

    def test_snaptrade_aliases_share_one_account_lock(self):
        first = self._portfolio("Alias A", "acct-shared")
        second = self._portfolio("Alias B", "acct-shared")
        other = self._portfolio("Alias C", "acct-other")

        self.assertEqual(broker_account_key(first), "snaptrade:acct-shared")
        self.assertEqual(
            portfolio_rebalance_lock_name(first),
            portfolio_rebalance_lock_name(second),
        )
        self.assertNotEqual(
            portfolio_rebalance_lock_name(first),
            portfolio_rebalance_lock_name(other),
        )
        # A broker-connected row must not fall back to its own pk.
        self.assertNotEqual(
            portfolio_rebalance_lock_name(first),
            f"rebalance:portfolio:{first.pk}",
        )

    def test_paper_portfolios_keep_separate_row_locks(self):
        first = self._portfolio("Paper A")
        second = self._portfolio("Paper B")

        self.assertIsNone(broker_account_key(first))
        self.assertEqual(
            portfolio_rebalance_lock_name(first),
            f"rebalance:portfolio:{first.pk}",
        )
        self.assertNotEqual(
            portfolio_rebalance_lock_name(first),
            portfolio_rebalance_lock_name(second),
        )

    @patch.dict(
        os.environ,
        {
            "ALPACA_DIRECT_EXECUTION": "true",
            "APCA_API_KEY_ID": "test-key",
            "APCA_API_SECRET_KEY": "test-secret",
        },
        clear=False,
    )
    def test_direct_alpaca_aliases_share_the_process_wide_account_lock(self):
        first = self._portfolio("Direct A")
        second = self._portfolio("Direct B")

        self.assertEqual(broker_account_key(first), "alpaca-direct")
        self.assertEqual(
            portfolio_rebalance_lock_name(first),
            portfolio_rebalance_lock_name(second),
        )
        self.assertNotEqual(
            portfolio_rebalance_lock_name(first),
            f"rebalance:portfolio:{first.pk}",
        )

    def test_snaptrade_alias_pending_fill_lock_is_blocked_across_processes(self):
        """#313: fill settlement is serialized on the same account lock.

        ``pending_order_fill_lock_name`` is the other half of the duplicate-order
        race the issue names.  A child process holding alias A's account lock
        must also stop alias B's fill settlement even though the rows differ.
        """
        first = self._portfolio("Fill Cross A", "acct-shared")
        second = self._portfolio("Fill Cross B", "acct-shared")
        # The pinned path below is only legitimate because the fill lock and
        # the rebalance lock resolve the same account-scoped name.
        self.assertEqual(
            pending_order_fill_lock_name(second),
            portfolio_rebalance_lock_name(first),
        )

        with lock_held_by_another_process(
            portfolio_rebalance_lock_name(first)
        ) as lock_path:
            contender = InterProcessLock(
                pending_order_fill_lock_name(second)
            )
            contender.path = lock_path
            self.assertFalse(contender.acquire())
            self.assertFalse(contender.is_locked)

    def test_alias_rebalance_is_blocked_by_the_shared_account_lock(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.save(update_fields=["execution_mode"])
        first = self._portfolio("Locked Alias A", "acct-shared")
        second = self._portfolio("Locked Alias B", "acct-shared")
        service = AutoTraderService(portfolio=second)
        cache.delete(f"autotrader_rebalance_lock_{second.pk}")

        lock = InterProcessLock(portfolio_rebalance_lock_name(first))
        self.assertTrue(lock.acquire())
        try:
            with patch.object(service.order_router, "rebalance") as route:
                result = service.rebalance({})
        finally:
            lock.release()

        route.assert_not_called()
        self.assertEqual(result, {"sells": [], "buys": []})

    @patch.dict(
        os.environ, {"ALPACA_DIRECT_EXECUTION": ""}, clear=False
    )
    def test_snaptrade_aliases_are_mutually_excluded_across_processes(self):
        first = self._portfolio("Cross Process Alias A", "acct-shared")
        second = self._portfolio("Cross Process Alias B", "acct-shared")
        self.assertEqual(
            portfolio_rebalance_lock_name(first),
            portfolio_rebalance_lock_name(second),
        )

        # A child process holding the account lock must block the alias row
        # too.  Before the account-scoped fix the two rows had different lock
        # names, so this contender acquired and the aliases could race.
        with lock_held_by_another_process(
            portfolio_rebalance_lock_name(first)
        ):
            contender = InterProcessLock(
                portfolio_rebalance_lock_name(second)
            )
            self.assertFalse(contender.acquire())
            self.assertFalse(contender.is_locked)

    def test_symbol_order_lock_is_account_scoped(self):
        from trading.services.order_router import _sor_lock_key

        stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust", latest_close_price=Decimal("100.00")
        )
        first = self._portfolio("Symbol Alias A", "acct-shared")
        second = self._portfolio("Symbol Alias B", "acct-shared")
        other = self._portfolio("Symbol Alias C", "acct-other")

        self.assertEqual(
            _sor_lock_key(first, stock, "BUY"),
            _sor_lock_key(second, stock, "BUY"),
        )
        self.assertNotEqual(
            _sor_lock_key(first, stock, "BUY"),
            _sor_lock_key(other, stock, "BUY"),
        )
        self.assertNotEqual(
            _sor_lock_key(first, stock, "BUY"),
            _sor_lock_key(first, stock, "SELL"),
        )

    def test_pending_fill_lock_uses_the_same_account_scope(self):
        first = self._portfolio("Fill Alias A", "acct-shared")
        second = self._portfolio("Fill Alias B", "acct-shared")

        self.assertEqual(
            pending_order_fill_lock_name(first),
            pending_order_fill_lock_name(second),
        )
        self.assertEqual(
            pending_order_fill_lock_name(first),
            portfolio_rebalance_lock_name(first),
        )

    def test_raw_portfolio_id_keeps_the_legacy_lock_name(self):
        self.assertEqual(
            portfolio_rebalance_lock_name(7),
            "rebalance:portfolio:7",
        )
