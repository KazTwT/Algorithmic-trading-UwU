"""T5: operator metrics, redaction proof and health/runbook parity."""

from __future__ import annotations

import json
import re
import socket
import urllib.request
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.db import OperationalError, connection
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Trade
from trading.models import Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.observability_metrics import (
    build_metrics_payload,
    record_broker_request,
    record_cycle,
    record_gate_failure,
    record_order_reject,
    reset_metrics,
)
from trading.services.watchdog import check_system_health

RUNBOOK = Path(settings.BASE_DIR) / "docs" / "observability-runbook.md"
STATE_ROW = re.compile(
    r"^\| `([a-z_]+)` \| `([a-zA-Z_.]+)` \| `([a-z_]+)` \| `([a-z_]+)` \|$",
    re.MULTILINE,
)


def _resolve(payload, dotted):
    current = payload
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            raise AssertionError(f"health payload has no field {dotted!r}")
        current = current[part]
    return current


class ObservabilityMetricsTests(TestCase):
    def setUp(self):
        reset_metrics()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.auto_trading_enabled = True
        self.settings.execution_interval_minutes = 15
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Observability Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            last_synced_at=timezone.now(),
            sync_status="OK",
            last_sync_attempt_at=timezone.now(),
            last_sync_attempt_ok=True,
            snaptrade_user_id="obs-user",
            snaptrade_account_id="obs-account",
            snaptrade_user_secret="obs-secret",
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.watchdog = patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={
                "status": "HEALTHY",
                "active": True,
                "age_seconds": 1.2,
                "last_pulse_iso": timezone.now().isoformat(),
                "stage": "sleeping",
                "loop_count": 4,
            },
        )
        self.watchdog.start()
        self.addCleanup(self.watchdog.stop)

    def tearDown(self):
        reset_metrics()

    def test_metrics_payload_shape_and_read_only_endpoint(self):
        record_cycle(1.5, "success")
        record_broker_request(12.0, "place_order")
        record_broker_request(20.0, "place_order", failed=True)
        record_order_reject("RISK_REJECTED")
        record_gate_failure("broker_sync")

        before = (
            Portfolio.objects.count(),
            Trade.objects.count(),
            SystemSettings.objects.count(),
        )
        network_error = AssertionError("metrics must not use the network")
        with (
            patch("socket.create_connection", side_effect=network_error),
            patch.object(urllib.request, "urlopen", side_effect=network_error),
            patch.object(Portfolio, "save", side_effect=AssertionError("write")),
            patch.object(Trade, "save", side_effect=AssertionError("write")),
            patch.object(SystemSettings, "save", side_effect=AssertionError("write")),
        ):
            response = self.client.get("/api/metrics/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        after = (
            Portfolio.objects.count(),
            Trade.objects.count(),
            SystemSettings.objects.count(),
        )
        self.assertEqual(before, after)

        self.assertTrue(payload["success"])
        self.assertTrue(payload["read_only"])
        self.assertTrue(payload["redaction"]["applied"])
        self.assertFalse(payload["redaction"]["raw_error_text_exposed"])
        self.assertEqual(payload["cycle"]["runs"], 1)
        self.assertEqual(payload["cycle"]["last_duration_seconds"], 1.5)
        self.assertEqual(payload["cycle"]["last_status"], "success")
        self.assertEqual(payload["broker"]["requests"], 2)
        self.assertEqual(payload["broker"]["failures"], 1)
        self.assertEqual(payload["broker"]["last_latency_ms"], 20.0)
        self.assertEqual(payload["order_rejects"]["total"], 1)
        self.assertEqual(
            payload["order_rejects"]["by_reason"], {"RISK_REJECTED": 1}
        )
        self.assertEqual(payload["gate_failures"]["total"], 1)
        self.assertEqual(
            payload["gate_failures"]["by_reason"], {"BROKER_SYNC": 1}
        )
        self.assertEqual(payload["sync"]["state"], "fresh")
        self.assertIsNotNone(payload["sync"]["age_seconds"])
        self.assertIsNotNone(payload["sync"]["last_confirmed_at"])
        self.assertFalse(payload["sync"]["never_synced"])

        post = self.client.post("/api/metrics/")
        self.assertEqual(post.status_code, 405)
        self.assertTrue(post.json()["read_only"])

    def test_synthetic_broker_exception_is_redacted_everywhere(self):
        token = "sk-live-LEAK-9f3a"
        account = "ACC-LEAK-9f3a"
        bare_account = "0f3c8a12-1234-5678-9abc-1234567890ab"
        sensitive = RuntimeError(
            f"broker 503 token={token} account_id={account} "
            f"account {bare_account}"
        )

        # Persist a raw legacy error as an older deployment would have.
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            broker_sync_error=str(sensitive),
            last_sync_attempt_error=str(sensitive),
            last_sync_attempt_ok=False,
            sync_status="PARTIAL",
        )
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="MARKET",
            quantity=1,
            status="SUBMITTED",
            external_order_id="alp-observability-1",
            is_settled=False,
        )

        class _ExplodingExecutor:
            def update_trade_status(self, _trade):
                raise sensitive

        service = AutoTraderService(portfolio=self.portfolio)
        service.settings.execution_mode = "broker"
        service.trading_executor = _ExplodingExecutor()

        with self.assertLogs(
            "trading.services.autotrader", level="WARNING"
        ) as captured:
            service._sync_pending_trades_locked()

        record_broker_request(
            8.0, "portfolio_sync", failed=True, error=sensitive
        )
        health = check_system_health()
        metrics = build_metrics_payload(self.portfolio)
        metrics_response = self.client.get("/api/metrics/")
        health_response = self.client.get("/api/health/")

        combined = "\n".join(
            [
                "\n".join(captured.output),
                json.dumps(health),
                json.dumps(metrics),
                metrics_response.content.decode("utf-8"),
                health_response.content.decode("utf-8"),
            ]
        )
        self.assertNotIn(token, combined)
        self.assertNotIn(account, combined)
        self.assertNotIn(bare_account, combined)
        self.assertIn("***", json.dumps(metrics))
        self.assertEqual(
            metrics["broker"]["last_error_class"], "RuntimeError"
        )
        self.assertTrue(health["broker_sync"]["error_present"])
        trade.refresh_from_db()
        self.assertNotIn(token, trade.error_message or "")

    def test_health_age_thresholds_fresh_stale_never_synced(self):
        fresh = check_system_health()
        self.assertEqual(fresh["checks"]["broker_sync"], "fresh")
        self.assertTrue(fresh["broker_sync"]["fresh"])
        self.assertFalse(fresh["broker_sync"]["never_synced"])
        self.assertIsNotNone(fresh["broker_sync"]["age_seconds"])
        self.assertEqual(fresh["http_status"], 200)

        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now() - timedelta(days=3),
            sync_status="OK",
        )
        stale = check_system_health()
        self.assertEqual(stale["checks"]["broker_sync"], "stale")
        self.assertFalse(stale["broker_sync"]["fresh"])
        self.assertGreater(stale["broker_sync"]["age_seconds"], 60)
        self.assertEqual(stale["http_status"], 503)
        self.assertEqual(
            build_metrics_payload(self.portfolio)["sync"]["state"], "stale"
        )

        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=None,
            sync_status="OK",
            broker_sync_error="",
        )
        never = check_system_health()
        self.assertEqual(never["checks"]["broker_sync"], "never_synced")
        self.assertFalse(never["broker_sync"]["fresh"])
        self.assertTrue(never["broker_sync"]["never_synced"])
        self.assertIsNone(never["broker_sync"]["age_seconds"])
        self.assertEqual(never["http_status"], 503)
        self.assertEqual(
            build_metrics_payload(self.portfolio)["sync"]["state"],
            "never_synced",
        )


