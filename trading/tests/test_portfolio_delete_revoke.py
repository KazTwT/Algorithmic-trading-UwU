"""#154: a failed brokerage revoke must abort portfolio deletion."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase as TestCase


class PortfolioDeleteRevokeTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Broker Delete Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            snaptrade_user_id="snap-user",
            snaptrade_account_id="snap-account",
            snaptrade_user_secret="snap-secret",
            is_active=True,
        )

    def _post_delete(self, executor):
        with patch(
            "trading.services.snaptrade_client.get_trading_executor",
            return_value=executor,
        ):
            return self.client.post(
                reverse("trading:delete_portfolio", args=[self.portfolio.id]),
                {"confirm_delete": "yes"},
                follow=True,
            )

    def test_failed_revoke_keeps_the_portfolio_and_credentials(self):
        class _Connections:
            def list_brokerage_authorizations(self, **kwargs):
                raise RuntimeError("SnapTrade 503")

            def disable_brokerage_authorization(self, **kwargs):
                raise AssertionError("must not be reached")

        executor = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_Connections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )

        response = self._post_delete(executor)

        self.assertEqual(response.status_code, 200)
        self.portfolio.refresh_from_db()
        self.assertTrue(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "snap-user")
        self.assertEqual(self.portfolio.snaptrade_user_secret, "snap-secret")
        self.assertIn("NOT deleted", response.content.decode("utf-8"))
        self.assertNotIn("deleted successfully", response.content.decode("utf-8"))

    def test_failed_authorization_disable_keeps_the_portfolio(self):
        class _Connections:
            def list_brokerage_authorizations(self, **kwargs):
                return SimpleNamespace(body=[SimpleNamespace(id="auth-1")])

            def disable_brokerage_authorization(self, **kwargs):
                raise RuntimeError("SnapTrade disable 503")

        executor = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_Connections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )

        response = self._post_delete(executor)

        self.assertEqual(response.status_code, 200)
        self.portfolio.refresh_from_db()
        self.assertTrue(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "snap-user")
        self.assertIn("NOT deleted", response.content.decode("utf-8"))

    def test_failed_user_delete_keeps_the_portfolio(self):
        class _Connections:
            def list_brokerage_authorizations(self, **kwargs):
                return SimpleNamespace(body=[])

            def disable_brokerage_authorization(self, **kwargs):
                raise AssertionError("must not be called")

        def _failing_delete(**kwargs):
            raise RuntimeError("SnapTrade delete user 503")

        executor = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_Connections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=_failing_delete
                ),
            )
        )

        response = self._post_delete(executor)

        self.assertEqual(response.status_code, 200)
        self.portfolio.refresh_from_db()
        self.assertTrue(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "snap-user")
        self.assertIn("NOT deleted", response.content.decode("utf-8"))

    def test_partial_authorization_disable_failure_keeps_the_portfolio(self):
        disabled = []

        class _Connections:
            def list_brokerage_authorizations(self, **kwargs):
                return SimpleNamespace(
                    body=[
                        SimpleNamespace(id="auth-ok"),
                        SimpleNamespace(id="auth-fail"),
                    ]
                )

            def disable_brokerage_authorization(self, **kwargs):
                auth_id = kwargs.get("authorization_id")
                if auth_id == "auth-fail":
                    raise RuntimeError("SnapTrade disable 503")
                disabled.append(auth_id)
                return None

        executor = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_Connections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )

        response = self._post_delete(executor)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(disabled, ["auth-ok"])
        self.portfolio.refresh_from_db()
        self.assertTrue(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "snap-user")
        self.assertIn("NOT deleted", response.content.decode("utf-8"))

    def test_retry_after_a_failed_revoke_deletes(self):
        class _BrokenConnections:
            def list_brokerage_authorizations(self, **kwargs):
                raise RuntimeError("SnapTrade 503")

            def disable_brokerage_authorization(self, **kwargs):
                raise AssertionError("must not be reached")

        broken = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_BrokenConnections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )
        first = self._post_delete(broken)
        self.assertIn("NOT deleted", first.content.decode("utf-8"))

        class _HealthyConnections:
            def list_brokerage_authorizations(self, **kwargs):
                return SimpleNamespace(body=[])

            def disable_brokerage_authorization(self, **kwargs):
                return None

        healthy = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_HealthyConnections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )
        second = self._post_delete(healthy)

        self.assertIn("deleted successfully", second.content.decode("utf-8"))
        self.portfolio.refresh_from_db()
        self.assertFalse(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "")

    def test_successful_revoke_still_deletes(self):
        class _Connections:
            def list_brokerage_authorizations(self, **kwargs):
                return SimpleNamespace(body=[])

            def disable_brokerage_authorization(self, **kwargs):
                return None

        executor = SimpleNamespace(
            snaptrade=SimpleNamespace(
                connections=_Connections(),
                authentication=SimpleNamespace(
                    delete_snap_trade_user=lambda **kwargs: None
                ),
            )
        )

        response = self._post_delete(executor)

        self.assertEqual(response.status_code, 200)
        self.portfolio.refresh_from_db()
        self.assertFalse(self.portfolio.is_active)
        self.assertEqual(self.portfolio.snaptrade_user_id, "")
        self.assertIn("deleted successfully", response.content.decode("utf-8"))
