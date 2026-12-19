"""#77/#78/#79: audit de-duplication, persistence wiring, and retention."""

import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio, Trade
from trading.models import Stock
from trading.services import audit_logger as audit_module
from trading.services.audit_logger import (
    AuditTrailCorruptError,
    FileLock,
    TradeAuditLogger,
)


class AuditRotationTests(SimpleTestCase):
    def test_jsonl_rotates_and_keeps_the_chain_valid(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-rotate-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        original = logger.MAX_LOG_BYTES
        logger.MAX_LOG_BYTES = 300
        try:
            for _ in range(12):
                logger.log_event(
                    "ORDER_CREATED", trade=None, data={"trade_id": 1}
                )
        finally:
            logger.MAX_LOG_BYTES = original

        files = list(directory.glob("audit*.jsonl"))
        self.assertGreaterEqual(len(files), 2)
        self.assertTrue(logger.verify_audit_trail()["valid"])

    def test_rotation_keeps_only_the_newest_archives(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-cap-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        original_bytes = logger.MAX_LOG_BYTES
        original_archives = logger.MAX_ARCHIVES
        logger.MAX_LOG_BYTES = 250
        logger.MAX_ARCHIVES = 2
        try:
            for _ in range(30):
                logger.log_event(
                    "ORDER_CREATED", trade=None, data={"trade_id": 2}
                )
        finally:
            logger.MAX_LOG_BYTES = original_bytes
            logger.MAX_ARCHIVES = original_archives

        archives = list(directory.glob("audit.*.jsonl"))
        self.assertLessEqual(len(archives), 2)


class AuditMalformedRecordTests(SimpleTestCase):
    """#214: structural corruption is reported, never raised."""

    def _log_with_raw(self, raw_line):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-malformed-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        logger.log_event("ORDER_CREATED", trade=None, data={"trade_id": 1})
        path = directory / "audit.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(raw_line + "\n")
        return logger

    def test_non_object_and_invalid_field_shapes_are_corruption_not_crashes(self):
        for raw_line in (
            "[]",
            "null",
            "{}",
            '{"seq": "1", "hash": "abc", "prev_hash": "def"}',
            '{"seq": 2, "hash": 123, "prev_hash": null}',
            '{"seq": 2, "hash": "abc"}',
        ):
            with self.subTest(raw=raw_line):
                logger = self._log_with_raw(raw_line)

                report = logger.verify_audit_trail()

                self.assertFalse(report["valid"])
                self.assertGreaterEqual(report["corrupted_records_count"], 1)

    def test_replay_of_a_structurally_corrupt_log_fails_cleanly(self):
        logger = self._log_with_raw("[]")

        replay = logger.replay_audit_trail()

        self.assertFalse(replay["success"])
        self.assertFalse(replay["verification"]["valid"])


class AuditSegmentChainTests(SimpleTestCase):
    """#216: rotated segments form one verifiable chain."""

    def _rotate_many(self, *, max_bytes=300, max_archives=20, count=20):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-segments-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        original_bytes = logger.MAX_LOG_BYTES
        original_archives = logger.MAX_ARCHIVES
        logger.MAX_LOG_BYTES = max_bytes
        logger.MAX_ARCHIVES = max_archives
        try:
            for _ in range(count):
                logger.log_event(
                    "ORDER_CREATED", trade=None, data={"trade_id": 1}
                )
        finally:
            logger.MAX_LOG_BYTES = original_bytes
            logger.MAX_ARCHIVES = original_archives
        return directory, logger

    @staticmethod
    def _first_record(path):
        return json.loads(path.read_text(encoding="utf-8").splitlines()[0])

    @staticmethod
    def _last_record(path):
        return json.loads(path.read_text(encoding="utf-8").splitlines()[-1])

    def test_each_segment_continues_the_previous_hash_chain(self):
        directory, logger = self._rotate_many()

        archives = sorted(directory.glob("audit.*.jsonl"))
        live = directory / "audit.jsonl"
        self.assertGreaterEqual(len(archives), 2)
        first = self._first_record(archives[0])
        self.assertEqual(first["seq"], 0)
        self.assertEqual(first["prev_hash"], audit_module.GENESIS_HASH)

        previous = self._last_record(archives[0])
        for segment in archives[1:] + [live]:
            head = self._first_record(segment)
            self.assertEqual(head["seq"], previous["seq"] + 1)
            self.assertEqual(head["prev_hash"], previous["hash"])
            previous = self._last_record(segment)

        self.assertTrue(logger.verify_audit_trail()["valid"])

    def test_deleting_an_archive_breaks_verification(self):
        directory, logger = self._rotate_many()
        archives = sorted(directory.glob("audit.*.jsonl"))
        self.assertGreaterEqual(len(archives), 2)

        archives[0].unlink()

        report = logger.verify_audit_trail()
        self.assertFalse(report["valid"])
        self.assertGreaterEqual(report["corrupted_records_count"], 1)

    def test_retention_pruning_advances_the_anchor_and_stays_verifiable(self):
        directory, logger = self._rotate_many(max_archives=2)

        archives = sorted(directory.glob("audit.*.jsonl"))
        self.assertLessEqual(len(archives), 2)
        self.assertTrue((directory / "audit.chainanchor.json").exists())
        self.assertTrue(logger.verify_audit_trail()["valid"])

        # Deleting a retained archive after pruning must still be detected:
        # the anchor points at the last record before the retained chain.
        archives[0].unlink()
        self.assertFalse(logger.verify_audit_trail()["valid"])

    def test_same_timestamp_rotations_never_overwrite_a_segment(self):
        from datetime import datetime, timezone as dt_timezone

        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-collision-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        fixed = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=dt_timezone.utc)
        original_bytes = logger.MAX_LOG_BYTES
        original_archives = logger.MAX_ARCHIVES
        logger.MAX_LOG_BYTES = 1
        logger.MAX_ARCHIVES = 10
        try:
            with patch(
                "trading.services.audit_logger.timezone.now",
                return_value=fixed,
            ):
                for _ in range(4):
                    logger.log_event(
                        "ORDER_CREATED", trade=None, data={"trade_id": 1}
                    )
        finally:
            logger.MAX_LOG_BYTES = original_bytes
            logger.MAX_ARCHIVES = original_archives

        archives = sorted(directory.glob("audit.*.jsonl"))
        self.assertEqual(len(archives), 4)
        self.assertTrue(logger.verify_audit_trail()["valid"])

    def test_same_timestamp_pruning_keeps_segments_chronological(self):
        """A pruned counter must never be reused, or a newer segment sorts first."""
        from datetime import datetime, timezone as dt_timezone

        fixed = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=dt_timezone.utc)
        stamp = fixed.strftime("%Y%m%d%H%M%S%f")
        with tempfile.TemporaryDirectory(
            prefix="audit-prune-stamp-"
        ) as tmp:
            directory = Path(tmp)
            path = directory / "audit.jsonl"
            logger = TradeAuditLogger(log_file=path)
            # Retention already pruned 0..2; the next segment must not restart
            # at 0 and sort ahead of these survivors.
            for counter in (3, 4):
                (directory / f"audit.{stamp}-{counter:04d}.jsonl").write_text(
                    "{}\n", encoding="utf-8"
                )
            original_bytes = logger.MAX_LOG_BYTES
            original_archives = logger.MAX_ARCHIVES
            logger.MAX_LOG_BYTES = 1
            logger.MAX_ARCHIVES = 10
            try:
                with (
                    patch(
                        "trading.services.audit_logger.timezone.now",
                        return_value=fixed,
                    ),
                    FileLock(logger.lock_file),
                ):
                    logger._maybe_rotate_locked()
            finally:
                logger.MAX_LOG_BYTES = original_bytes
                logger.MAX_ARCHIVES = original_archives

            names = {p.name for p in directory.glob("audit.*.jsonl")}
            self.assertIn(f"audit.{stamp}-0005.jsonl", names)
            self.assertNotIn(f"audit.{stamp}-0000.jsonl", names)

    def test_replay_walks_every_rotated_archive(self):
        with tempfile.TemporaryDirectory(
            prefix="audit-replay-archives-"
        ) as tmp:
            directory = Path(tmp)
            logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
            logger.MAX_LOG_BYTES = 1
            logger.MAX_ARCHIVES = 50
            try:
                for index in range(12):
                    logger.log_event(
                        "ORDER_FILLED",
                        trade=None,
                        data={
                            "trade_id": 100 + index,
                            "portfolio_id": 1,
                            "trade_type": "BUY",
                            "quantity": 1,
                            "filled_quantity": 1,
                            "filled_price": "100.00",
                            "status": "FILLED",
                        },
                    )
            finally:
                logger.MAX_LOG_BYTES = 50 * 1024 * 1024
                logger.MAX_ARCHIVES = 5

            self.assertGreaterEqual(
                len(list(directory.glob("audit.*.jsonl"))), 2
            )
            replay = logger.replay_audit_trail()

        self.assertTrue(replay["success"])
        self.assertEqual(replay["total_trades_reconstructed"], 12)
        self.assertEqual(replay["total_fills_replayed"], 12)

    def test_restart_after_rotation_continues_instead_of_rerooting(self):
        directory, logger = self._rotate_many(count=6)

        # Simulate a crash immediately after rotation, before the first record
        # of the new segment was written.
        live = directory / "audit.jsonl"
        original = logger.MAX_LOG_BYTES
        logger.MAX_LOG_BYTES = 1
        try:
            with audit_module.FileLock(logger.lock_file):
                logger._maybe_rotate_locked()
        finally:
            logger.MAX_LOG_BYTES = original
        if live.exists():
            live.unlink()

        archives = sorted(directory.glob("audit.*.jsonl"))
        self.assertGreaterEqual(len(archives), 1)
        last_archived = self._last_record(archives[-1])

        reopened = TradeAuditLogger(log_file=live)
        record = reopened.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 2}
        )

        self.assertEqual(record["seq"], last_archived["seq"] + 1)
        self.assertEqual(record["prev_hash"], last_archived["hash"])
        self.assertTrue(reopened.verify_audit_trail()["valid"])


