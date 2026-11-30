from django.test import TestCase, override_settings
from django.core.exceptions import ImproperlyConfigured

from trading.services.snaptrade_client import TradingExecutor


class TradingExecutorConfigTest(TestCase):
    def test_executor_requires_snaptrade_settings(self):
        with override_settings(SNAPTRADE_CLIENT_SECRET="", SNAPTRADE_CLIENT_ID=""):
            with self.assertRaises(ValueError) as raised:
                TradingExecutor()
            self.assertIn("SNAPTRADE_CLIENT_SECRET", str(raised.exception))
            self.assertIn("SNAPTRADE_CLIENT_ID", str(raised.exception))

    def test_executor_requires_at_least_client_secret(self):
        with override_settings(SNAPTRADE_CLIENT_SECRET="", SNAPTRADE_CLIENT_ID="set"):
            with self.assertRaises(ValueError):
                TradingExecutor()

    def test_executor_requires_at_least_client_id(self):
        with override_settings(SNAPTRADE_CLIENT_SECRET="set", SNAPTRADE_CLIENT_ID=""):
            with self.assertRaises(ValueError):
                TradingExecutor()

    def test_executor_check_configured_fails_fast_when_missing(self):
        executor = TradingExecutor.__new__(TradingExecutor)
        with override_settings(SNAPTRADE_CLIENT_SECRET="", SNAPTRADE_CLIENT_ID=""):
            with self.assertRaises(ValueError):
                executor._check_configured()
