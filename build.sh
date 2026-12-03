#!/usr/bin/env bash
set -e
echo "Executing Render build script..."

# Clean stale bytecode and pycache from previous builds
find . -name "*.pyc" -delete 2>/dev/null || true
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

if [ -d "Project-1" ] && [ ! -e "project-1" ]; then
    ln -s Project-1 project-1
    echo "Created case-insensitive symlink: project-1 -> Project-1"
fi
if [ -d "project-1" ] && [ ! -e "Project-1" ]; then
    ln -s project-1 Project-1
    echo "Created case-insensitive symlink: Project-1 -> project-1"
fi

# The lock is the reproducible runtime set; requirements.txt is only the
# direct-dependency source used when regenerating it.
if [ -f requirements.lock ]; then
    pip install -r requirements.lock
else
    echo "[Build Warning] requirements.lock missing; falling back to unpinned direct dependencies."
    pip install -r requirements.txt
fi

# A pinned lock can still be internally inconsistent (or miss a transitive
# requirement); fail the deploy here instead of at the first import/request.
echo "Verifying the installed dependency set..."
python -m pip check

echo "Running Django deployment check..."
python manage.py check --deploy --fail-level WARNING

# A model change without its migration must block the deploy, not surface as a
# runtime error after release.
echo "Checking for missing migrations..."
python manage.py makemigrations --check --dry-run --noinput

echo "Running the documented release gate (canonical test suite)..."
# The build must never create/destroy a test database on the deployed
# DATABASE_URL: a managed Postgres role often lacks CREATEDB, which would fail
# the build for the wrong reason.  Force a throw-away local SQLite database.
USE_SQLITE=1 SQLITE_PATH="$PWD/build_test.sqlite3" python manage.py test trading portfolio -v 1 --shuffle=1729

echo "Collecting static assets for WhiteNoise..."
python manage.py collectstatic --noinput

# Render may run gunicorn directly instead of render_start.sh; try the
# env-driven operator bootstrap here too.  Non-fatal: a fresh database may not
# be migrated yet, in which case the start hook creates the account.
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
    echo "Ensuring the operator login from DJANGO_SUPERUSER_*..."
    python manage.py ensure_superuser || echo "[Build Warning] operator bootstrap failed; the start hook will retry."
fi
