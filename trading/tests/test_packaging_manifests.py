"""Dependency manifests must be complete and reproducible."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class EagerImportHygieneTests(SimpleTestCase):
    def test_views_does_not_eagerly_import_heavy_clients(self):
        import ast

        root = Path(settings.BASE_DIR)
        tree = ast.parse(
            (root / "trading" / "views.py").read_text(encoding="utf-8")
        )
        imported = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)

        for heavy in (
            "snaptrade_client",
            "trading.services.momentum_calculator",
            "trading.services.massive_client",
            "pandas",
            "numpy",
            "massive",
        ):
            with self.subTest(module=heavy):
                self.assertNotIn(heavy, imported)


class DeployManifestTests(SimpleTestCase):
    def test_render_blueprint_wires_build_start_and_persistent_disk(self):
        root = Path(settings.BASE_DIR)
        manifest = (root / "render.yaml").read_text(encoding="utf-8")

        self.assertIn("buildCommand:", manifest)
        self.assertIn('buildCommand: "bash build.sh"', manifest)
        self.assertIn('startCommand: "bash render_start.sh"', manifest)
        # The probe must hit the trailing-slash URL directly (no 301 hop) and
        # return 503 when the daemon heartbeat is stale.
        self.assertIn("healthCheckPath: /healthz/", manifest)
        self.assertIn("mountPath: /var/data", manifest)
        self.assertIn("generateValue: true", manifest)
        self.assertIn("fromDatabase:", manifest)
        # The disk is runtime-only on Render; build-time env must not point
        # settings at an unmounted /var/data (settings mkdir/check fail there).
        for key in ("PERSISTENT_DATA_DIR", "AUDIT_LOG_DIR", "DATA_DIR"):
            with self.subTest(env=key):
                self.assertNotIn(f"key: {key}", manifest)

        build = (root / "build.sh").read_text(encoding="utf-8")
        self.assertIn("requirements.lock", build)
        # #218: an inconsistent/incomplete lock must fail the build, not deploy.
        self.assertIn("python -m pip check", build)
        self.assertLess(
            build.index("pip install -r requirements.lock"),
            build.index("python -m pip check"),
        )
        self.assertIn("manage.py check --deploy --fail-level WARNING", build)
        self.assertIn("makemigrations --check --dry-run", build)
        self.assertIn("pip check", build)
        self.assertIn("manage.py test trading portfolio", build)
        # #201: the release gate shuffles with a fixed seed so ordering
        # dependence fails before a deploy instead of in production.
        self.assertIn("--shuffle=1729", build)
        self.assertIn("collectstatic", build)
        # The gate must not touch the deployed DATABASE_URL: the managed role
        # often cannot CREATE/DROP the test database, so the build would fail
        # for the wrong reason.  It runs against an isolated SQLite database.
        gate_line = next(
            line
            for line in build.splitlines()
            if "manage.py test trading portfolio" in line
        )
        self.assertIn("USE_SQLITE=1", gate_line)
        # The release gate must run before assets are collected, so a red
        # suite blocks the deploy instead of only the final packaging step.
        self.assertLess(
            build.index("manage.py test trading portfolio"),
            build.index("manage.py collectstatic"),
        )

        script = (root / "render_start.sh").read_text(encoding="utf-8")
        self.assertIn("manage.py check --deploy", script)
        self.assertIn("manage.py migrate --noinput", script)
        self.assertIn("manage.py run_autotrader", script)
        self.assertIn("gunicorn momentum_trader.wsgi:application", script)
        # Runtime export backs settings' PERSISTENT_DATA_DIR default.
        self.assertIn(
            'export PERSISTENT_DATA_DIR="${PERSISTENT_DATA_DIR:-/var/data}"',
            script,
        )
        # A failed restore/seed must be loud, never discarded to /dev/null.
        restore_line = next(
            line
            for line in script.splitlines()
            if "restore_connected_portfolio_if_missing()" in line
        )
        self.assertNotIn("2>/dev/null", restore_line)
        self.assertIn("[Render Error] Portfolio restore", script)

    def test_ci_workflow_runs_the_documented_gates(self):
        root = Path(settings.BASE_DIR)
        workflow = (
            root / ".github" / "workflows" / "quality-gates.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("push:", workflow)
        self.assertIn("pull_request:", workflow)
        self.assertIn("requirements-dev.txt", workflow)
        for gate in (
            "manage.py check",
            "makemigrations --check --dry-run",
            "manage.py test trading portfolio",
            "ruff check",
            "mypy",
        ):
            with self.subTest(gate=gate):
                self.assertIn(gate, workflow)
        # #201: a fixed-seed shuffle catches order dependence before merge.
        self.assertIn("--shuffle=1729", workflow)

    def test_render_web_process_runs_the_daemon_as_a_child_process(self):
        root = Path(settings.BASE_DIR)
        source = (root / "manage.py").read_text(encoding="utf-8")

        # The daemon must be its own OS process: a thread inside gunicorn dies
        # with the web worker and takes the HTTP server down when it crashes.
        self.assertIn("subprocess.Popen", source)
        self.assertNotIn("RenderAutoTraderWorker", source)
        self.assertIn('env["AUTOTRADER_STANDALONE"] = "1"', source)
        # Render reads the container's stdout through a pipe: a block-buffered
        # child logs nothing at all.  The child must run unbuffered.
        self.assertIn('env["PYTHONUNBUFFERED"] = "1"', source)
        self.assertIn('return [sys.executable, "-u", os.path.abspath(argv[0]), *argv[1:]]', source)

    def test_render_start_runs_the_daemon_with_the_market_hours_gate(self):
        root = Path(settings.BASE_DIR)
        script = (root / "render_start.sh").read_text(encoding="utf-8")

        daemon_line = next(
            line
            for line in script.splitlines()
            if "manage.py run_autotrader" in line
        )
        # Production must honour market_hours_only; an override requires the
        # explicit --force flag in the command's audited guard.
        self.assertNotIn("--ignore-market-hours", daemon_line)
        self.assertIn("--standalone", daemon_line)

    def test_settings_use_storages_for_whitenoise(self):
        root = Path(settings.BASE_DIR)
        source = (root / "momentum_trader" / "settings.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("STORAGES = {", source)
        self.assertIn(
            "whitenoise.storage.CompressedStaticFilesStorage", source
        )
        self.assertNotIn("STATICFILES_STORAGE =", source)

    def test_dev_requirements_extend_the_resolved_lock(self):
        root = Path(settings.BASE_DIR)
        dev = (root / "requirements-dev.txt").read_text(encoding="utf-8")
        self.assertIn("-r requirements.lock", dev)
        self.assertNotIn("-r requirements.txt", dev)


class DependencyManifestTests(SimpleTestCase):
    def test_requirements_are_pinned_complete_and_lockable(self):
        root = Path(settings.BASE_DIR)
        requirements = (root / "requirements.txt").read_text(encoding="utf-8")
        lines = [
            line.strip()
            for line in requirements.splitlines()
            if line.strip() and not line.startswith("#")
        ]

        self.assertFalse([line for line in lines if ">=" in line])

        names = {
            line.split("==", 1)[0].lower().replace("_", "-")
            for line in lines
            if "==" in line
        }
        # urllib3 is imported directly by the market-data client and must be
        # declared, not merely inherited from a provider SDK.
        self.assertIn("urllib3", names)

        lock = root / "requirements.lock"
        self.assertTrue(lock.exists())
        locked = {
            line.split("==", 1)[0].lower().replace("_", "-")
            for line in lock.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#") and "==" in line
        }
        self.assertTrue(names.issubset(locked), names - locked)


class DependencyPinChainTests(SimpleTestCase):
    """Every file that names a version must agree with the others."""

    def test_python_version_pins_agree(self):
        root = Path(settings.BASE_DIR)
        pyversion = (root / ".python-version").read_text(encoding="utf-8").strip()
        self.assertRegex(pyversion, r"^3\.\d+\.\d+$")
        major_minor = ".".join(pyversion.split(".")[:2])

        manifest = (root / "render.yaml").read_text(encoding="utf-8")
        self.assertIn(f"value: {pyversion}", manifest)

        workflow = (
            root / ".github" / "workflows" / "quality-gates.yml"
        ).read_text(encoding="utf-8")
        self.assertIn(f'python-version: "{major_minor}"', workflow)

        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'python_version = "{major_minor}"', pyproject)

    def test_direct_pins_match_the_lock_versions(self):
        root = Path(settings.BASE_DIR)

        def pins(name):
            out = {}
            for line in (root / name).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "==" not in line:
                    continue
                pkg, version = line.split("==", 1)
                out[pkg.lower().replace("_", "-")] = version
            return out

        direct = pins("requirements.txt")
        locked = pins("requirements.lock")
        for pkg, version in direct.items():
            with self.subTest(package=pkg):
                self.assertEqual(locked.get(pkg), version)

    def test_quality_gates_runs_weekly_on_a_schedule(self):
        root = Path(settings.BASE_DIR)
        workflow = (
            root / ".github" / "workflows" / "quality-gates.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("schedule:", workflow)
        self.assertRegex(workflow, r'cron:\s*"\d+ \d+ \* \* \d"')
        self.assertIn("pip list --outdated", workflow)

    def test_dependency_doc_covers_the_upgrade_window(self):
        root = Path(settings.BASE_DIR)
        doc = (root / "docs" / "dependencies.md").read_text(encoding="utf-8")
        self.assertIn("Weekly rot check", doc)
        self.assertIn("Yearly upgrade window", doc)
        self.assertIn("requirements.lock", doc)
