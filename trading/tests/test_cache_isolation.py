"""#153: shared LocMem cache/settings state must not leak between tests."""

from django.core.cache import cache

from trading.tests.support import TestCase


class CacheIsolationTests(TestCase):
    def test_01_prime_the_shared_cache(self):
        cache.set("leaked_test_key", "stale", 60)
        cache.set("system_settings_singleton", "stale-settings", 60)

        self.assertEqual(cache.get("leaked_test_key"), "stale")

    def test_02_next_test_starts_with_a_clean_cache(self):
        self.assertIsNone(cache.get("leaked_test_key"))
        self.assertIsNone(cache.get("system_settings_singleton"))
