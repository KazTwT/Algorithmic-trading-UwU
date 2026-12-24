#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import subprocess
import sys
import threading
import time


def _daemon_argv():
    """argv for the autotrader child: the same command, forced standalone.

    ``-u`` keeps the child's stdout unbuffered.  Render captures the container's
    stdout through a pipe, so a block-buffered child prints nothing until 8 KB
    accumulate -- the daemon ran for hours with no log line at all.  The web
    process only looked fine because gunicorn's access log flushes the shared
    ``sys.stdout`` on every request.
    """
    argv = list(sys.argv)
    if "--standalone" not in argv:
        argv.append("--standalone")
    return [sys.executable, "-u", os.path.abspath(argv[0]), *argv[1:]]


def _supervise_autotrader(argv):
    """Run the autotrader as its own OS process and restart it if it exits.

    The web process must never execute trading cycles itself: a daemon crash
    used to take gunicorn down with it, and a gunicorn restart killed the
    daemon.  The child holds the OS single-instance lock; while a previous
    instance still owns it the child exits 1 and this loop retries until the
    lock is released.
    """
    env = dict(os.environ)
    env["AUTOTRADER_STANDALONE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    while True:
        proc = subprocess.Popen(argv, env=env)
        code = proc.wait()
        if code == 0:
            print("[AutoTrader Daemon] exited cleanly; supervisor stopping.")
            return
        print(f"[AutoTrader Daemon] exited with code {code}; restarting in 10s.")
        time.sleep(10)


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc

    # Render web start: PORT is set and run_autotrader was commanded without
    # --standalone.  Serve HTTP with gunicorn and run the daemon as a separate
    # OS process (see _supervise_autotrader).
    port = os.environ.get("PORT")
    is_standalone = bool(os.environ.get("AUTOTRADER_STANDALONE")) or ("--standalone" in sys.argv)
    if port and "run_autotrader" in sys.argv and not is_standalone:
        print(f"[Render Production] PORT={port} detected. Synchronously pre-warming application...")
        import django
        django.setup()

        # Synchronously pre-warm WSGI app & template loaders on main thread to prevent circular importlib race condition
        try:
            import importlib
            import importlib.readers
            import importlib.resources
            from importlib.readers import FileReader
        except Exception:
            pass

        try:
            from momentum_trader.wsgi import application
            from django.template.loader import get_template
            get_template("trading/base.html")
            get_template("trading/dashboard.html")
        except Exception as warmup_err:
            print(f"[Render Warmup Warning] {warmup_err}")

        # Run migrations cleanly
        try:
            execute_from_command_line(["manage.py", "migrate", "--noinput"])
        except Exception as e:
            print(f"[Render Migration Warning] {e}")

        # Provision the first operator from DJANGO_SUPERUSER_* (idempotent).
        try:
            execute_from_command_line(["manage.py", "ensure_superuser"])
        except Exception as e:
            print(f"[Render Operator Warning] {e}")

        # Surface a rejected SnapTrade key pair in the deploy log.  Every
        # broker read, position sync and authorization revoke answers
        # 401 code 1076 until both values are refreshed, and the autotrader
        # then refuses to trade.  The command prints only a masked client id.
        try:
            execute_from_command_line(["manage.py", "snaptrade_check"])
        except SystemExit:
            print(
                "[Render SnapTrade Warning] credential check failed; see the "
                "masked client id and verdict above."
            )
        except Exception as e:
            print(f"[Render SnapTrade Warning] {e}")

        # Render's build command does not collect static; collect once if the
        # manifest directory is missing, otherwise ManifestStaticFilesStorage
        # turns every dashboard template into a 500.
        try:
            from pathlib import Path
            if not Path("staticfiles").is_dir():
                print("[Render Production] Collecting static assets...")
                execute_from_command_line(["manage.py", "collectstatic", "--noinput"])
        except Exception as e:
            print(f"[Render Static Warning] {e}")

        # Run the autotrader as a separate OS process (never a thread inside
        # the web process) and keep it alive with a supervisor thread.
        threading.Thread(
            target=_supervise_autotrader,
            args=(_daemon_argv(),),
            daemon=True,
            name="RenderAutoTraderSupervisor",
        ).start()

        # Bind web server to $PORT so Render port scan succeeds and UI is live!
        print(f"[Render Production] Binding web server to 0.0.0.0:{port}...")
        try:
            from gunicorn.app.wsgiapp import run
            sys.argv = ["gunicorn", "momentum_trader.wsgi:application", f"--bind=0.0.0.0:{port}", "--workers=1", "--threads=2"]
            run()
        except ImportError:
            execute_from_command_line(["manage.py", "runserver", f"0.0.0.0:{port}", "--noreload"])
        return

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
