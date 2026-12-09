#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys
import threading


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

    # If running on Render (PORT is set) and run_autotrader was commanded without standalone flag:
    port = os.environ.get("PORT")
    is_standalone = bool(os.environ.get("AUTOTRADER_STANDALONE")) or ("--standalone" in sys.argv)
    if port and "run_autotrader" in sys.argv and not is_standalone:
        # Keep the autotrader argv before sys.argv is replaced for gunicorn.
        autotrader_argv = list(sys.argv)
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

        # Spawn autotrader in a daemon thread after warmup with a short startup buffer
        def run_autotrader_worker():
            import time
            time.sleep(2.5)
            # A zero-downtime deploy boots this instance while the previous one
            # still holds the autotrader singleton lock, so the first attempt
            # always loses the race.  Retry for a bounded window instead of
            # leaving the service with no daemon at all once the old instance
            # is torn down.
            for attempt in range(12):
                try:
                    execute_from_command_line(autotrader_argv)
                    return
                except SystemExit as exc:
                    code = getattr(exc, "code", 1)
                    if code in (0, None):
                        return
                    if attempt == 11:
                        print(
                            "[AutoTrader Daemon Error] singleton lock was never "
                            "released by the previous instance."
                        )
                        return
                    print(
                        "[AutoTrader Daemon] previous instance still holds the "
                        f"singleton lock; retry {attempt + 1}/11 in 10s."
                    )
                    time.sleep(10)
                except Exception as e:
                    print(f"[AutoTrader Daemon Error] {e}")
                    return

        t = threading.Thread(target=run_autotrader_worker, daemon=True, name="RenderAutoTraderWorker")
        t.start()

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
