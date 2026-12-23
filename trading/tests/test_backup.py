"""Tests for the nightly database backup and restore drill.

``trading.services.backup`` writes a gzipped JSONL dump plus a manifest and
proves the dump restores into a scratch SQLite database built by the real
migrations.  Every test here runs against the test database and a temporary
backup directory, so nothing touches the real ledger or the network.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import tempfile
import threading
import time
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from trading.models import PriceData, Stock
from trading.services import backup


def _seed_rows():
    """One stock, one price bar, one user in one group (an M2M through row)."""

    stock = Stock.objects.create(ticker="BKUP", name="Backup Test")
    PriceData.objects.create(
        stock=stock,
        date="2026-12-18",
        open_price="10.0000",
        high="11.0000",
        low="9.5000",
        close="10.5000",
        volume=1000,
    )
    user = User.objects.create_user(username="backup_probe", password="x")
    group = Group.objects.create(name="backup_probe_group")
    user.groups.add(group)
    return stock, user, group


class BackupTestCase(TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="backup-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        # The drill registers a scratch SQLite alias at call time; Django's
        # test guard blocks any alias that is not listed in ``databases``.
        patcher = patch.object(
            type(self), "databases", frozenset(self.databases) | {"backup_drill"}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        _seed_rows()


class CreateBackupTests(BackupTestCase):
    def test_create_backup_writes_dump_and_manifest(self):
        result = backup.create_backup(dest_dir=self.dir, keep=7)

        path = Path(result["path"])
        self.assertTrue(path.exists())
        self.assertTrue(path.name.startswith("backup-"))
        self.assertTrue(path.name.endswith(".jsonl.gz"))
        self.assertEqual(result["bytes"], path.stat().st_size)
        self.assertEqual(result["sha256"], backup._sha256(path))

        manifest = backup.load_manifest(path)
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest["file"], path.name)
        self.assertEqual(manifest["sha256"], result["sha256"])
        self.assertEqual(manifest["bytes"], result["bytes"])
        self.assertEqual(manifest["format"], "jsonl.gz")
        self.assertEqual(manifest["vendor"], "sqlite")
        self.assertEqual(manifest["objects"], result["objects"])
        self.assertEqual(manifest["tables"]["trading_stock"], 1)
        self.assertEqual(manifest["tables"]["trading_pricedata"], 1)
        self.assertEqual(manifest["tables"]["auth_user"], 1)
        self.assertEqual(manifest["tables"]["auth_user_groups"], 1)
        self.assertEqual(manifest["objects"], sum(manifest["tables"].values()))

    def test_dump_is_gzipped_jsonl(self):
        result = backup.create_backup(dest_dir=self.dir)
        with gzip.open(result["path"], "rt", encoding="utf-8") as fh:
            first = json.loads(fh.readline())
        self.assertIn("model", first)
        self.assertIn("pk", first)
        self.assertIn("fields", first)

    def test_create_backup_prunes_to_keep(self):
        first = backup.create_backup(dest_dir=self.dir, keep=10)
        second = backup.create_backup(dest_dir=self.dir, keep=10)
        third = backup.create_backup(dest_dir=self.dir, keep=2)

        remaining = [p.name for p in backup.list_backups(self.dir)]
        self.assertEqual(len(remaining), 2)
        self.assertNotIn(first["file"], remaining)
        self.assertIn(second["file"], remaining)
        self.assertIn(third["file"], remaining)
        self.assertEqual(third["pruned"], [first["file"]])
        self.assertFalse(Path(first["manifest"]).exists())
        self.assertTrue(Path(second["manifest"]).exists())

    def test_create_backup_removes_partial_on_failure(self):
        with patch.object(backup, "call_command", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                backup.create_backup(dest_dir=self.dir)
        self.assertEqual(list(self.dir.glob("*.partial.gz")), [])
        self.assertEqual(backup.list_backups(self.dir), [])

    def test_list_and_latest_backup_ordering(self):
        self.assertIsNone(backup.latest_backup(self.dir))
        first = backup.create_backup(dest_dir=self.dir)
        second = backup.create_backup(dest_dir=self.dir)
        files = backup.list_backups(self.dir)
        self.assertEqual([p.name for p in files], [first["file"], second["file"]])
        self.assertEqual(backup.latest_backup(self.dir).name, second["file"])

    def test_backup_dir_uses_setting(self):
        with override_settings(BACKUP_DIR=str(self.dir)):
            self.assertEqual(backup.backup_dir(), self.dir)
        with override_settings(BACKUP_DIR=""):
            self.assertEqual(
                backup.backup_dir(), Path(backup.settings.DATA_DIR) / "backups"
            )


class RestoreDrillTests(BackupTestCase):
    def setUp(self):
        super().setUp()
        self.created = backup.create_backup(dest_dir=self.dir)

    def test_restore_drill_ok(self):
        result = backup.restore_drill(self.created["path"])

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(result["restored_objects"], result["expected_objects"])
        self.assertEqual(result["restored_objects"], self.created["objects"])
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["unexpected_tables"], [])
        self.assertEqual(result["drift"], {})
        self.assertIsInstance(result["seconds"], float)

    def test_restore_drill_detects_sha_mismatch(self):
        path = Path(self.created["path"])
        with open(path, "ab") as fh:
            fh.write(b"tamper")

        result = backup.restore_drill(path)

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "sha256 mismatch")
        self.assertEqual(result["expected_sha256"], self.created["sha256"])
        self.assertNotEqual(result["actual_sha256"], self.created["sha256"])

    def test_restore_drill_detects_count_mismatch(self):
        manifest_path = Path(self.created["manifest"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["tables"]["trading_stock"] = 99
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        result = backup.restore_drill(self.created["path"])

        self.assertFalse(result["ok"])
        self.assertEqual(
            result["mismatches"],
            [{"table": "trading_stock", "expected": 99, "restored": 1}],
        )

    def test_restore_drill_without_manifest_counts_the_dump(self):
        Path(self.created["manifest"]).unlink()

        result = backup.restore_drill(self.created["path"])

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["expected_objects"], self.created["objects"])

    def test_restore_drill_missing_file(self):
        result = backup.restore_drill(self.dir / "nope.jsonl.gz")

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no backup file found")

    def test_restore_drill_reports_drift_but_still_passes(self):
        Stock.objects.create(ticker="LATER", name="Added after the dump")

        result = backup.restore_drill(self.created["path"])

        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["drift"]["trading_stock"], {"backup": 1, "live": 2}
        )

    def test_restore_drill_keep_scratch(self):
        result = backup.restore_drill(self.created["path"], keep_scratch=True)
        scratch = Path(result["scratch"])
        self.addCleanup(shutil.rmtree, scratch.parent, True)

        self.assertTrue(result["ok"], result)
        self.assertTrue(scratch.exists())

    def test_restore_drill_defaults_to_latest_backup(self):
        with override_settings(BACKUP_DIR=str(self.dir)):
            result = backup.restore_drill()
        self.assertTrue(result["ok"], result)
        self.assertEqual(Path(result["file"]).name, self.created["file"])


class BackupIfDueTests(BackupTestCase):
    def test_first_call_creates_then_skips_while_fresh(self):
        first = backup.backup_if_due(dest_dir=self.dir)
        self.assertTrue(first["attempted"])
        self.assertTrue(Path(first["path"]).exists())

        second = backup.backup_if_due(dest_dir=self.dir)
        self.assertFalse(second["attempted"])
        self.assertEqual(second["reason"], "fresh")
        self.assertEqual(second["file"], first["file"])
        self.assertEqual(len(backup.list_backups(self.dir)), 1)

    def test_stale_backup_is_replaced(self):
        first = backup.backup_if_due(dest_dir=self.dir)
        old = time.time() - 25 * 3600
        os.utime(first["path"], (old, old))

        second = backup.backup_if_due(dest_dir=self.dir)

        self.assertTrue(second["attempted"])
        self.assertNotEqual(second["file"], first["file"])
        self.assertEqual(len(backup.list_backups(self.dir)), 2)

    def test_failure_is_swallowed(self):
        with patch.object(backup, "create_backup", side_effect=RuntimeError("disk")):
            result = backup.backup_if_due(dest_dir=self.dir)
        self.assertTrue(result["attempted"])
        self.assertIn("disk", result["error"])


class BackupThreadTests(TestCase):
    def setUp(self):
        # A leaked worker from another test would be returned by
        # start_backup_thread() instead of a fresh, patched one.
        backup.stop_backup_thread()

    def test_thread_starts_once_and_stops(self):
        called = threading.Event()
        with patch.object(
            backup, "backup_if_due", side_effect=lambda *a, **k: called.set()
        ):
            thread = backup.start_backup_thread(interval_seconds=60)
            try:
                self.assertTrue(thread.is_alive())
                self.assertEqual(thread.name, "DatabaseBackupThread")
                self.assertIs(backup.start_backup_thread(interval_seconds=60), thread)
                self.assertTrue(called.wait(5.0))
            finally:
                backup.stop_backup_thread()
        self.assertFalse(thread.is_alive())


class BackupCommandTests(BackupTestCase):
    def test_backup_database_command_json(self):
        out = StringIO()
        call_command(
            "backup_database",
            dir=str(self.dir),
            keep=2,
            json=True,
            stdout=out,
        )
        payload = json.loads(out.getvalue())
        self.assertTrue(Path(payload["path"]).exists())
        self.assertGreater(payload["objects"], 0)
        self.assertGreater(payload["tables"], 0)
        self.assertNotIn("drill", payload)

    def test_backup_database_command_verify(self):
        out = StringIO()
        call_command(
            "backup_database",
            dir=str(self.dir),
            verify=True,
            json=True,
            stdout=out,
        )
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["drill"]["ok"], payload["drill"])
        self.assertEqual(payload["drill"]["integrity"], "ok")

    def test_backup_database_command_raises_when_drill_fails(self):
        with patch(
            "trading.management.commands.backup_database.restore_drill",
            return_value={"ok": False, "error": "boom"},
        ):
            with self.assertRaises(CommandError):
                call_command(
                    "backup_database", dir=str(self.dir), verify=True, stdout=StringIO()
                )

    def test_restore_drill_command_json(self):
        created = backup.create_backup(dest_dir=self.dir)
        out = StringIO()
        call_command("restore_drill", file=created["path"], json=True, stdout=out)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"], payload)

    def test_restore_drill_command_raises_on_failure(self):
        with self.assertRaises(CommandError):
            call_command(
                "restore_drill",
                file=str(self.dir / "missing.jsonl.gz"),
                stdout=StringIO(),
            )
