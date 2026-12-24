"""Idempotent writers for the loop result files.

The scheduled workflows commit ``results/`` back to main.  Every payload carries
a ``generated_utc`` stamp and every leaderboard is append-only, so a run that
reproduces the same numbers still produced a diff and a commit: insider-lab and
strategy-sweep each pushed a fresh commit every few hours saying exactly what
the previous one said.

Two guards fix that:

``append_leaderboard``
    only appends rows whose payload is new, comparing every column except
    ``generated_utc``.  A repeat run of the same sweep adds nothing.

``drop_timestamp_only`` (CLI)
    restores any staged result file whose diff is nothing but ``generated_utc``
    lines, so the commit step has nothing to commit.  This catches the JSON
    payloads, which are rewritten whole on every run.

Usage from a workflow commit step::

    git add results
    python tools/loop/result_io.py --drop-timestamp-only results
    git commit -m "..." || echo "no changes"
"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
from pathlib import Path

VOLATILE_COLUMNS = ("generated_utc",)

# `  "generated_utc": "2026-12-24T01:21:47Z",` - the only line a repeat run may
# change in a result payload.
_TIMESTAMP_LINE = re.compile(r'^\s*"generated_utc"\s*:\s*"[^"]*"\s*,?\s*$')


def _norm(value):
    """Stable comparison key for one cell, tolerant of CSV round-tripping."""
    if value is None:
        return ""
    if isinstance(value, float):
        return "" if math.isnan(value) else f"{value:.10g}"
    return str(value)


def _row_key(row, columns):
    return tuple(_norm(row.get(column)) for column in columns)


def append_leaderboard(path, frame, *, volatile=VOLATILE_COLUMNS):
    """Append only the rows of ``frame`` the leaderboard does not hold yet.

    Rows are compared on every column except ``volatile``, so a repeat run of
    the same sweep adds nothing.  Returns the number of rows appended.
    """
    import pandas as pd

    path = Path(path)
    columns = [column for column in frame.columns if column not in volatile]
    existed = path.exists()
    existing = None
    if existed:
        try:
            existing = pd.read_csv(path)
        except Exception:  # unreadable or empty file - treat as no history
            existing = None

    if existing is not None and list(existing.columns) == list(frame.columns):
        seen = {_row_key(row, columns) for row in existing.to_dict("records")}
        fresh = [row for row in frame.to_dict("records") if _row_key(row, columns) not in seen]
        mode, header = "a", False
    elif existing is not None:
        # The schema moved on; the old rows cannot be compared, so rewrite the
        # file rather than appending mismatched columns to it.
        fresh = frame.to_dict("records")
        mode, header = "w", True
    else:
        fresh = frame.to_dict("records")
        # An unreadable file is rewritten; a missing one is created.
        mode, header = ("w" if existed else "a"), True

    if not fresh:
        return 0
    out = pd.DataFrame(fresh, columns=list(frame.columns))
    out.to_csv(path, mode=mode, header=header, index=False)
    return len(out)


def dedupe_leaderboard(path, *, volatile=VOLATILE_COLUMNS):
    """Drop rows whose payload repeats an earlier row, keeping the first.

    Repairs the files the old append-every-run code bloated.  Returns the number
    of rows dropped.
    """
    import pandas as pd

    path = Path(path)
    frame = pd.read_csv(path)
    columns = [column for column in frame.columns if column not in volatile]
    seen, keep = set(), []
    for index, row in enumerate(frame.to_dict("records")):
        key = _row_key(row, columns)
        if key in seen:
            continue
        seen.add(key)
        keep.append(index)
    if len(keep) == len(frame):
        return 0
    frame.iloc[keep].to_csv(path, index=False)
    return len(frame) - len(keep)


def _git(*args):
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    ).stdout


def _staged(paths):
    out = _git("diff", "--cached", "--name-only", "--", *paths)
    return [line.strip() for line in out.splitlines() if line.strip()]


def _in_head(path):
    return (
        subprocess.run(
            ["git", "cat-file", "-e", f"HEAD:{path}"], capture_output=True, check=False
        ).returncode
        == 0
    )


def _diff_is_timestamp_only(path):
    diff = _git("diff", "--cached", "-U0", "--", path)
    changed = [
        line[1:]
        for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    return bool(changed) and all(_TIMESTAMP_LINE.match(line) for line in changed)


def drop_timestamp_only(paths):
    """Restore staged result files whose only change is a ``generated_utc`` line."""
    restored = []
    for path in _staged(paths):
        if not _in_head(path):
            continue
        if _diff_is_timestamp_only(path):
            subprocess.run(["git", "checkout", "HEAD", "--", path], check=True)
            restored.append(path)
    return restored


def main(argv=None):
    parser = argparse.ArgumentParser(description="Idempotent loop result writers.")
    parser.add_argument("paths", nargs="*", help="paths to inspect, e.g. results")
    parser.add_argument(
        "--drop-timestamp-only",
        action="store_true",
        help="restore staged files whose only change is a generated_utc line",
    )
    parser.add_argument(
        "--dedupe",
        action="append",
        default=[],
        metavar="CSV",
        help="drop repeated payload rows from a leaderboard, keeping the first",
    )
    args = parser.parse_args(argv)
    for path in args.dedupe:
        dropped = dedupe_leaderboard(path)
        print(f"[result-io] {path}: dropped {dropped} repeated row(s)")
    if args.drop_timestamp_only:
        if not args.paths:
            parser.error("--drop-timestamp-only needs at least one path")
        restored = drop_timestamp_only(args.paths)
        for path in restored:
            print(f"[result-io] dropped timestamp-only change: {path}")
        if restored:
            print(f"[result-io] {len(restored)} file(s) restored; nothing to commit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
