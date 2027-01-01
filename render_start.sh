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

# A configured DATABASE_URL is authoritative.  A transient DNS/DB outage must
# fail the deploy loudly, never silently switch the process to SQLite: two
# ledgers trading the same account is worse than a failed release.  Operators
# who really want SQLite set USE_SQLITE=1 explicitly.

# Persist SQLite, audit logs and data snapshots on the mounted Render disk so
# portfolios and the hash-chained audit trail survive redeploys.
if [ -d "/var/data" ]; then
    if [ -z "$SQLITE_PATH" ]; then
        export SQLITE_PATH="/var/data/db.sqlite3"
        echo "[Render Notice] Using persistent SQLite database at $SQLITE_PATH"
    fi
    export PERSISTENT_DATA_DIR="${PERSISTENT_DATA_DIR:-/var/data}"
    export AUDIT_LOG_DIR="${AUDIT_LOG_DIR:-/var/data/logs}"
    export DATA_DIR="${DATA_DIR:-/var/data/data}"
    mkdir -p "$AUDIT_LOG_DIR" "$DATA_DIR"
    echo "[Render Notice] Persisting audit/data under /var/data"
fi

echo "Running deployment checks..."
python manage.py check --deploy

echo "Applying database migrations..."
# `set -e` aborts the deploy if the configured database is unreachable; do not
# fall back to SQLite here (split-brain ledgers).
python manage.py migrate --noinput

# Render's free plan has no interactive shell.  Provision the first operator
# from environment variables (idempotent; does nothing when they are unset).
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
    echo "Ensuring the operator login from DJANGO_SUPERUSER_*..."
    python manage.py ensure_superuser
fi

# A rejected SnapTrade client id/secret (401 code 1076) makes every broker
# read, sync and revoke fail, so surface the verdict in the deploy log instead
# of waiting for a 2am autotrader cycle.  The command prints only a masked
# client id and the secret length; it never prints key material.  It must not
# block the boot.
echo "Verifying SnapTrade API credentials (masked)..."
python manage.py snaptrade_check 2>/dev/null || \
    echo "[Render Warning] SnapTrade credential check failed; the masked client id and verdict are in the line above."

echo "Checking and restoring connected portfolio state..."
# V10.1 was retired on 2026-12-25: the four-ETF rotation history is no longer
# seeded.  The V8 panel is refreshed by the daemon itself (refresh_v8_panel).
# Never hide a failure here: a bad restore alias must be visible in the deploy
# log.
if ! python manage.py shell -c "from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing; restore_connected_portfolio_if_missing()"; then
    echo "[Render Error] Portfolio restore failed; the daemon will refuse to plan until the state is repaired." >&2
fi

echo "Collecting static assets for WhiteNoise..."
python manage.py collectstatic --noinput

# 100% free Render 512MB: running a second always-on autotrader daemon in the
# same dyno as gunicorn causes memory pressure and health-check timeouts (502
# restart loop). Default to web-only. Enable only when you have enough memory,
# or (preferred free fix) run autotrader as scheduled one-shot ticks externally.
START_AUTOTRADER_DAEMON="${START_AUTOTRADER_DAEMON:-0}"
if [ "$START_AUTOTRADER_DAEMON" = "1" ]; then
    echo "Starting AutoTrader daemon in background (24/7 Rapid-Fire)..."
    mkdir -p logs
    # Rotate the daemon log once it exceeds 50 MB; keep the three newest archives.
    if [ -f logs/autotrader.log ] && [ "$(wc -c < logs/autotrader.log)" -gt 52428800 ]; then
        mv logs/autotrader.log "logs/autotrader.log.$(date +%Y%m%d%H%M%S)"
        ls -1t logs/autotrader.log.* 2>/dev/null | tail -n +4 | xargs -r rm -f
    fi
    # The daemon is its own OS process, never a thread inside gunicorn.  The loop
    # restarts it if it exits (a previous instance may still hold the singleton
    # lock during a deploy, in which case the child exits 1 and retries).
    (
        set +e
        while true; do
            env AUTOTRADER_STANDALONE=1 python manage.py run_autotrader --rapid-fire --interval 15 --standalone >> logs/autotrader.log 2>&1
            echo "[Render] autotrader exited ($?); restarting in 30s" >> logs/autotrader.log
            sleep 30
        done
    ) &
else
    echo "AutoTrader daemon disabled (START_AUTOTRADER_DAEMON=0). Web-only mode for 512MB stability."
fi

# Free-tier 512MB: keep memory stable (single worker, few threads, recycle).
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"
export WEB_CONCURRENCY="${WEB_CONCURRENCY:-1}"
echo "Binding Gunicorn web server to port ${PORT:-8000} (low-memory profile)..."
exec gunicorn momentum_trader.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 2 --timeout 120 --keep-alive 2 --max-requests 300 --max-requests-jitter 50
