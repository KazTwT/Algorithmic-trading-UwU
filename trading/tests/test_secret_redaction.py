"""#245: broker/driver secrets never reach persisted or displayed error text."""

import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio, Trade
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.audit_logger import TradeAuditLogger
from trading.services.notification_service import get_notification_publisher
from trading.services.order_router import get_order_router
from trading.services.redaction import (
    REDACTED,
    redact_secrets,
    redact_secrets_in_obj,
)
from trading.services.trade_audit_logger import (
    append_trade_audit_log,
    read_trade_audit_logs,
)
from trading.tests.support import AuthenticatedTestCase


class RedactSecretsHelperTests(SimpleTestCase):
    def test_redacts_assignments_bearer_tokens_and_url_credentials(self):
        raw = (
            "broker error password=hunter2 user=admin "
            "Authorization: Bearer abcd1234efgh5678 "
            "psycopg2: password authentication failed for user prod_admin "
            "postgres://trader:dbpass@db-host:5432/quant"
        )
        clean = redact_secrets(raw)

        for secret in (
            "hunter2",
            "admin",
            "abcd1234efgh5678",
            "prod_admin",
            "dbpass",
        ):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, clean)
        self.assertIn(REDACTED, clean)
        # Benign text still passes through.
        self.assertEqual(
            redact_secrets("market closed: no session"),
            "market closed: no session",
        )

    def test_redacts_broker_account_identifiers(self):
        raw = (
            "broker 503 account_id=ACC-9f3a account=brokerage-42 "
            "snaptrade_account_id=SNAP-77 user_id=operator-1 "
            "account 0f3c8a12-1234-5678-9abc-1234567890ab"
        )
        clean = redact_secrets(raw)

        for identifier in (
            "ACC-9f3a",
            "brokerage-42",
            "SNAP-77",
            "operator-1",
            "0f3c8a12-1234-5678-9abc-1234567890ab",
        ):
            with self.subTest(identifier=identifier):
                self.assertNotIn(identifier, clean)
        self.assertIn(REDACTED, clean)

    def test_recursively_redacts_secret_keys_and_nested_strings(self):
        payload = {
            "headers": {"Authorization": "Bearer super-secret-token"},
            "api_key": "sk-live-123456",
            "note": "login failed password=hunter2",
            "orders": [{"token": "tok_abcdef"}],
        }
        clean = redact_secrets_in_obj(payload)
        dumped = json.dumps(clean)

        for secret in (
            "super-secret-token",
            "sk-live-123456",
            "hunter2",
            "tok_abcdef",
        ):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, dumped)


class TradeErrorPersistenceTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Redaction Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")

    def _trade(self, error_message=""):
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            price=Decimal("100.00"),
            status="FILLED",
            error_message=error_message,
        )

    def test_trade_save_redacts_persisted_and_in_memory_error(self):
        trade = self._trade("rejected: password=hunter2 token=abc123")

        self.assertNotIn("hunter2", trade.error_message)
        self.assertNotIn("abc123", trade.error_message)
        trade.refresh_from_db()
        self.assertNotIn("hunter2", trade.error_message)
        self.assertNotIn("abc123", trade.error_message)

    def test_record_filled_trade_path_redacts_persisted_error(self):
        trade = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=1,
            price=Decimal("100.00"),
            error_message="broker rejected password=hunter2",
        )

        self.assertNotIn("hunter2", trade.error_message)
        trade.refresh_from_db()
        self.assertNotIn("hunter2", trade.error_message)

    def test_trade_save_redacts_even_when_update_fields_omits_error(self):
        trade = self._trade("backoff: api_key=sk-live-secret")

        trade.error_message = "retry failed password=hunter2"
        trade.status = "FAILED"
        trade.save(update_fields=["status"])

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FAILED")
        self.assertNotIn("hunter2", trade.error_message)

    def test_activity_notifications_redact_legacy_raw_rows(self):
        trade = self._trade("initial")
        Trade.objects.filter(pk=trade.pk).update(
            error_message="broker rejected password=hunter2"
        )
        trade.refresh_from_db()

        publisher = get_notification_publisher()
        publisher.reset()
        payload = publisher.publish_trade(trade)
        self.assertNotIn("hunter2", payload["error_message"])

        recent = publisher.get_recent_trades(limit=5)
        matching = [item for item in recent["trades"] if item["id"] == trade.pk]
        self.assertEqual(len(matching), 1)
        self.assertNotIn("hunter2", matching[0]["error_message"])

    def test_activity_alert_details_are_redacted(self):
        publisher = get_notification_publisher()
        publisher.reset()

        payload = publisher.publish_alert(
            "Broker error",
            "order rejected",
            details={"Authorization": "Bearer super-secret-token"},
        )

        self.assertNotIn("super-secret-token", json.dumps(payload))