class AuditLockDegradationTests(SimpleTestCase):
    def setUp(self):
        audit_module.reset_audit_lock_degraded_count()

    def tearDown(self):
        audit_module.reset_audit_lock_degraded_count()

    def test_lock_contention_warns_counts_and_marks_the_record(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-lock-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")

        with (
            patch.object(FileLock, "_acquire", side_effect=OSError("busy")),
            patch.object(audit_module.time, "sleep", return_value=None),
            self.assertLogs(
                "trading.services.audit_logger", level="WARNING"
            ) as captured,
        ):
            record = logger.log_event(
                "ORDER_CREATED", trade=None, data={"trade_id": 1}
            )

        self.assertTrue(record["metadata"]["audit_lock_degraded"])
        self.assertEqual(audit_module.get_audit_lock_degraded_count(), 1)
        self.assertIn(
            "WITHOUT cross-process exclusion", "\n".join(captured.output)
        )
        self.assertTrue(logger.verify_audit_trail()["valid"])


class AuditTornTailTests(SimpleTestCase):
    def test_torn_tail_is_quarantined_and_chain_continues(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-torn-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        first = logger.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 1}
        )
        path = directory / "audit.jsonl"
        path.write_bytes(path.read_bytes() + b'{"seq": 2, "broken": ')

        before = logger.verify_audit_trail()
        self.assertFalse(before["valid"])

        second = logger.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 2}
        )

        self.assertEqual(second["seq"], first["seq"] + 1)
        self.assertEqual(second["prev_hash"], first["hash"])
        self.assertTrue(logger.verify_audit_trail()["valid"])
        self.assertTrue(
            (directory / "audit.jsonl.corrupt").exists()
        )

    def test_long_valid_final_record_is_not_mistaken_for_a_torn_tail(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-long-tail-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        first = logger.log_event(
            "ORDER_CREATED",
            trade=None,
            data={"trade_id": 1, "metadata": {"blob": "x" * 6000}},
        )
        path = directory / "audit.jsonl"
        self.assertGreater(len(path.read_bytes().splitlines()[-1]), 4096)

        reopened = TradeAuditLogger(log_file=path)
        second = reopened.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 2}
        )

        self.assertEqual(second["seq"], first["seq"] + 1)
        self.assertEqual(second["prev_hash"], first["hash"])
        self.assertTrue(reopened.verify_audit_trail()["valid"])
        self.assertFalse((directory / "audit.jsonl.corrupt").exists())

    def test_missing_trailing_newline_is_restored_before_append(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-no-newline-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        first = logger.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 1}
        )
        path = directory / "audit.jsonl"
        path.write_bytes(path.read_bytes().rstrip(b"\n"))

        reopened = TradeAuditLogger(log_file=path)
        second = reopened.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 2}
        )

        self.assertEqual(second["seq"], first["seq"] + 1)
        self.assertEqual(second["prev_hash"], first["hash"])
        self.assertTrue(path.read_bytes().endswith(b"\n"))
        self.assertTrue(reopened.verify_audit_trail()["valid"])

    def test_torn_tail_is_repaired_before_rotation(self):
        directory = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="audit-rotate-torn-")
            )
        )
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        first = logger.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 1}
        )
        path = directory / "audit.jsonl"
        valid_size = path.stat().st_size
        path.write_bytes(path.read_bytes() + b"x" * 1024)
        # Over the cap only while the torn bytes are present.
        logger.MAX_LOG_BYTES = valid_size + 512

        second = logger.log_event(
            "ORDER_CREATED", trade=None, data={"trade_id": 2}
        )

        self.assertEqual(second["seq"], first["seq"] + 1)
        self.assertEqual(second["prev_hash"], first["hash"])
        self.assertTrue(logger.verify_audit_trail()["valid"])
        self.assertTrue((directory / "audit.jsonl.corrupt").exists())
        self.assertEqual(list(directory.glob("audit.*.jsonl")), [])

    def test_unrecoverable_torn_tail_refuses_to_append(self):
        directory = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="audit-unrecoverable-")
            )
        )
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        logger.log_event("ORDER_CREATED", trade=None, data={"trade_id": 1})
        path = directory / "audit.jsonl"
        path.write_bytes(path.read_bytes() + b'{"seq": 2, "broken": ')
        before = path.read_bytes()

        with patch.object(
            TradeAuditLogger, "_recover_torn_tail", return_value=False
        ):
            with self.assertRaises(AuditTrailCorruptError):
                logger.log_event(
                    "ORDER_CREATED", trade=None, data={"trade_id": 2}
                )

        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(logger.verify_audit_trail()["valid"])


