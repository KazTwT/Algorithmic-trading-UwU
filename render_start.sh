#!/usr/bin/env bash
set -e
echo "Starting Render deployment pipeline..."

# Clean any stale bytecode from previous builds to prevent circular importlib errors
find . -name "*.pyc" -delete 2>/dev/null || true
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Verify manage.py exists in root
if [ ! -f "manage.py" ]; then
    echo "Error: manage.py not found in working directory $(pwd)!"
    exit 1
fi
echo "Running Django from repository root..."

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Checking and restoring connected portfolio state..."
python manage.py shell -c "from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing; restore_connected_portfolio_if_missing()" 2>/dev/null || true

echo "Collecting static assets for WhiteNoise..."
python manage.py collectstatic --noinput

echo "Starting AutoTrader daemon in background (respects UI rapid-fire toggle)..."
AUTOTRADER_STANDALONE=1 python manage.py run_autotrader --rapid-fire --standalone &

echo "Binding Gunicorn web server to port ${PORT:-8000} with high concurrency..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 --timeout 60 --keep-alive 5