class AuditLogRedactionTests(SimpleTestCase):
    def test_hash_chained_audit_redacts_error_and_metadata(self):
        with tempfile.TemporaryDirectory(prefix="audit-redact-") as tmp:
            logger = TradeAuditLogger(log_file=Path(tmp) / "audit.jsonl")
            record = logger.log_event(
                "ORDER_REJECTED",
                trade=None,
                data={
                    "trade_id": 1,
                    "error_message": "broker error password=hunter2",
                    "metadata": {"Authorization": "Bearer super-secret-token"},
                },
            )
            self.assertTrue(logger.verify_audit_trail()["valid"])

        dumped = json.dumps(record)
        self.assertNotIn("hunter2", dumped)
        self.assertNotIn("super-secret-token", dumped)

    def test_legacy_trade_audit_redacts_raw_payload(self):
        with tempfile.TemporaryDirectory(prefix="trade-audit-redact-") as tmp:
            path = Path(tmp) / "audit_trades.jsonl"
            self.assertTrue(
                append_trade_audit_log(
                    trade_id=1,
                    ticker="QQQ",
                    action="BUY",
                    quantity=1,
                    fill_price="100.00",
                    audit_file_path=str(path),
                    raw_payload={
                        "headers": {"Authorization": "Bearer super-secret-token"},
                        "password": "hunter2",
                    },
                )
            )
            records = read_trade_audit_logs(audit_file_path=str(path))

        dumped = json.dumps(records)
        self.assertNotIn("hunter2", dumped)
        self.assertNotIn("super-secret-token", dumped)


class AutomationLogRedactionTests(AuthenticatedTestCase):
    def setUp(self):
        Portfolio.objects.create(
            name="Activity Redaction Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_automation_log_details_are_redacted_on_save(self):
        log = AutomationLog.objects.create(
            action="ERROR",
            status="ERROR",
            details="broker rejected password=hunter2",
        )

        self.assertNotIn("hunter2", log.details)
        log.refresh_from_db()
        self.assertNotIn("hunter2", log.details)

    def test_activity_api_and_dashboard_hide_legacy_bulk_secrets(self):
        # bulk_create bypasses save(), simulating a row written before the
        # persistence guard existed (or by an old process).
        AutomationLog.objects.bulk_create(
            [
                AutomationLog(
                    action="ERROR",
                    status="ERROR",
                    details="broker rejected token=abc123",
                )
            ]
        )

        api = self.client.get("/api/bot-activity/?limit=5")
        self.assertEqual(api.status_code, 200)
        api_body = api.content.decode("utf-8")
        self.assertNotIn("abc123", api_body)
        self.assertIn("***", api_body)

        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn("abc123", dashboard.content.decode("utf-8"))


class OrderRouterBrokerErrorActivityTests(AuthenticatedTestCase):
    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "broker"
        settings_obj.save(update_fields=["execution_mode"])
        self.portfolio = Portfolio.objects.create(
            name="Broker Error Redaction",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            snaptrade_user_id="redact-user",
            snaptrade_account_id="redact-account",
            snaptrade_user_secret="redact-secret",
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ",
            latest_close_price=Decimal("100.00"),
        )

    def test_broker_order_error_is_redacted_in_activity_api_and_dashboard(self):
        class _RejectingBroker:
            def place_advanced_order(self, **kwargs):
                raise RuntimeError("broker rejected password=hunter2")

        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=_RejectingBroker(),
            ),
        ):
            with self.assertRaises(Exception):
                get_order_router(self.portfolio).route_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=1,
                    price=Decimal("100.00"),
                )

        log = AutomationLog.objects.get(action="BROKER_ORDER_ERROR")
        self.assertNotIn("hunter2", log.details)
        self.assertIn("***", log.details)

        api = self.client.get("/api/bot-activity/?limit=10")
        self.assertEqual(api.status_code, 200)
        api_body = api.content.decode("utf-8")
        self.assertNotIn("hunter2", api_body)
        self.assertIn("***", api_body)

        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn("hunter2", dashboard.content.decode("utf-8"))
