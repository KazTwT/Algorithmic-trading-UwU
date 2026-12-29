"""Cross-browser E2E smoke for the Instrument v12 UI (E15).

Boots a throwaway SQLite copy of the app, seeds one staff operator per
browser engine, then drives the same flow in Chromium, Firefox, WebKit and
Microsoft Edge:

    login -> desk -> accounts -> signals -> universe -> how -> help ->
    digest -> settings -> activity

For every page it asserts: HTTP 200, no console error, no uncaught page
error, and no horizontal overflow at a 390 px phone viewport.

Requires the ``playwright`` package and its browsers::

    python -m playwright install chromium firefox webkit
    python tools/e2e_cross_browser.py

``--base-url`` skips the local server and points the run at an already
running instance (the seeded users are then not created, so pass
``--username`` / ``--password`` for an existing staff account).

Exit code 0 only when every browser passes every page.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent

PAGES = (
    "/",
    "/accounts/",
    "/signals/",
    "/universe/",
    "/how/",
    "/help/",
    "/digest/",
    "/settings/",
    "/activity/",
)

BROWSERS = ("chromium", "firefox", "webkit", "msedge")

PASSWORD = "e2e-pass-12345"

SEED_CODE = """
import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

from decimal import Decimal

from django.contrib.auth import get_user_model

from portfolio.models import Portfolio

User = get_user_model()
for name in ("chromium", "firefox", "webkit", "msedge"):
    User.objects.filter(username="e2e-" + name).delete()
    User.objects.create_user(
        username="e2e-" + name, password=%(password)r, is_staff=True
    )
if not Portfolio.objects.filter(name="E2E Book").exists():
    Portfolio.objects.create(
        name="E2E Book",
        initial_cash=Decimal("10000.00"),
        current_cash=Decimal("10000.00"),
        total_value=Decimal("10000.00"),
        is_active=True,
    )
print("seeded")
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(url: str, timeout: float = 90.0) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if response.status == 200:
                    return
                last = f"HTTP {response.status}"
        except (urllib.error.URLError, OSError) as exc:  # pragma: no cover
            last = str(exc)
        time.sleep(0.5)
    raise RuntimeError(f"server at {url} never became ready: {last}")


