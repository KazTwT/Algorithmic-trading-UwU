"""#209: the integrity audit must report schema drift, not crash on it."""

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError, connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import TestCase

_LEAF_MIGRATION = ("trading", "0025_alter_automationlog_action")


class CheckDataIntegritySchemaDriftTests(TestCase):
    def _hide_leaf_migration(self):
        recorder = MigrationRecorder(connection)
        deleted, _ = recorder.migration_qs.filter(
            app=_LEAF_MIGRATION[0], name=_LEAF_MIGRATION[1]
        ).delete()
        self.assertEqual(deleted, 1)

    def test_database_behind_the_graph_reports_drift_and_skips_the_ledger(self):
        self._hide_leaf_migration()
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        self.assertIn("schema_drift", text)
        self.assertIn("unapplied migration", text)
        self.assertIn(_LEAF_MIGRATION[1], text)
        self.assertIn("manage.py migrate", text)
        # The ledger checks cannot be trusted before the schema is migrated.
        self.assertNotIn("settings_singleton:", text)
        self.assertIn("found 1 issue", text)

    def test_fail_on_issues_turns_drift_into_a_command_error(self):
        self._hide_leaf_migration()

        with self.assertRaises(CommandError) as ctx:
            call_command(
                "check_data_integrity",
                "--fail-on-issues",
                stdout=StringIO(),
            )

        self.assertIn("schema_drift", str(ctx.exception))

    def test_missing_column_is_reported_as_drift_not_a_traceback(self):
        out = StringIO()

        with patch(
            "trading.management.commands.check_data_integrity.history_diagnostics",
            side_effect=OperationalError(
                "no such column: pricedata.session_kind"
            ),
        ):
            call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        # Earlier checks still ran; the failed section is surfaced as drift.
        self.assertIn("settings_singleton:", text)
        self.assertIn("schema_drift", text)
        self.assertIn("OperationalError", text)
        self.assertIn("manage.py migrate", text)
        self.assertIn("Data-integrity audit found", text)
