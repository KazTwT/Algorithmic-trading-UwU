#!/usr/bin/env bash
set -e
echo "Starting Render deployment pipeline from Project-1..."

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Starting AutoTrader daemon in background (respects UI rapid-fire toggle)..."
python manage.py run_autotrader &

echo "Binding Gunicorn web server to port ${PORT:-8000}..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 2
