"""#153: shared LocMem cache/settings state must not leak between tests."""

from django.core.cache import cache
from django.test import SimpleTestCase

from trading.tests.support import TestCase


class SnapTradeSymbolCacheIsolationTests(TestCase):
    """#248: process-global SnapTrade symbol lookups must reset before each test."""

    def test_pre_setup_clears_process_global_symbol_caches(self):
        from trading.services import snaptrade_client

        snaptrade_client._UNIVERSAL_SYMBOL_CACHE["uuid-key"] = (
            "MSFT",
            "Microsoft Corp",
        )
        snaptrade_client._UNIVERSAL_SYMBOL_BY_TICKER_CACHE["MSFT"] = "uuid-key"

        probe = SimpleTestCase()
        try:
            probe._pre_setup()
        finally:
            probe._post_teardown()

        self.assertEqual({}, snaptrade_client._UNIVERSAL_SYMBOL_CACHE)
        self.assertEqual({}, snaptrade_client._UNIVERSAL_SYMBOL_BY_TICKER_CACHE)

    def test_the_isolation_hook_is_installed_on_every_django_test_base(self):
        from django.test import TransactionTestCase

        self.assertTrue(
            SimpleTestCase.__dict__.get("_cache_isolation_installed")
        )
        self.assertTrue(
            TransactionTestCase.__dict__.get("_cache_isolation_installed")
        )


class CacheIsolationTests(TestCase):
    def test_01_prime_the_shared_cache(self):
        cache.set("leaked_test_key", "stale", 60)
        cache.set("system_settings_singleton", "stale-settings", 60)

        self.assertEqual(cache.get("leaked_test_key"), "stale")

    def test_02_next_test_starts_with_a_clean_cache(self):
        self.assertIsNone(cache.get("leaked_test_key"))
        self.assertIsNone(cache.get("system_settings_singleton"))
