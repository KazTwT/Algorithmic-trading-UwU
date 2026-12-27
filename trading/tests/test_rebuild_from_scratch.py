"""E9: the deploy pipeline rebuilds a working app from an empty database.

Runs the same commands the Render build/start scripts run, against a throwaway
SQLite file in a temp directory, and asserts every step exits 0.  This is the
"rebuild from scratch" test: a fresh checkout with no database must reach a
healthy app without manual steps.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BASE_DIR = Path(settings.BASE_DIR)


def _env(db_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "USE_SQLITE": "1",
            "SQLITE_PATH": str(db_path),
            "DEBUG": "0",
            "SECURE_HTTPS": "1",
            "SECRET_KEY": secrets.token_urlsafe(64),
            "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver",
            "DJANGO_SETTINGS_MODULE": "momentum_trader.settings",
        }
    )
    # Never let a real database or broker credential leak into the rebuild.
    for name in (
        "DATABASE_URL",
        "SNAPTRADE_CLIENT_ID",
        "SNAPTRADE_CLIENT_SECRET",
        "APCA_API_KEY_ID",
        "APCA_API_SECRET_KEY",
        "ALPACA_API_KEY",
        "ALPACA_SECRET_KEY",
        "MASSIVE_API_KEY",
    ):
        env.pop(name, None)
    return env


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )


class RebuildFromScratchTests(SimpleTestCase):
    def test_deploy_pipeline_runs_on_a_fresh_database(self):
        with tempfile.TemporaryDirectory(prefix="rebuild-") as td:
            db_path = Path(td) / "rebuild.sqlite3"
            env = _env(db_path)

            steps = (
                ["check", "--deploy", "--fail-level", "WARNING"],
                ["makemigrations", "--check", "--dry-run", "--noinput"],
                ["migrate", "--noinput"],
                ["collectstatic", "--dry-run", "--noinput"],
                ["system_health"],
            )
            for args in steps:
                with self.subTest(step=" ".join(args)):
                    proc = _run(args, env)
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"manage.py {' '.join(args)} failed:\n"
                        f"STDOUT:\n{proc.stdout[-2000:]}\n"
                        f"STDERR:\n{proc.stderr[-2000:]}",
                    )
            self.assertTrue(db_path.exists(), "migrate did not create the database")

    def test_fresh_database_serves_healthz(self):
        with tempfile.TemporaryDirectory(prefix="rebuild-health-") as td:
            db_path = Path(td) / "rebuild.sqlite3"
            env = _env(db_path)
            proc = _run(["migrate", "--noinput"], env)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])

            probe = (
                "import django, os;"
                "os.environ.setdefault('DJANGO_SETTINGS_MODULE',"
                " 'momentum_trader.settings');"
                "django.setup();"
                "from django.test import Client;"
                "c = Client();"
                "r = c.get('/healthz/', secure=True);"
                "print(r.status_code);"
                "print(r.content[:200].decode('utf-8', 'replace'))"
            )
            proc = subprocess.run(
                [sys.executable, "-c", probe],
                cwd=str(BASE_DIR),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            self.assertIn("200", proc.stdout.splitlines()[0])
