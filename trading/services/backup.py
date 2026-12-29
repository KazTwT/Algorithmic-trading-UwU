"""Nightly logical database backup and restore drill.

The production ledger is a managed PostgreSQL instance with no provider-side
backup on the free tier, so the daemon writes its own dump to the persistent
disk once a day and a drill proves the dump restores.

Format: Django's ``jsonl`` serializer, gzipped, one object per line.  It is
backend-neutral (the same file restores into SQLite or PostgreSQL), streams
without loading a table into memory, and needs no external binary such as
``pg_dump`` (which the Render image does not ship).

A ``.manifest.json`` sidecar records the sha256, byte size and per-table row
counts taken from the dump itself, so the drill compares the restored
database against the dump rather than against a live database that kept
moving while the dump ran.
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.utils import timezone

logger = logging.getLogger(__name__)

BACKUP_PREFIX = "backup-"
BACKUP_SUFFIX = ".jsonl.gz"
MANIFEST_SUFFIX = ".manifest.json"
PARTIAL_SUFFIX = ".partial.gz"
BACKUP_FORMAT = "jsonl"

DEFAULT_KEEP = 7
BACKUP_MAX_AGE_HOURS = 24
BACKUP_INTERVAL_SECONDS = 3600

# Tables ``migrate`` fills with rows that the dump also carries.  They are
# cleared before the restore so the dump's own rows (with their original
# primary keys) can be inserted.
_PREPOPULATED_TABLES = (
    "auth_permission",
    "django_content_type",
    "django_admin_log",
    "django_session",
)

_DRILL_ALIAS = "backup_drill"
_INSERT_BATCH = 5000


def backup_dir() -> Path:
    """Directory holding database backups (``BACKUP_DIR`` or ``DATA_DIR/backups``)."""

    configured = str(getattr(settings, "BACKUP_DIR", "") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.DATA_DIR) / "backups"


def _manifest_path(path: Path) -> Path:
    name = path.name
    if name.endswith(BACKUP_SUFFIX):
        name = name[: -len(BACKUP_SUFFIX)]
    return path.with_name(name + MANIFEST_SUFFIX)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _model_for_label(label: str):
    try:
        return apps.get_model(label)
    except (LookupError, ValueError):
        return None


def _iter_dump(path: Path) -> Iterator[Dict[str, Any]]:
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def _insert_sql(model) -> str:
    columns = [field.column for field in model._meta.local_concrete_fields]
    return 'INSERT INTO "%s" (%s) VALUES (%s)' % (
        model._meta.db_table,
        ", ".join('"%s"' % column for column in columns),
        ", ".join("?" for _ in columns),
    )


def count_dump(path: Path) -> Dict[str, int]:
    """Row count per table implied by a jsonl dump (models plus M2M through rows)."""

    counts: Dict[str, int] = {}
    for obj in _iter_dump(path):
        model = _model_for_label(obj.get("model", ""))
        if model is None:
            continue
        table = model._meta.db_table
        counts[table] = counts.get(table, 0) + 1
        fields = obj.get("fields") or {}
        for field in model._meta.local_many_to_many:
            values = fields.get(field.name) or []
            if not values:
                continue
            through = field.remote_field.through
            if not through._meta.auto_created:
                # An explicit through model is dumped as its own objects.
                continue
            through_table = through._meta.db_table
            counts[through_table] = counts.get(through_table, 0) + len(values)
    return counts


def table_counts(using: str = "default") -> Dict[str, int]:
    """Row count per concrete model table in a live database."""

    counts: Dict[str, int] = {}
    for model in apps.get_models():
        meta = model._meta
        if meta.proxy or not meta.managed:
            continue
        try:
            counts[meta.db_table] = model._base_manager.using(using).count()
        except Exception:  # noqa: BLE001 - a missing table must not abort the report
            continue
        for field in meta.local_many_to_many:
            through = field.remote_field.through
            if not through._meta.auto_created:
                continue
            try:
                counts[through._meta.db_table] = (
                    through._base_manager.using(using).count()
                )
            except Exception:  # noqa: BLE001
                continue
    return counts


def _unique_stamp(dest: Path, now) -> str:
    stamp = now.strftime("%Y%m%d-%H%M%S-%f")
    candidate = stamp
    suffix = 1
    while (dest / f"{BACKUP_PREFIX}{candidate}{BACKUP_SUFFIX}").exists():
        suffix += 1
        candidate = f"{stamp}-{suffix}"
    return candidate


def create_backup(
    dest_dir: Optional[Path] = None,
    keep: int = DEFAULT_KEEP,
    using: str = "default",
) -> Dict[str, Any]:
    """Write a gzipped JSONL dump plus manifest, then prune old backups."""

    dest = Path(dest_dir) if dest_dir else backup_dir()
    dest.mkdir(parents=True, exist_ok=True)
    now = timezone.now()
    stamp = _unique_stamp(dest, now)
    final = dest / f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}"
    partial = dest / f"{BACKUP_PREFIX}{stamp}{PARTIAL_SUFFIX}"

    try:
        call_command(
            "dumpdata",
            format=BACKUP_FORMAT,
            output=str(partial),
            database=using,
            verbosity=0,
        )
        os.replace(partial, final)
    except Exception:
        partial.unlink(missing_ok=True)
        raise

    counts = count_dump(final)
    manifest = {
        "created_at": now.isoformat(),
        "file": final.name,
        "bytes": final.stat().st_size,
        "sha256": _sha256(final),
        "vendor": connections[using].vendor,
        "format": f"{BACKUP_FORMAT}.gz",
        "objects": sum(counts.values()),
        "tables": counts,
    }
    manifest_path = _manifest_path(final)
    tmp_manifest = manifest_path.with_name(manifest_path.name + f".tmp-{os.getpid()}")
    tmp_manifest.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    os.replace(tmp_manifest, manifest_path)

    pruned = prune_backups(dest, keep)
    return {
        "path": str(final),
        "file": final.name,
        "manifest": str(manifest_path),
        "bytes": manifest["bytes"],
        "sha256": manifest["sha256"],
        "objects": manifest["objects"],
        "tables": len(counts),
        "pruned": pruned,
        "created_at": manifest["created_at"],
    }


def load_manifest(path: Path) -> Optional[Dict[str, Any]]:
    manifest_path = _manifest_path(Path(path))
    if not manifest_path.exists():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_backups(dest_dir: Optional[Path] = None) -> List[Path]:
    dest = Path(dest_dir) if dest_dir else backup_dir()
    if not dest.exists():
        return []
    return sorted(dest.glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}"))


def latest_backup(dest_dir: Optional[Path] = None) -> Optional[Path]:
    files = list_backups(dest_dir)
    return files[-1] if files else None


def prune_backups(dest_dir: Optional[Path] = None, keep: int = DEFAULT_KEEP) -> List[str]:
    """Delete all but the newest ``keep`` backups (and their manifests)."""

    files = list_backups(dest_dir)
    if keep <= 0:
        stale = files
    else:
        stale = files[:-keep] if len(files) > keep else []
    removed: List[str] = []
    for path in stale:
        path.unlink(missing_ok=True)
        _manifest_path(path).unlink(missing_ok=True)
        removed.append(path.name)
    return removed


def _create_scratch_schema(scratch_db: Path) -> None:
    """Build an empty schema in a scratch SQLite file via the real migrations."""

    config = copy.deepcopy(connections.databases["default"])
    config["ENGINE"] = "django.db.backends.sqlite3"
    config["NAME"] = str(scratch_db)
    config["OPTIONS"] = {"timeout": 30}
    config.pop("TEST", None)
    connections.databases[_DRILL_ALIAS] = config
    try:
        call_command(
            "migrate",
            database=_DRILL_ALIAS,
            verbosity=0,
            interactive=False,
        )
    finally:
        try:
            connections[_DRILL_ALIAS].close()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass
        try:
            del connections[_DRILL_ALIAS]
        except Exception:  # noqa: BLE001
            pass
        connections.databases.pop(_DRILL_ALIAS, None)


def _load_dump_into_sqlite(scratch_db: Path, path: Path) -> Dict[str, int]:
    """Insert every object of a jsonl dump into a migrated scratch SQLite file."""

    connection = sqlite3.connect(str(scratch_db))
    counts: Dict[str, int] = {}
    try:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        for table in _PREPOPULATED_TABLES:
            try:
                cursor.execute('DELETE FROM "%s"' % table)
            except sqlite3.OperationalError:
                pass
        connection.commit()

        pending: Dict[str, List[tuple]] = {}
        sql_for: Dict[str, str] = {}

        def flush() -> None:
            for table in list(pending):
                rows = pending.pop(table)
                if not rows:
                    continue
                cursor.executemany(sql_for[table], rows)
                counts[table] = counts.get(table, 0) + len(rows)

        for obj in _iter_dump(path):
            model = _model_for_label(obj.get("model", ""))
            if model is None:
                continue
            table = model._meta.db_table
            fields = obj.get("fields") or {}
            row = []
            for field in model._meta.local_concrete_fields:
                if field.primary_key:
                    row.append(obj.get("pk"))
                    continue
                value = fields.get(field.name)
                if isinstance(value, (dict, list)):
                    value = json.dumps(value)
                row.append(value)
            sql_for.setdefault(table, _insert_sql(model))
            pending.setdefault(table, []).append(tuple(row))

            for field in model._meta.local_many_to_many:
                values = fields.get(field.name) or []
                if not values:
                    continue
                through = field.remote_field.through
                if not through._meta.auto_created:
                    continue
                through_table = through._meta.db_table
                sql_for.setdefault(
                    through_table,
                    'INSERT INTO "%s" ("%s", "%s") VALUES (?, ?)'
                    % (
                        through_table,
                        field.m2m_column_name(),
                        field.m2m_reverse_name(),
                    ),
                )
                pending.setdefault(through_table, []).extend(
                    (obj.get("pk"), value) for value in values
                )

            if len(pending.get(table, ())) >= _INSERT_BATCH:
                flush()

        flush()
        connection.commit()
    finally:
        connection.close()
    return counts


def _integrity_check(scratch_db: Path) -> str:
    connection = sqlite3.connect(str(scratch_db))
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
        return str(row[0]) if row else "unknown"
    finally:
        connection.close()


def restore_drill(
    path: Optional[Path] = None,
    using: str = "default",
    keep_scratch: bool = False,
) -> Dict[str, Any]:
    """Restore a backup into a scratch SQLite database and verify its row counts."""

    started = time.monotonic()
    target = Path(path) if path else latest_backup()
    result: Dict[str, Any] = {
        "ok": False,
        "file": str(target) if target else None,
        "checked_at": timezone.now().isoformat(),
    }
    if target is None or not target.exists():
        result["error"] = "no backup file found"
        result["seconds"] = round(time.monotonic() - started, 2)
        return result

    result["bytes"] = target.stat().st_size
    manifest = load_manifest(target)
    if manifest and manifest.get("sha256"):
        actual = _sha256(target)
        if actual != manifest["sha256"]:
            result["error"] = "sha256 mismatch"
            result["expected_sha256"] = manifest["sha256"]
            result["actual_sha256"] = actual
            result["seconds"] = round(time.monotonic() - started, 2)
            return result

    expected = dict(manifest.get("tables") or {}) if manifest else {}
    if not expected:
        expected = count_dump(target)
    result["expected_objects"] = sum(expected.values())

    scratch_dir = Path(tempfile.mkdtemp(prefix="backup-drill-"))
    scratch_db = scratch_dir / "drill.sqlite3"
    try:
        _create_scratch_schema(scratch_db)
        restored = _load_dump_into_sqlite(scratch_db, target)
        integrity = _integrity_check(scratch_db)
    except Exception as exc:  # noqa: BLE001 - the drill reports, never raises
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["seconds"] = round(time.monotonic() - started, 2)
        return result
    finally:
        if keep_scratch:
            result["scratch"] = str(scratch_db)
        else:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    mismatches = []
    for table, count in sorted(expected.items()):
        got = restored.get(table, 0)
        if got != count:
            mismatches.append({"table": table, "expected": count, "restored": got})
    unexpected = sorted(
        table for table, count in restored.items() if count and table not in expected
    )

    live = table_counts(using)
    drift = {
        table: {"backup": count, "live": live.get(table, 0)}
        for table, count in sorted(expected.items())
        if live.get(table, 0) != count
    }

    result.update(
        {
            "ok": not mismatches and integrity == "ok",
            "integrity": integrity,
            "restored_objects": sum(restored.values()),
            "restored_tables": len(restored),
            "mismatches": mismatches,
            "unexpected_tables": unexpected,
            "drift": drift,
            "seconds": round(time.monotonic() - started, 2),
        }
    )
    return result


def backup_if_due(
    interval_hours: float = BACKUP_MAX_AGE_HOURS,
    dest_dir: Optional[Path] = None,
    keep: int = DEFAULT_KEEP,
) -> Dict[str, Any]:
    """Take a backup only when the newest one is older than ``interval_hours``."""

    dest = Path(dest_dir) if dest_dir else backup_dir()
    latest = latest_backup(dest)
    if latest is not None:
        age = time.time() - latest.stat().st_mtime
        if age < float(interval_hours) * 3600.0:
            return {
                "attempted": False,
                "reason": "fresh",
                "file": latest.name,
                "age_hours": round(age / 3600.0, 2),
            }
    try:
        result = create_backup(dest_dir=dest, keep=keep)
    except Exception as exc:  # noqa: BLE001 - must not kill the daemon
        logger.warning("[Backup] nightly backup failed: %s", exc)
        try:
            from trading.services.notification_service import get_notification_publisher
            get_notification_publisher().publish_alert(
                title="Nightly backup failed",
                message=f"The nightly database backup failed: {exc}",
                alert_type="DANGER",
                details={"dest_dir": str(dest)},
            )
        except Exception as alert_err:  # noqa: BLE001 - alert must not mask the backup error
            logger.debug("[Backup] failure alert note: %s", alert_err)
        return {"attempted": True, "error": str(exc)}
    return {"attempted": True, **result}


_BACKUP_THREAD: Optional[threading.Thread] = None
_BACKUP_STOP = threading.Event()
_BACKUP_STARTED_LOCK = threading.Lock()


def start_backup_thread(
    interval_seconds: float = BACKUP_INTERVAL_SECONDS,
) -> threading.Thread:
    """Background worker that writes a backup once a day."""

    global _BACKUP_THREAD
    with _BACKUP_STARTED_LOCK:
        if _BACKUP_THREAD is not None and _BACKUP_THREAD.is_alive():
            return _BACKUP_THREAD
        _BACKUP_STOP.clear()

        def _worker():
            while not _BACKUP_STOP.is_set():
                try:
                    backup_if_due()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[Backup] background note: %s", exc)
                if _BACKUP_STOP.wait(max(60.0, float(interval_seconds))):
                    break

        thread = threading.Thread(
            target=_worker, daemon=True, name="DatabaseBackupThread"
        )
        thread.start()
        _BACKUP_THREAD = thread
        logger.info("[Backup] Nightly backup worker started.")
        return thread


def stop_backup_thread(timeout: float = 2.0) -> None:
    global _BACKUP_THREAD
    with _BACKUP_STARTED_LOCK:
        _BACKUP_STOP.set()
        if _BACKUP_THREAD is not None and _BACKUP_THREAD.is_alive():
            _BACKUP_THREAD.join(timeout=timeout)
        _BACKUP_THREAD = None


__all__ = [
    "BACKUP_INTERVAL_SECONDS",
    "BACKUP_MAX_AGE_HOURS",
    "DEFAULT_KEEP",
    "backup_dir",
    "backup_if_due",
    "count_dump",
    "create_backup",
    "latest_backup",
    "list_backups",
    "load_manifest",
    "prune_backups",
    "restore_drill",
    "start_backup_thread",
    "stop_backup_thread",
    "table_counts",
]