class AuditContextTests(TestCase):
    def test_record_captures_strategy_context_and_correlation(self):
        portfolio = Portfolio.objects.create(
            name="Audit Context Portfolio",
            initial_cash=100,
            current_cash=100,
            total_value=100,
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        trade = Trade.objects.create(
            portfolio=portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.0000"),
            status="SUBMITTED",
            source="v10",
            is_overnight=True,
            time_in_force="GTC",
            decision_reference_price=Decimal("100.0000"),
            decision_reference_source="rth_close",
            slippage_bps=Decimal("0.0000"),
            slippage_source="decision",
            slippage_session="regular",
        )
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-context-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")

        record = logger.log_event("ORDER_FILLED", trade=trade)

        self.assertEqual(record["source"], "v10")
        self.assertIs(record["is_overnight"], True)
        self.assertEqual(record["time_in_force"], "GTC")
        self.assertEqual(record["correlation_id"], f"trade-{trade.id}")
        self.assertEqual(record["decision_reference_price"], "100.0000")
        self.assertEqual(record["decision_reference_source"], "rth_close")
        # Zero slippage is a measurement, not a missing value.
        self.assertEqual(record["slippage_bps"], "0.0000")
        self.assertEqual(record["slippage_source"], "decision")
        self.assertEqual(record["slippage_session"], "regular")
        self.assertTrue(logger.verify_audit_trail()["valid"])

        trade.delete()
        persisted = json.loads(
            (directory / "audit.jsonl").read_text(encoding="utf-8").splitlines()[-1]
        )
        self.assertEqual(persisted["correlation_id"], f"trade-{record['trade_id']}")
        self.assertEqual(persisted["source"], "v10")
        self.assertIs(persisted["is_overnight"], True)
        self.assertEqual(persisted["slippage_bps"], "0.0000")


    def test_startup_repairs_a_torn_tail_before_the_first_write(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-startup-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        logger.log_event("ORDER_CREATED", trade=None, data={"trade_id": 1})
        path = directory / "audit.jsonl"
        path.write_bytes(path.read_bytes() + b'{"seq": 2,')

        reopened = TradeAuditLogger(log_file=path)

        self.assertTrue(reopened.verify_audit_trail()["valid"])
        self.assertTrue((directory / "audit.jsonl.corrupt").exists())

    def test_data_only_record_stays_self_contained_across_a_restart(self):
        directory = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="audit-selfcontained-")
            )
        )
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        logger.log_event(
            "ORDER_FILLED",
            trade=None,
            data={
                "trade_id": 9001,
                "portfolio_id": 42,
                "portfolio_name": "V10 Book",
                "ticker": "QQQ",
                "trade_type": "BUY",
                "status": "FILLED",
                "quantity": 2,
                "filled_quantity": 2,
                "filled_price": "400.0000",
                "source": "v10",
                "is_overnight": True,
                "time_in_force": "GTC",
                "decision_reference_price": "399.5000",
                "decision_reference_source": "rth_close",
                "slippage_bps": "12.5000",
                "slippage_source": "decision",
                "slippage_session": "overnight",
                "correlation_id": "cycle-2026-12-01-open",
            },
        )
        path = directory / "audit.jsonl"

        reopened = TradeAuditLogger(log_file=path)
        persisted = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])

        self.assertEqual(persisted["correlation_id"], "cycle-2026-12-01-open")
        self.assertEqual(persisted["source"], "v10")
        self.assertIs(persisted["is_overnight"], True)
        self.assertEqual(persisted["decision_reference_price"], "399.5000")
        self.assertEqual(persisted["slippage_bps"], "12.5000")
        self.assertEqual(persisted["slippage_session"], "overnight")

        replay = reopened.replay_audit_trail()
        self.assertTrue(replay["success"])
        self.assertEqual(replay["total_trades_reconstructed"], 1)
        self.assertEqual(replay["total_fills_replayed"], 1)
        self.assertEqual(replay["trades"][9001]["status"], "FILLED")

    def test_regular_session_record_keeps_false_overnight_and_zero_slippage(
        self,
    ):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-regular-")))
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")
        logger.log_event(
            "ORDER_FILLED",
            trade=None,
            data={
                "trade_id": 9002,
                "portfolio_id": 43,
                "ticker": "BIL",
                "trade_type": "BUY",
                "status": "FILLED",
                "quantity": 1,
                "filled_quantity": 1,
                "filled_price": "91.5000",
                "source": "v10",
                "is_overnight": False,
                "slippage_bps": 0,
                "slippage_source": "decision",
                "slippage_session": "regular",
            },
        )
        path = directory / "audit.jsonl"

        reopened = TradeAuditLogger(log_file=path)
        persisted = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])

        # A regular-session record is a measurement, not a missing value.
        self.assertIs(persisted["is_overnight"], False)
        self.assertEqual(persisted["slippage_bps"], "0")

        replay = reopened.replay_audit_trail()
        self.assertTrue(replay["success"])
        self.assertEqual(replay["total_trades_reconstructed"], 1)
        self.assertEqual(replay["trades"][9002]["status"], "FILLED")


