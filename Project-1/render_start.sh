#!/usr/bin/env bash
set -e
echo "Starting Render deployment pipeline from project-1..."
python manage.py migrate --noinput
echo "Starting Rapid-Fire AutoTrader daemon in background..."
python manage.py run_autotrader --rapid-fire &
echo "Binding web server to port ${PORT:-8000}..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 2
