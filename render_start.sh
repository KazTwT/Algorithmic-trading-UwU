#!/usr/bin/env bash
set -e
echo "Starting Render deployment pipeline..."

# Clean any stale bytecode from previous builds to prevent circular importlib errors
find . -name "*.pyc" -delete 2>/dev/null || true
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Ensure case-insensitive directory compatibility on Linux
if [ -d "Project-1" ] && [ ! -e "project-1" ]; then
    ln -s Project-1 project-1
    echo "Linked project-1 -> Project-1"
fi
if [ -d "project-1" ] && [ ! -e "Project-1" ]; then
    ln -s project-1 Project-1
    echo "Linked Project-1 -> project-1"
fi

# Enter the django project directory
if [ -f "manage.py" ]; then
    echo "Running Django from repository root..."
elif [ -d "Project-1" ] && [ -f "Project-1/manage.py" ]; then
    cd Project-1
elif [ -d "project-1" ] && [ -f "project-1/manage.py" ]; then
    cd project-1
fi

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Checking and restoring connected portfolio state..."
python manage.py shell -c "from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing; restore_connected_portfolio_if_missing()" 2>/dev/null || true

echo "Collecting static assets for WhiteNoise..."
python manage.py collectstatic --noinput

echo "Starting AutoTrader daemon in background (respects UI rapid-fire toggle)..."
python manage.py run_autotrader &

echo "Binding Gunicorn web server to port ${PORT:-8000}..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 2
