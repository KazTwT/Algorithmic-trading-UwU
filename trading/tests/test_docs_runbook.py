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

    def test_readme_covers_overnight_execution_quality_and_runbooks(self):
        readme = self._text("README.md")
        for term in ("23/5", "slippage", "execution quality", "overnight"):
            with self.subTest(term=term):
                self.assertIn(term, readme.lower())
        for doc in (
            "docs/23-5-overnight.md",
            "docs/23-5-execution-economics.md",
            "docs/execution-quality.md",
            "docs/overnight-asymmetry.md",
            "docs/troubleshooting.md",
        ):
            with self.subTest(doc=doc):
                self.assertIn(doc, readme)

    def test_local_quick_start_disables_https_redirects(self):
        readme = self._text("README.md")
        quick_start = readme[
            readme.index("## Quick start") : readme.index("## Management commands")
        ]
        self.assertIn("runserver", quick_start)
        self.assertIn("SECURE_HTTPS=0", quick_start)

        runbook = self._text("docs/troubleshooting.md")
        self.assertIn("SECURE_HTTPS=0", runbook)
        self.assertIn("http://127.0.0.1:8000/healthz/", runbook)

    def test_env_template_lists_overnight_and_restore_aliases(self):
        example = self._text(".env.example")
        for var in (
            "ALPACA_OVERNIGHT_QUOTE_FEED",
            "SNAPTRADE_USER_ID",
            "SNAPTRADE_USER_SECRET",
            "SNAPTRADE_ACCOUNT_ID",
        ):
            with self.subTest(var=var):
                self.assertIn(var, example)

    def test_troubleshooting_runbook_covers_failure_modes(self):
        runbook = self._text("docs/troubleshooting.md")
        for topic in (
            "single-instance",
            "PARTIAL",
            "kill switch",
            "audit",
            "20:30",
            "check --deploy",
        ):
            with self.subTest(topic=topic):
                self.assertIn(topic, runbook)

    def test_canonical_commands_are_documented(self):
        readme = self._text("README.md")
        contributing = self._text("CONTRIBUTING.md")
        combined = readme + "\n" + contributing
        self.assertIn("manage.py test trading portfolio", combined)
        self.assertIn("manage.py check", combined)

    def test_readme_tracks_the_pinned_django_and_overnight_execution(self):
        import re

        from trading.services.execution_quality import (
            DEFAULT_SLIPPAGE_ALERT_CAP_BPS,
        )
        from trading.services.overnight_execution import (
            OVERNIGHT_TIME_IN_FORCE,
        )

        lock = self._text("requirements.lock")
        match = re.search(r"(?m)^Django==(\d+)\.(\d+)", lock)
        self.assertIsNotNone(match)
        readme = self._text("README.md")
        self.assertIn(f"Django {match.group(1)}.{match.group(2)}", readme)

        # The documented overnight policy must match what the code submits.
        self.assertIn(f"{OVERNIGHT_TIME_IN_FORCE} time-in-force", readme)
        forbidden_clause = readme.split(
            "are never sent into the night book"
        )[0]
        self.assertNotIn("MARKET, DAY", forbidden_clause)
        source = (
            Path(settings.BASE_DIR)
            / "trading"
            / "services"
            / "overnight_execution.py"
        ).read_text(encoding="utf-8")
        self.assertIn("time_in_force=OVERNIGHT_TIME_IN_FORCE", source)

        self.assertIn(f"{DEFAULT_SLIPPAGE_ALERT_CAP_BPS} bps", readme)

    def test_every_management_command_is_documented(self):
        root = Path(settings.BASE_DIR)
        command_dir = root / "trading" / "management" / "commands"
        names = sorted(
            path.stem
            for path in command_dir.glob("*.py")
            if not path.stem.startswith("__")
        )
        combined = self._text("README.md") + "\n" + self._text(
            "CONTRIBUTING.md"
        )
        for name in names:
            with self.subTest(command=name):
                self.assertIn(f"`{name}`", combined)

    def test_first_login_is_documented_for_local_and_render(self):
        readme = self._text("README.md")
        example = self._text(".env.example")

        self.assertIn("manage.py createsuperuser", readme)
        self.assertIn("ensure_superuser", readme)
        for var in (
            "DJANGO_SUPERUSER_USERNAME",
            "DJANGO_SUPERUSER_PASSWORD",
            "DJANGO_SUPERUSER_EMAIL",
        ):
            with self.subTest(var=var):
                self.assertIn(var, readme)
                self.assertIn(var, example)

    def test_all_local_markdown_links_resolve(self):
        import re

        root = Path(settings.BASE_DIR)
        files = [root / "README.md", root / "CONTRIBUTING.md"]
        files.extend(sorted((root / "docs").glob("*.md")))
        link = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")

        for source in files:
            if not source.exists():
                continue
            text = source.read_text(encoding="utf-8")
            for target in link.findall(text):
                target = target.strip().split("#", 1)[0]
                if not target or target.startswith(
                    ("http://", "https://", "mailto:", "#")
                ):
                    continue
                with self.subTest(source=source.name, target=target):
                    self.assertTrue((source.parent / target).exists())

    def test_windows_launchers_use_the_pinned_python_and_lock(self):
        root = Path(settings.BASE_DIR)
        for launcher in sorted(root.glob("*.bat")):
            text = launcher.read_text(encoding="utf-8", errors="replace")
            with self.subTest(launcher=launcher.name):
                self.assertIn("py -3.15", text)
                self.assertIn("requirements.lock", text)
                self.assertNotIn("3.12", text)
                self.assertNotIn("requirements.txt", text)
