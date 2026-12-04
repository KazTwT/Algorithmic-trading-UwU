"""Parameterised regression matrix for #313, #314 and #315.

The account-scoped lock fix (#313) has to hold for many portfolio shapes
(paper row, SnapTrade alias, process-wide direct Alpaca).  The V10 history
refresh lock (#314) has to fail closed on contention but still repair stale
data when the lock mechanism itself is unavailable.  The audit writer (#315)
defers through ``transaction.on_commit``.

These are generated from small tables so each combination is its own test
method: a regression names the exact account/refresh scenario instead of
stopping at the first failed loop iteration.  They complement the focused
tests in ``test_account_scoped_lock``, ``test_v10_history_readiness`` and
``test_runtime_guards`` rather than replacing any of them.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
import uuid
from contextlib import ExitStack
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.services import process_lock, v10_history
from trading.services.process_lock import (
    InterProcessLock,
    broker_account_key,
    interprocess_lock,
    pending_order_fill_lock_name,
    portfolio_rebalance_lock_name,
)


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")[:50]


def _attach(cls, prefix, cases, factory):
    """Attach one real test method per table row."""
    for index, case in enumerate(cases, start=1):
        name = f"test_{prefix}_{index:02d}_{_slug(case[0])}"
        setattr(cls, name, factory(*case))


def _portfolio(pk, *, account_id="", broker_name=""):
    return SimpleNamespace(
        pk=pk,
        id=pk,
        snaptrade_account_id=account_id,
        broker_name=broker_name,
    )


# ---------------------------------------------------------------------------
# #313: broker-account identity and lock scope
# ---------------------------------------------------------------------------

ACCOUNT_CASES = [
    # label, direct, account id, expected broker_account_key
    ("direct flag wins", True, "", "alpaca-direct"),
    ("direct ignores snap id", True, "acct-shared", "alpaca-direct"),
    ("direct ignores blank id", True, "   ", "alpaca-direct"),
    ("direct broker name", True, "acct-shared", "alpaca-direct"),
    ("snaptrade plain", False, "acct-shared", "snaptrade:acct-shared"),
    ("snaptrade trims", False, "  acct-shared  ", "snaptrade:acct-shared"),
    ("snaptrade keeps case", False, "Acct-Shared", "snaptrade:Acct-Shared"),
    ("snaptrade colon id", False, "acct:with:colons", "snaptrade:acct:with:colons"),
    ("snaptrade zero id", False, "0", "snaptrade:0"),
    ("snaptrade numeric id", False, "12345", "snaptrade:12345"),
    ("paper empty id", False, "", None),
    ("paper whitespace id", False, "   ", None),
]


def _account_case(label, direct, account_id, expected_key):
    def test(self):
        portfolio = _portfolio(11, account_id=account_id)
        with patch.object(
            process_lock, "_uses_direct_alpaca", return_value=direct
        ):
            self.assertEqual(broker_account_key(portfolio), expected_key)
            expected_scope = (
                f"account:{expected_key}"
                if expected_key
                else "portfolio:11"
            )
            self.assertEqual(
                portfolio_rebalance_lock_name(portfolio),
                f"rebalance:{expected_scope}",
            )

    return test


class BrokerAccountIdentityTests(SimpleTestCase):
    def test_object_without_pk_has_no_account_key(self):
        self.assertIsNone(broker_account_key(SimpleNamespace()))

    def test_direct_broker_name_short_circuits_without_settings(self):
        portfolio = _portfolio(7, broker_name="alpaca_direct")
        self.assertEqual(broker_account_key(portfolio), "alpaca-direct")


_attach(BrokerAccountIdentityTests, "account", ACCOUNT_CASES, _account_case)


LOCK_CASES = [
    # label, left, right, expect_equal, direct
    ("snaptrade aliases equal", _portfolio(1, account_id="acct"), _portfolio(2, account_id="acct"), True, False),
    ("snaptrade accounts differ", _portfolio(1, account_id="a"), _portfolio(2, account_id="b"), False, False),
    ("paper rows differ", _portfolio(1), _portfolio(2), False, False),
    ("paper same pk", _portfolio(3), _portfolio(3), True, False),
    ("direct aliases equal", _portfolio(1), _portfolio(2), True, True),
    ("direct ignores row identity", _portfolio(1, account_id="acct"), _portfolio(2), True, True),
    ("raw ids equal", 5, 5, True, False),
    ("raw ids differ", 5, 6, False, False),
    ("zero pk", 0, 0, True, False),
    ("negative pk", -1, -1, True, False),
    ("account not equal to raw pk", _portfolio(4, account_id="4"), 4, False, False),
    ("paper matches raw pk", _portfolio(8), 8, True, False),
]


def _lock_case(label, left, right, expect_equal, direct):
    def test(self):
        with patch.object(
            process_lock, "_uses_direct_alpaca", return_value=direct
        ):
            left_name = portfolio_rebalance_lock_name(left)
            right_name = portfolio_rebalance_lock_name(right)
            self.assertEqual(left_name == right_name, expect_equal)
            self.assertTrue(left_name.startswith("rebalance:"))
            self.assertEqual(
                pending_order_fill_lock_name(left),
                portfolio_rebalance_lock_name(left),
            )
            self.assertEqual(
                pending_order_fill_lock_name(right),
                portfolio_rebalance_lock_name(right),
            )

    return test


class LockNameMatrixTests(SimpleTestCase):
    def test_pending_fill_lock_accepts_a_raw_id(self):
        self.assertEqual(
            pending_order_fill_lock_name(7), "rebalance:portfolio:7"
        )

    def test_snaptrade_name_uses_account_prefix(self):
        with patch.object(process_lock, "_uses_direct_alpaca", return_value=False):
            name = portfolio_rebalance_lock_name(
                _portfolio(1, account_id="acct")
            )
        self.assertEqual(name, "rebalance:account:snaptrade:acct")

    def test_direct_name_uses_process_wide_prefix(self):
        with patch.object(process_lock, "_uses_direct_alpaca", return_value=True):
            name = portfolio_rebalance_lock_name(_portfolio(1))
        self.assertEqual(name, "rebalance:account:alpaca-direct")

    def test_paper_name_uses_portfolio_prefix(self):
        with patch.object(process_lock, "_uses_direct_alpaca", return_value=False):
            name = portfolio_rebalance_lock_name(_portfolio(42))
        self.assertEqual(name, "rebalance:portfolio:42")


_attach(LockNameMatrixTests, "lock", LOCK_CASES, _lock_case)


SOR_CASES = [
    # label, left, right, left stock, right stock, left action, right action, equal, direct
    ("alias same symbol equal", _portfolio(1, account_id="acct"), _portfolio(2, account_id="acct"), 5, 5, "BUY", "BUY", True, False),
    ("alias different symbol", _portfolio(1, account_id="acct"), _portfolio(2, account_id="acct"), 5, 6, "BUY", "BUY", False, False),
    ("alias different action", _portfolio(1, account_id="acct"), _portfolio(2, account_id="acct"), 5, 5, "BUY", "SELL", False, False),
    ("different account", _portfolio(1, account_id="a"), _portfolio(2, account_id="b"), 5, 5, "BUY", "BUY", False, False),
    ("paper rows differ", _portfolio(1), _portfolio(2), 5, 5, "BUY", "BUY", False, False),
    ("paper same row", _portfolio(3), _portfolio(3), 5, 5, "BUY", "BUY", True, False),
    ("direct aliases equal", _portfolio(1), _portfolio(2), 5, 5, "BUY", "BUY", True, True),
    ("direct ignores row identity", _portfolio(1, account_id="acct"), _portfolio(2), 5, 5, "BUY", "BUY", True, True),
    ("paper and snap differ", _portfolio(1), _portfolio(2, account_id="acct"), 5, 5, "BUY", "BUY", False, False),
    ("trimmed account equal", _portfolio(1, account_id=" acct "), _portfolio(2, account_id="acct"), 5, 5, "BUY", "BUY", True, False),
    ("case sensitive account", _portfolio(1, account_id="Acct"), _portfolio(2, account_id="acct"), 5, 5, "BUY", "BUY", False, False),
    ("same account different stock", _portfolio(1, account_id="acct"), _portfolio(1, account_id="acct"), 5, 7, "BUY", "BUY", False, False),
]


def _sor_case(label, left, right, left_stock, right_stock, left_action, right_action, equal, direct):
    def test(self):
        from trading.services.order_router import _sor_lock_key

        with patch.object(
            process_lock, "_uses_direct_alpaca", return_value=direct
        ):
            left_key = _sor_lock_key(
                left, SimpleNamespace(id=left_stock), left_action
            )
            right_key = _sor_lock_key(
                right, SimpleNamespace(id=right_stock), right_action
            )
        self.assertEqual(left_key == right_key, equal)
        self.assertTrue(left_key.startswith("sor_lock_"))

    return test


class SymbolOrderLockMatrixTests(SimpleTestCase):
    def test_symbol_lock_uses_account_scope_not_pk(self):
        from trading.services.order_router import _sor_lock_key

        with patch.object(process_lock, "_uses_direct_alpaca", return_value=False):
            first = _sor_lock_key(
                _portfolio(1, account_id="acct"), SimpleNamespace(id=5), "BUY"
            )
            second = _sor_lock_key(
                _portfolio(2, account_id="acct"), SimpleNamespace(id=5), "BUY"
            )
        self.assertEqual(first, second)
        self.assertIn("snaptrade:acct", first)


_attach(SymbolOrderLockMatrixTests, "sor", SOR_CASES, _sor_case)


# ---------------------------------------------------------------------------
# #314: InterProcessLock semantics used by the history refresh lock
# ---------------------------------------------------------------------------


class InterProcessLockSemanticsTests(SimpleTestCase):
    def _name(self):
        return f"matrix-{uuid.uuid4().hex}"

    def test_same_name_resolves_same_path(self):
        name = self._name()
        self.assertEqual(
            InterProcessLock(name).path, InterProcessLock(name).path
        )

    def test_different_names_resolve_different_paths(self):
        self.assertNotEqual(
            InterProcessLock(self._name()).path,
            InterProcessLock(self._name()).path,
        )

    def test_lock_path_has_lock_suffix(self):
        self.assertTrue(str(InterProcessLock(self._name()).path).endswith(".lock"))

    def test_lock_path_lives_in_shared_lock_directory(self):
        self.assertEqual(
            InterProcessLock(self._name()).path.parent.name,
            process_lock._LOCK_SUBDIR,
        )

    def test_acquire_returns_true(self):
        lock = InterProcessLock(self._name())
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_acquire_sets_locked_flag(self):
        lock = InterProcessLock(self._name())
        try:
            lock.acquire()
            self.assertTrue(lock.is_locked)
        finally:
            lock.release()

    def test_double_acquire_is_idempotent(self):
        lock = InterProcessLock(self._name())
        try:
            self.assertTrue(lock.acquire())
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_release_clears_locked_flag(self):
        lock = InterProcessLock(self._name())
        lock.acquire()
        lock.release()
        self.assertFalse(lock.is_locked)

    def test_reacquire_after_release(self):
        name = self._name()
        lock = InterProcessLock(name)
        lock.acquire()
        lock.release()
        again = InterProcessLock(name)
        try:
            self.assertTrue(again.acquire())
        finally:
            again.release()

    def test_release_without_acquire_is_safe(self):
        lock = InterProcessLock(self._name())
        lock.release()
        self.assertFalse(lock.is_locked)

    def test_double_release_is_safe(self):
        lock = InterProcessLock(self._name())
        lock.acquire()
        lock.release()
        lock.release()
        self.assertFalse(lock.is_locked)

    def test_acquire_creates_the_lock_file(self):
        lock = InterProcessLock(self._name())
        try:
            lock.acquire()
            self.assertTrue(lock.path.exists())
        finally:
            lock.release()

    def test_unavailable_path_returns_false(self):
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            lock = InterProcessLock(self._name())
            lock.path = blocker / "lock"
            self.assertFalse(lock.acquire())

    def test_unavailable_path_sets_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            lock = InterProcessLock(self._name())
            lock.path = blocker / "lock"
            lock.acquire()
            self.assertTrue(lock.unavailable)

    def test_unavailable_path_records_error(self):
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            lock = InterProcessLock(self._name())
            lock.path = blocker / "lock"
            lock.acquire()
            self.assertIsInstance(lock.last_error, OSError)

    def test_unavailable_path_stays_unlocked(self):
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            lock = InterProcessLock(self._name())
            lock.path = blocker / "lock"
            lock.acquire()
            self.assertFalse(lock.is_locked)

    def test_context_manager_yields_true(self):
        with interprocess_lock(self._name()) as acquired:
            self.assertTrue(acquired)

    def test_context_manager_releases_after_body(self):
        name = self._name()
        with interprocess_lock(name):
            pass
        lock = InterProcessLock(name)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_context_manager_releases_on_exception(self):
        name = self._name()
        with self.assertRaises(RuntimeError):
            with interprocess_lock(name):
                raise RuntimeError("boom")
        lock = InterProcessLock(name)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_namespace_override_changes_path(self):
        name = self._name()
        base = InterProcessLock(name).path
        with patch.object(process_lock, "config", return_value="namespace-a"):
            first = InterProcessLock(name).path
        with patch.object(process_lock, "config", return_value="namespace-b"):
            second = InterProcessLock(name).path
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, base)

    def test_cleanup_removes_a_stale_unlocked_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / process_lock._LOCK_SUBDIR
            root.mkdir(parents=True)
            stale = root / "stale.lock"
            stale.write_text("", encoding="utf-8")
            old = time.time() - 30 * 86400
            os.utime(stale, (old, old))
            with patch.object(
                process_lock.tempfile, "gettempdir", return_value=directory
            ):
                removed = process_lock.cleanup_stale_lock_files()
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())

    def test_cleanup_keeps_a_fresh_lock_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / process_lock._LOCK_SUBDIR
            root.mkdir(parents=True)
            fresh = root / "fresh.lock"
            fresh.write_text("", encoding="utf-8")
            with patch.object(
                process_lock.tempfile, "gettempdir", return_value=directory
            ):
                removed = process_lock.cleanup_stale_lock_files()
            self.assertEqual(removed, 0)
            self.assertTrue(fresh.exists())

    def test_cleanup_with_no_directory_is_a_noop(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                process_lock.tempfile, "gettempdir", return_value=directory
            ):
                self.assertEqual(process_lock.cleanup_stale_lock_files(), 0)


# ---------------------------------------------------------------------------
# #314: refresh decisions under contention and lock failure
# ---------------------------------------------------------------------------

REFRESH_CASES = [
    # label, stale, lock held, unavailable, last attempt age, error
    ("fresh never fetches", False, False, False, None, None),
    ("stale fetches", True, False, False, None, None),
    ("held lock skips", True, True, False, None, None),
    ("unavailable lock still fetches", True, False, True, None, None),
    ("recent cooldown skips", True, False, False, 0, None),
    ("expired cooldown fetches", True, False, False, 1000, None),
    ("provider failure is reported", True, False, False, None, "provider down"),
]


def _refresh_case(label, stale, lock_held, unavailable, age, error):
    def test(self):
        fake = MagicMock(return_value={"attempted": True, "missing": ["QQQ"]})
        if error:
            fake.side_effect = RuntimeError(error)
        last_attempt = None if age is None else time.monotonic() - age
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            held = None
            if lock_held:
                held = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
                self.assertTrue(held.acquire())
            try:
                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(
                            v10_history, "history_is_stale", return_value=stale
                        )
                    )
                    stack.enter_context(
                        patch.object(
                            v10_history, "_LAST_REFRESH_ATTEMPT", last_attempt
                        )
                    )
                    stack.enter_context(
                        patch.object(v10_history, "ensure_v10_history", fake)
                    )
                    if unavailable:
                        stack.enter_context(
                            patch.object(
                                process_lock,
                                "_lock_path",
                                return_value=blocker / "history.lock",
                            )
                        )
                    result = v10_history.refresh_v10_history_if_stale()
            finally:
                if held is not None:
                    held.release()

        if not stale:
            self.assertFalse(result["attempted"])
            self.assertEqual(result["reason"], "up_to_date")
            fake.assert_not_called()
        elif lock_held:
            self.assertFalse(result["attempted"])
            self.assertEqual(result["reason"], "lock_held")
            fake.assert_not_called()
        elif age == 0:
            self.assertFalse(result["attempted"])
            self.assertEqual(result["reason"], "cooldown")
            fake.assert_not_called()
        elif error:
            self.assertTrue(result["attempted"])
            self.assertIn(error, result["error"])
            self.assertTrue(fake.called)
        else:
            self.assertTrue(result["attempted"])
            self.assertTrue(fake.called)
            self.assertEqual(result["missing"], ["QQQ"])

    return test


class RefreshLockMatrixTests(TestCase):
    def test_peer_finishing_under_the_lock_never_refetches(self):
        fake = MagicMock(return_value={})
        with (
            patch.object(
                v10_history, "history_is_stale", side_effect=[True, False]
            ),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            result = v10_history.refresh_v10_history_if_stale()
        fake.assert_not_called()
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "up_to_date")

    def test_success_releases_the_host_lock(self):
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history,
                "ensure_v10_history",
                MagicMock(return_value={"attempted": True, "missing": []}),
            ),
        ):
            v10_history.refresh_v10_history_if_stale()
        lock = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_failure_releases_the_host_lock(self):
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history,
                "ensure_v10_history",
                MagicMock(side_effect=RuntimeError("provider down")),
            ),
        ):
            v10_history.refresh_v10_history_if_stale()
        lock = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_result_is_cached_for_the_next_cycle(self):
        result = {"attempted": True, "missing": []}
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history,
                "ensure_v10_history",
                MagicMock(return_value=result),
            ),
            patch.object(v10_history, "_LAST_REFRESH_RESULT", None),
        ):
            returned = v10_history.refresh_v10_history_if_stale()
        self.assertEqual(returned, result)

    def test_diagnostics_are_used_for_the_staleness_check(self):
        diagnostics = {"QQQ": {"last": "2026-11-27"}}
        diag = MagicMock(return_value=diagnostics)
        with (
            patch.object(v10_history, "history_diagnostics", diag),
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history,
                "ensure_v10_history",
                MagicMock(return_value={"attempted": True, "missing": []}),
            ),
        ):
            result = v10_history.refresh_v10_history_if_stale()
        self.assertGreaterEqual(diag.call_count, 1)
        self.assertTrue(result["attempted"])

    def test_fetcher_is_forwarded(self):
        fetcher = object()
        fake = MagicMock(return_value={"attempted": True, "missing": []})
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            v10_history.refresh_v10_history_if_stale(fetcher=fetcher)
        self.assertIs(fake.call_args.kwargs["fetcher"], fetcher)

    def test_initial_fetch_after_boot_is_not_cooldown_suppressed(self):
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history,
                "ensure_v10_history",
                MagicMock(return_value={"attempted": True, "missing": []}),
            ),
        ):
            result = v10_history.refresh_v10_history_if_stale()
        self.assertTrue(result["attempted"])

    def test_fetch_window_is_bounded_to_the_indicator_lookback(self):
        expected = date(2026, 11, 27)
        fake = MagicMock(return_value={"attempted": True, "missing": []})
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(
                v10_history, "expected_decision_session", return_value=expected
            ),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            v10_history.refresh_v10_history_if_stale()
        self.assertEqual(
            fake.call_args.kwargs["start"],
            expected - timedelta(days=v10_history.REFRESH_LOOKBACK_DAYS),
        )

    def test_contention_does_not_advance_the_cooldown(self):
        held = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        self.assertTrue(held.acquire())
        try:
            with (
                patch.object(
                    v10_history, "history_is_stale", return_value=True
                ),
                patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
                patch.object(v10_history, "ensure_v10_history", MagicMock()),
            ):
                result = v10_history.refresh_v10_history_if_stale()
                self.assertEqual(result["reason"], "lock_held")
                self.assertIsNone(v10_history._LAST_REFRESH_ATTEMPT)
        finally:
            held.release()

    def test_unavailable_lock_does_not_mark_the_lock_held(self):
        with tempfile.TemporaryDirectory() as directory:
            blocker = Path(directory) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            fake = MagicMock(return_value={"attempted": True, "missing": []})
            with (
                patch.object(
                    v10_history, "history_is_stale", return_value=True
                ),
                patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
                patch.object(v10_history, "ensure_v10_history", fake),
                patch.object(
                    process_lock,
                    "_lock_path",
                    return_value=blocker / "history.lock",
                ),
            ):
                result = v10_history.refresh_v10_history_if_stale()
        self.assertTrue(result["attempted"])
        self.assertTrue(fake.called)


_attach(RefreshLockMatrixTests, "refresh", REFRESH_CASES, _refresh_case)


# ---------------------------------------------------------------------------
# #315: the audit hook must fire on commit, exactly once per lifecycle event
# ---------------------------------------------------------------------------


class AuditDeferredWriteMatrixTests(TestCase):
    def _new_trade(self, *, status="PENDING", **kwargs):
        portfolio = Portfolio.objects.create(
            name=f"Matrix Audit {uuid.uuid4().hex[:8]}",
            initial_cash=10000,
            current_cash=10000,
            total_value=10000,
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker=f"M{uuid.uuid4().hex[:6].upper()}", name="Matrix Audit"
        )
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            quantity=1,
            status=status,
            **kwargs,
        )
        return trade

    def _audit_text(self):
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_created_trade_writes_exactly_one_order_created(self):
        before = self._audit_text()
        with self.captureOnCommitCallbacks(execute=True):
            trade = self._new_trade(status="FILLED", is_settled=True)
        appended = self._audit_text()[len(before):]
        self.assertEqual(
            appended.count(f'"trade_id": {trade.pk},'), 1
        )
        self.assertEqual(appended.count('"event_type": "ORDER_CREATED"'), 1)

    def test_lifecycle_update_writes_the_new_status_once(self):
        trade = self._new_trade()
        before = self._audit_text()
        trade.status = "FILLED"
        trade.filled_quantity = 1
        trade.filled_price = Decimal("91.67")
        with self.captureOnCommitCallbacks(execute=True):
            trade.save(
                update_fields=["status", "filled_quantity", "filled_price"]
            )
        appended = self._audit_text()[len(before):]
        self.assertEqual(appended.count('"event_type": "ORDER_FILLED"'), 1)
        self.assertEqual(appended.count(f'"trade_id": {trade.pk},'), 1)
        self.assertNotIn('"event_type": "ORDER_CREATED"', appended)

    def test_non_lifecycle_update_writes_nothing(self):
        trade = self._new_trade()
        before = self._audit_text()
        trade.external_order_id = "EXT-MATRIX"
        with self.captureOnCommitCallbacks(execute=True):
            trade.save(update_fields=["external_order_id"])
        self.assertEqual(self._audit_text(), before)

    def test_audit_write_waits_for_commit(self):
        before = self._audit_text()
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            trade = self._new_trade()
        self.assertEqual(self._audit_text(), before)
        self.assertTrue(callbacks)
        for callback in callbacks:
            callback()
        appended = self._audit_text()[len(before):]
        self.assertEqual(
            appended.count(f'"trade_id": {trade.pk},'), 1
        )

    def test_no_duplicate_when_the_status_is_saved_twice(self):
        trade = self._new_trade()
        before = self._audit_text()
        with self.captureOnCommitCallbacks(execute=True):
            trade.status = "FILLED"
            trade.save(update_fields=["status"])
            trade.error_message = "late note"
            trade.save(update_fields=["error_message"])
        appended = self._audit_text()[len(before):]
        self.assertEqual(appended.count('"event_type": "ORDER_FILLED"'), 1)


# ---------------------------------------------------------------------------
# #313 with real rows: aliases share, paper rows stay isolated
# ---------------------------------------------------------------------------


class PortfolioRowFixtureTests(TestCase):
    def test_real_portfolio_rows_keep_separate_paper_locks(self):
        first = Portfolio.objects.create(
            name="Matrix Paper A",
            initial_cash=1000,
            current_cash=1000,
            total_value=1000,
            is_active=True,
        )
        second = Portfolio.objects.create(
            name="Matrix Paper B",
            initial_cash=1000,
            current_cash=1000,
            total_value=1000,
            is_active=True,
        )
        with patch.object(process_lock, "_uses_direct_alpaca", return_value=False):
            self.assertNotEqual(
                portfolio_rebalance_lock_name(first),
                portfolio_rebalance_lock_name(second),
            )

    def test_real_portfolio_aliases_share_the_snap_account_lock(self):
        first = Portfolio.objects.create(
            name="Matrix Snap A",
            initial_cash=1000,
            current_cash=1000,
            total_value=1000,
            snaptrade_user_id="u",
            snaptrade_account_id="acct-matrix",
            snaptrade_user_secret="s",
            is_active=True,
        )
        second = Portfolio.objects.create(
            name="Matrix Snap B",
            initial_cash=1000,
            current_cash=1000,
            total_value=1000,
            snaptrade_user_id="u",
            snaptrade_account_id="acct-matrix",
            snaptrade_user_secret="s",
            is_active=True,
        )
        with patch.object(process_lock, "_uses_direct_alpaca", return_value=False):
            self.assertEqual(
                portfolio_rebalance_lock_name(first),
                portfolio_rebalance_lock_name(second),
            )
            self.assertEqual(
                pending_order_fill_lock_name(first),
                portfolio_rebalance_lock_name(second),
            )
