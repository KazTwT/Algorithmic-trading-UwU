"""#43: the runbook must not present fixed issues as still open."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class DocumentationFreshnessTests(SimpleTestCase):
    def _text(self, name):
        return (Path(settings.BASE_DIR) / name).read_text(encoding="utf-8")

    def test_runbooks_do_not_list_fixed_issues_as_open(self):
        combined = "\n".join(
            self._text(name)
            for name in (
                "README.md",
                "CONTRIBUTING.md",
                "docs/architecture.md",
            )
        )
        for stale in (
            "tracked as GitHub issue #2",
            "tracked as issue #2",
            "Known V10.1 issues are #1-#9",
            "as issues #4 and #5",
            "#3: daemon boot",
            "#4: on-demand",
            "#5: after the close",
            "tracked as issue #8",
            "tracked as issue #9",
        ):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, combined)

    def test_env_reference_is_complete_and_unduplicated(self):
        readme = self._text("README.md")
        example = self._text(".env.example")
        self.assertEqual(readme.count("| `USE_SQLITE` |"), 1)
        for var in (
            "TRADING_KILL_SWITCH",
            "EMERGENCY_HALT",
            "AUDIT_LOG_DIR",
            "DATA_DIR",
            "PERSISTENT_DATA_DIR",
            "QUANTTRADER_LOCK_NAMESPACE",
        ):
            with self.subTest(var=var):
                self.assertIn(var, readme)
                self.assertIn(var, example)

    def test_scorecard_is_valid_utf8_with_readable_thresholds(self):
        scorecard = self._text("docs/strategy_v10_scorecard.md")
        self.assertNotIn("\ufffd", scorecard)
        for glyph in ("—", "§", "≤", "≥", "×"):
            with self.subTest(glyph=glyph):
                self.assertIn(glyph, scorecard)
        self.assertIn("1.25 %", scorecard)
        self.assertIn("32.6", scorecard)

    def test_canonical_commands_are_documented(self):
        readme = self._text("README.md")
        contributing = self._text("CONTRIBUTING.md")
        combined = readme + "\n" + contributing
        self.assertIn("manage.py test trading portfolio", combined)
        self.assertIn("manage.py check", combined)