def boot_server(
    workdir: pathlib.Path, server_python: str
) -> tuple[subprocess.Popen, str, pathlib.Path]:
    """Migrate a temp SQLite DB, seed it, start runserver.  Returns (proc, url, log)."""
    db_path = workdir / "e15_e2e.sqlite3"
    env = os.environ.copy()
    env["USE_SQLITE"] = "1"
    env["SQLITE_PATH"] = str(db_path)
    env["PYTHONUNBUFFERED"] = "1"
    # Local HTTP run: the deploy-grade HTTPS redirect would 301 every request.
    env["SECURE_HTTPS"] = "0"

    subprocess.run(
        [server_python, "manage.py", "migrate", "--noinput"],
        cwd=REPO,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    subprocess.run(
        [server_python, "-c", SEED_CODE % {"password": PASSWORD}],
        cwd=REPO,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )

    port = free_port()
    log_path = workdir / "runserver.log"
    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [
            server_python,
            "manage.py",
            "runserver",
            f"127.0.0.1:{port}",
            "--noreload",
        ],
        cwd=REPO,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        wait_for(url + "/healthz/")
    except Exception:
        proc.terminate()
        raise
    return proc, url, log_path


def launch(pw, name: str):
    if name == "msedge":
        return pw.chromium.launch(channel="msedge")
    return getattr(pw, name).launch()


def run_browser(pw, name: str, base_url: str, username: str, password: str) -> dict:
    """Drive one browser through login + every page.  Returns a result dict."""
    result = {
        "browser": name,
        "ok": True,
        "pages": [],
        "console_errors": [],
        "page_errors": [],
        "login_ok": False,
        "error": None,
    }
    browser = launch(pw, name)
    try:
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on(
            "console",
            lambda msg: result["console_errors"].append(msg.text)
            if msg.type == "error"
            else None,
        )
        page.on("pageerror", lambda exc: result["page_errors"].append(str(exc)))

        response = page.goto(base_url + "/accounts/login/", wait_until="load")
        if response is None or response.status != 200:
            raise AssertionError(
                f"login page status {response.status if response else None}"
            )
        page.fill("#id_username", username)
        page.fill("#id_password", password)
        page.click("button[type=submit]")
        page.wait_for_load_state("load")
        page.wait_for_timeout(300)
        if "/accounts/login" in page.url:
            raise AssertionError(f"login did not redirect (still at {page.url})")
        result["login_ok"] = True

        for path in PAGES:
            entry = {"path": path, "status": None, "overflow": None, "title": ""}
            response = page.goto(base_url + path, wait_until="load")
            entry["status"] = response.status if response else None
            page.wait_for_timeout(250)
            entry["title"] = page.title()
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            entry["overflow"] = page.evaluate(
                "document.documentElement.scrollWidth"
            )
            page.set_viewport_size({"width": 1440, "height": 900})
            result["pages"].append(entry)
            if entry["status"] != 200:
                result["ok"] = False
            if entry["overflow"] and entry["overflow"] > 391:
                result["ok"] = False
        if result["console_errors"] or result["page_errors"]:
            result["ok"] = False
    except Exception as exc:  # pragma: no cover - failure path
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        browser.close()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--browsers",
        default=",".join(BROWSERS),
        help="comma-separated subset of: " + ", ".join(BROWSERS),
    )
    parser.add_argument("--base-url", default="", help="use a running server")
    parser.add_argument("--username", default="", help="staff user for --base-url")
    parser.add_argument("--password", default="", help="password for --base-url")
    parser.add_argument("--json", default="", help="write the result JSON here")
    parser.add_argument(
        "--server-python",
        default=sys.executable,
        help="interpreter that runs manage.py (default: this one)",
    )
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright is not installed: python -m pip install playwright")
        return 2

    names = [name.strip() for name in args.browsers.split(",") if name.strip()]
    unknown = [name for name in names if name not in BROWSERS]
    if unknown:
        print(f"unknown browser(s): {', '.join(unknown)}")
        return 2

    proc = None
    log_path = None
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="e15_e2e_"))
    try:
        if args.base_url:
            base_url = args.base_url.rstrip("/")
            if not args.username or not args.password:
                print("--base-url needs --username and --password")
                return 2
        else:
            proc, base_url, log_path = boot_server(workdir, args.server_python)

        results = []
        with sync_playwright() as pw:
            for name in names:
                username = args.username or f"e2e-{name}"
                password = args.password or PASSWORD
                results.append(run_browser(pw, name, base_url, username, password))

        for item in results:
            pages_ok = sum(
                1
                for page in item["pages"]
                if page["status"] == 200 and (page["overflow"] or 0) <= 391
            )
            print(
                f"{item['browser']:9} ok={item['ok']!s:5} "
                f"login={item['login_ok']!s:5} pages={pages_ok}/{len(item['pages'])} "
                f"console={len(item['console_errors'])} "
                f"pageerrors={len(item['page_errors'])}"
                + (f" error={item['error']}" if item["error"] else "")
            )
            for page in item["pages"]:
                if page["status"] != 200 or (page["overflow"] or 0) > 391:
                    print(
                        f"    {page['path']}: status={page['status']} "
                        f"scrollWidth={page['overflow']}"
                    )
            for text in item["console_errors"][:5]:
                print(f"    console: {text[:200]}")
            for text in item["page_errors"][:5]:
                print(f"    pageerror: {text[:200]}")

        payload = {"base_url": base_url, "results": results}
        if args.json:
            pathlib.Path(args.json).write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        return 0 if all(item["ok"] for item in results) else 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                proc.kill()
        if log_path is not None and log_path.exists():
            text = log_path.read_text(encoding="utf-8", errors="replace")
            if "Traceback" in text:
                print("--- runserver log tail ---")
                print("\n".join(text.splitlines()[-20:]))


if __name__ == "__main__":
    raise SystemExit(main())
