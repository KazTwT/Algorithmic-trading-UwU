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

    # If running on Render (PORT is set) and run_autotrader was commanded:
    port = os.environ.get("PORT")
    if port and "run_autotrader" in sys.argv:
        print(f"[Render Production] PORT={port} detected. Launching AutoTrader daemon + web server...")
        import django
        django.setup()
        
        # Run migrations first
        try:
            execute_from_command_line(["manage.py", "migrate", "--noinput"])
        except Exception as e:
            print(f"[Render Migration Warning] {e}")

        # Spawn autotrader in a daemon thread so it runs continuously in the background
        def run_autotrader_worker():
            try:
                execute_from_command_line(sys.argv)
            except Exception as e:
                print(f"[AutoTrader Daemon Error] {e}")

        t = threading.Thread(target=run_autotrader_worker, daemon=True)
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
