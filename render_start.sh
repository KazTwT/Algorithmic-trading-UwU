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

# If DATABASE_URL is set, test if host is resolvable; if not, force USE_SQLITE=1 globally for all processes
if [ -n "$DATABASE_URL" ]; then
    if ! python -c "import urllib.parse, socket, os; u=urllib.parse.urlparse(os.environ['DATABASE_URL']); socket.gethostbyname(u.hostname or 'localhost')" 2>/dev/null; then
        echo "[Render Notice] Remote SQL database host is unresolvable or closed by Render. Forcing USE_SQLITE=1 for all processes."
        export USE_SQLITE=1
    fi
fi

# Persist SQLite on the mounted Render disk so portfolios survive redeploys
if [ -z "$SQLITE_PATH" ] && [ -d "/var/data" ]; then
    export SQLITE_PATH="/var/data/db.sqlite3"
    echo "[Render Notice] Using persistent SQLite database at $SQLITE_PATH"
fi

echo "Applying database migrations..."
if ! python manage.py migrate --noinput; then
    echo "[Render Warning] Migration failed against primary database (SQL limit reached or Render closed database). Falling back to SQLite..."
    export USE_SQLITE=1
    python manage.py migrate --noinput
fi

echo "Checking and restoring connected portfolio state..."
python manage.py shell -c "from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing; restore_connected_portfolio_if_missing(); from trading.models import Stock; from trading.services.momentum_calculator import get_momentum_calculator; get_momentum_calculator().update_stock_universe() if not Stock.objects.exists() else None" 2>/dev/null || true

echo "Collecting static assets for WhiteNoise..."
python manage.py collectstatic --noinput

echo "Starting AutoTrader daemon in background (24/7 Rapid-Fire & Strategy V7 Titan)..."
mkdir -p logs
nohup env AUTOTRADER_STANDALONE=1 python manage.py run_autotrader --rapid-fire --interval 5 --ignore-market-hours --standalone > logs/autotrader.log 2>&1 &

echo "Binding Gunicorn web server to port ${PORT:-8000} with high concurrency..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 --timeout 60 --keep-alive 5
