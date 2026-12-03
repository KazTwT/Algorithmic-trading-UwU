"""#215: the legacy flat audit JSONL is bounded by rotation/retention."""

import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from trading.services import trade_audit_logger


class LegacyAuditRotationTests(SimpleTestCase):
    def _append(self, path, index):
        return trade_audit_logger.append_trade_audit_log(
            trade_id=index,
            ticker="QQQ",
            action="BUY",
            quantity=1,
            fill_price="100.00",
            audit_file_path=str(path),
        )

    def test_large_legacy_log_rotates_and_keeps_only_the_newest_archives(self):
        directory = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="legacy-audit-rotate-")
            )
        )
        path = directory / "audit_trades.jsonl"

        with (
            patch.object(trade_audit_logger, "MAX_LOG_BYTES", 200),
            patch.object(trade_audit_logger, "MAX_ARCHIVES", 2),
        ):
            for index in range(25):
                self.assertTrue(self._append(path, index))

        archives = sorted(directory.glob("audit_trades.*.jsonl"))
        self.assertGreaterEqual(len(archives), 1)
        self.assertLessEqual(len(archives), 2)

        # The live file still holds the newest records and stays parseable.
        records = trade_audit_logger.read_trade_audit_logs(
            audit_file_path=str(path)
        )
        self.assertGreaterEqual(len(records), 1)
        self.assertEqual(records[-1]["trade_id"], 24)
        integrity = trade_audit_logger.verify_audit_log_integrity(
            audit_file_path=str(path)
        )
        self.assertTrue(integrity["is_intact"])
        self.assertGreater(integrity["valid_count"], 0)

    def test_repeated_timestamp_never_overwrites_an_existing_archive(self):
        """#250: a repeated rotation stamp must not replace a prior archive."""
        stamp = "20261202091500123456"
        with tempfile.TemporaryDirectory(
            prefix="legacy-audit-collision-"
        ) as tmp:
            directory = Path(tmp)
            path = directory / "audit_trades.jsonl"
            existing = directory / f"audit_trades.{stamp}.jsonl"
            existing.write_text("PRE-EXISTING-ARCHIVE-DATA\n", encoding="utf-8")
            path.write_text("CURRENT-SEGMENT-DATA\n", encoding="utf-8")

            with (
                patch.object(trade_audit_logger, "MAX_LOG_BYTES", 1),
                patch.object(
                    trade_audit_logger.timezone,
                    "now",
                    return_value=datetime(2026, 12, 2, 9, 15, 0, 123456),
                ),
            ):
                trade_audit_logger._maybe_rotate_legacy_log(str(path))

            self.assertEqual(
                existing.read_text(encoding="utf-8"),
                "PRE-EXISTING-ARCHIVE-DATA\n",
            )
            rotated = sorted(directory.glob(f"audit_trades.{stamp}-*.jsonl"))
            self.assertEqual(len(rotated), 1)
            self.assertEqual(
                rotated[0].read_text(encoding="utf-8"),
                "CURRENT-SEGMENT-DATA\n",
            )

    def test_same_timestamp_pruning_does_not_reuse_low_counters(self):
        """#250 follow-up: never restart counters that retention already pruned."""
        stamp = "20261202091500123456"
        with tempfile.TemporaryDirectory(
            prefix="legacy-audit-prune-stamp-"
        ) as tmp:
            directory = Path(tmp)
            path = directory / "audit_trades.jsonl"
            for counter in (3, 4):
                (
                    directory / f"audit_trades.{stamp}-{counter:04d}.jsonl"
                ).write_text("pre-existing\n", encoding="utf-8")
            path.write_text("current\n", encoding="utf-8")

            with (
                patch.object(trade_audit_logger, "MAX_LOG_BYTES", 1),
                patch.object(trade_audit_logger, "MAX_ARCHIVES", 10),
                patch.object(
                    trade_audit_logger.timezone,
                    "now",
                    return_value=datetime(2026, 12, 2, 9, 15, 0, 123456),
                ),
            ):
                trade_audit_logger._maybe_rotate_legacy_log(str(path))

            names = {
                item.name for item in directory.glob("audit_trades.*.jsonl")
            }
            self.assertIn(f"audit_trades.{stamp}-0005.jsonl", names)
            self.assertNotIn(f"audit_trades.{stamp}-0000.jsonl", names)

    def test_small_legacy_log_is_not_rotated(self):
        directory = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(prefix="legacy-audit-small-")
            )
        )
        path = directory / "audit_trades.jsonl"

        self.assertTrue(self._append(path, 1))

        self.assertEqual(list(directory.glob("audit_trades.*.jsonl")), [])
        records = trade_audit_logger.read_trade_audit_logs(
            audit_file_path=str(path)
        )
        self.assertEqual([record["trade_id"] for record in records], [1])