class RunbookPayloadParityTests(TestCase):
    def setUp(self):
        reset_metrics()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.auto_trading_enabled = True
        self.settings.execution_interval_minutes = 15
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Parity Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            last_synced_at=timezone.now(),
            sync_status="OK",
            last_sync_attempt_at=timezone.now(),
            last_sync_attempt_ok=True,
            snaptrade_user_id="parity-user",
            snaptrade_account_id="parity-account",
            snaptrade_user_secret="parity-secret",
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.watchdog = patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={
                "status": "HEALTHY",
                "active": True,
                "age_seconds": 1.0,
                "stage": "sleeping",
            },
        )
        self.watchdog.start()
        self.addCleanup(self.watchdog.stop)

    def _documented_states(self):
        text = RUNBOOK.read_text(encoding="utf-8")
        rows = STATE_ROW.findall(text)
        self.assertTrue(rows, "runbook state contract table is missing")
        return {row[0]: row[1:] for row in rows}

    def test_health_payload_contains_every_documented_field_and_state(self):
        documented = self._documented_states()
        self.assertEqual(
            set(documented),
            {
                "daemon_asleep",
                "broker_down",
                "database_locked",
                "schema_mismatch",
                "partial_sync",
                "never_synced",
                "session_boundary",
            },
        )

        healthy = self.client.get("/api/health/")
        self.assertEqual(healthy.status_code, 200)
        payload = healthy.json()
        for state_id, (field, healthy_value, degraded_value) in documented.items():
            with self.subTest(state=state_id, field=field):
                self.assertIn(field, RUNBOOK.read_text(encoding="utf-8"))
                # Every documented field must exist in the live payload.
                _resolve(payload, field)
                if state_id != "session_boundary":
                    self.assertIn(
                        healthy_value,
                        json.dumps(_resolve(payload, field)),
                    )

        # daemon asleep
        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "DEAD", "active": False, "age_seconds": 900},
        ):
            self.assertEqual(
                check_system_health()["checks"]["autotrader"], "asleep"
            )

        # broker down / stale confirmation
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now() - timedelta(days=2),
            last_sync_attempt_ok=False,
            broker_sync_error="broker 503",
            sync_status="OK",
        )
        self.assertEqual(
            check_system_health()["checks"]["broker_sync"], "stale"
        )

        # partial sync
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=timezone.now(),
            sync_status="PARTIAL",
            broker_sync_error="balance endpoint did not confirm cash/equity",
        )
        self.assertEqual(
            check_system_health()["checks"]["broker_sync"], "partial"
        )

        # never synced
        Portfolio.objects.filter(pk=self.portfolio.pk).update(
            last_synced_at=None,
            sync_status="OK",
            broker_sync_error="",
        )
        self.assertEqual(
            check_system_health()["checks"]["broker_sync"], "never_synced"
        )

        # database locked
        with patch.object(
            connection,
            "cursor",
            side_effect=OperationalError("database is locked"),
        ):
            locked = check_system_health()
        self.assertEqual(locked["checks"]["database"], "down")
        self.assertEqual(locked["status"], "unhealthy")

        # migration/schema mismatch
        with patch.object(
            SystemSettings,
            "get_settings",
            side_effect=OperationalError("no such table: trading_systemsettings"),
        ):
            mismatch = check_system_health()
        self.assertEqual(mismatch["checks"]["database"], "schema_error")
        self.assertEqual(mismatch["status"], "degraded")

        # 23/5 session boundary: the same field flips with the clock and the
        # endpoint never contradicts the runbook.
        def _session_info(is_open, status_text, next_open, time_et):
            def _fake(dt=None, session="regular"):
                return {
                    "is_open": is_open,
                    "session": session,
                    "status_text": status_text,
                    "next_market_open": next_open,
                    "time_et": time_et,
                }

            return _fake

        with patch(
            "trading.services.market_calendar.get_market_session_info",
            side_effect=_session_info(
                True, "Market Open", None, "03:55 PM ET"
            ),
        ):
            boundary_open = self.client.get("/api/health/").json()
        self.assertIs(boundary_open["session"]["regular_open"], True)

        with patch(
            "trading.services.market_calendar.get_market_session_info",
            side_effect=_session_info(
                False, "After Hours", "Thu Dec 03 at 09:30 AM ET", "08:00 PM ET"
            ),
        ):
            boundary_closed = self.client.get("/api/health/").json()
        self.assertIs(boundary_closed["session"]["regular_open"], False)

    def test_runbook_uses_the_same_redaction_and_read_only_contract(self):
        text = RUNBOOK.read_text(encoding="utf-8")
        self.assertIn("/api/health/", text)
        self.assertIn("/api/metrics/", text)
        self.assertIn("read_only", text)
        self.assertIn("error_present", text)
        self.assertIn("raw_error_text_exposed", text)
        self.assertNotIn("functiongen", text)
        self.assertNotIn("__import__", text)