class AuditLockHealthTests(TestCase):
    def setUp(self):
        audit_module.reset_audit_lock_degraded_count()

    def tearDown(self):
        audit_module.reset_audit_lock_degraded_count()

    def test_health_exposes_the_degraded_counter(self):
        directory = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="audit-lock-"))
        )
        logger = TradeAuditLogger(log_file=directory / "audit.jsonl")

        with (
            patch.object(FileLock, "_acquire", side_effect=OSError("busy")),
            patch.object(audit_module.time, "sleep", return_value=None),
            self.assertLogs("trading.services.audit_logger", level="WARNING"),
        ):
            logger.log_event("ORDER_CREATED", trade=None, data={"trade_id": 1})

        from trading.services.watchdog import check_system_health

        health = check_system_health()

        self.assertEqual(health["audit_lock_degraded"], 1)


class DeployPersistenceWiringTests(SimpleTestCase):
    def test_render_script_persists_audit_and_data_on_the_disk(self):
        script = (
            Path(settings.BASE_DIR) / "render_start.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("export AUDIT_LOG_DIR", script)
        self.assertIn("export DATA_DIR", script)
        self.assertIn("/var/data/logs", script)
        self.assertIn("tail -n +4", script)  # daemon log retention


class AuditHookDeduplicationTests(TestCase):
    def _records_for(self, trade_id):
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        if not path.exists():
            return []
        records = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("trade_id") == trade_id:
                records.append(record)
        return records

    def test_non_lifecycle_save_does_not_append_an_order_record(self):
        portfolio = Portfolio.objects.create(
            name="Audit Dedup Portfolio",
            initial_cash=10,
            current_cash=10,
            total_value=10,
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        with self.captureOnCommitCallbacks(execute=True):
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type="BUY",
                order_type="LIMIT",
                quantity=1,
                price=1,
                limit_price=1,
                status="SUBMITTED",
            )
        created_count = len(self._records_for(trade.id))

        # A save that only touches a non-lifecycle field must not audit again.
        trade.save(update_fields=["error_message"])
        self.assertEqual(len(self._records_for(trade.id)), created_count)

        # Reconciled ids alone are not a lifecycle change.
        trade.external_order_id = "alp-reconciled"
        trade.save(update_fields=["external_order_id"])
        self.assertEqual(len(self._records_for(trade.id)), created_count)

        # A real lifecycle change still appends exactly one record.
        trade.status = "FILLED"
        with self.captureOnCommitCallbacks(execute=True):
            trade.save(update_fields=["status"])
        self.assertEqual(
            len(self._records_for(trade.id)), created_count + 1
        )


class AuditRollbackTests(TestCase):
    def _record_count(self):
        path = Path(settings.TRADE_AUDIT_LOG_FILE)
        if not path.exists():
            return 0
        return len(
            [
                line
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        )

    def test_rolled_back_fill_does_not_write_a_phantom_record(self):
        """#257: a failed fill transaction must not leave ORDER_* records."""
        portfolio = Portfolio.objects.create(
            name="Rollback Audit Portfolio",
            initial_cash=Decimal("0.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("0.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        before = self._record_count()

        with self.assertRaises(ValueError):
            Trade.record_filled_trade(
                portfolio=portfolio,
                stock=stock,
                trade_type="BUY",
                quantity=1,
                price=Decimal("100.00"),
                enforce_cash=True,
            )

        self.assertEqual(Trade.objects.count(), 0)
        self.assertEqual(self._record_count(), before)
