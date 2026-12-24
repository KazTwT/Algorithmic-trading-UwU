"""Keep the staged research CSV panel current.

``data/stage_a/*.csv`` is the V8 price panel and ``data/tsmom/*.csv`` its four
cap/regime references.  Both are a snapshot cut on 2025-12-30: the live book
reads ``PriceData`` (kept current by ``trading.services.v8_panel``) while every
research backtest reads these files, and nothing refreshed them.

This service appends the missing tail to each CSV from Yahoo, on the file's own
adjusted scale.  The splice is the one ``v8_panel`` uses: Yahoo re-bases its
adjusted prices for every dividend, so the tail is rescaled until the last date
both series share matches the stored close exactly, and only the bars after it
are kept.

Two stage_a layouts exist and both are preserved byte-for-byte:

* ``date,open,high,low,close,volume`` with a US/Eastern midnight stamp
  (``2025-12-30 00:00:00-05:00``), CRLF line endings and full float repr;
* ``date,open,high,low,close,volume,adjclose`` with a plain date, LF endings
  and six-decimal floats.

``data/tsmom`` is close-only: ``date,close`` with an unnamed index column.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from django.conf import settings as django_settings

from trading.services.market_calendar import expected_decision_session
from trading.services.v8_panel import fetch_adjusted, splice

logger = logging.getLogger(__name__)

EASTERN = ZoneInfo("America/New_York")

#: How far back to re-fetch.  The splice needs at least one shared session to
#: measure the scale ratio, and a weekend or a holiday can eat several days.
LOOKBACK_DAYS = 10

#: How many trailing rows to read as splice anchors.
ANCHOR_ROWS = 15

#: Directories under ``DATA_DIR`` that hold the research panel.
PANEL_DIRS = ("stage_a", "tsmom")

#: A failed fetch must not turn every cycle into another 600-request burst.
REFRESH_COOLDOWN_SECONDS = 600.0
#: How often the background worker checks whether the panel is stale.
REFRESH_INTERVAL_SECONDS = 900.0

#: A stale post-delisting print carries under this share of the last real
#: session's volume (ALXN 2021-07-27 is 0.37%, SBNY's live flat OTC session is
#: 17.9x).  Same rule as ``tools/loop/clean_panel.py``.
STALE_VOL_FRAC = 0.01

_TZ_SUFFIX = re.compile(r"[+-]\d{2}:\d{2}$")
_SIX_DECIMALS = re.compile(r"-?\d+\.\d{6}$")

Bar = Tuple[date, float, float, float, float, float, str, Optional[int]]


@dataclass(frozen=True)
class Layout:
    """How one CSV writes its rows."""

    columns: Tuple[str, ...]
    tz_stamped: bool
    newline: str
    six_decimals: bool


def _detect_layout(path: str) -> Layout:
    """Read the header and first row to learn the file's exact shape."""

    with open(path, "rb") as fh:
        raw_header = fh.readline()
        raw_first = fh.readline()
    header = raw_header.decode("utf-8").rstrip("\r\n")
    first = raw_first.decode("utf-8").rstrip("\r\n")
    columns = tuple(header.split(","))
    fields = first.split(",")
    stamp = fields[0] if fields else ""
    tz_stamped = bool(_TZ_SUFFIX.search(stamp))
    newline = "\r\n" if raw_first.endswith(b"\r\n") else "\n"
    six_decimals = len(fields) > 1 and bool(_SIX_DECIMALS.match(fields[1]))
    return Layout(columns, tz_stamped, newline, six_decimals)


def _close_index(layout: Layout) -> int:
    return layout.columns.index("close")


def _read_anchors(
    path: str, layout: Layout, limit: int = ANCHOR_ROWS
) -> List[Tuple[date, float]]:
    """The last ``limit`` (date, close) rows of one CSV, oldest first."""

    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 8192))
        chunk = fh.read().decode("utf-8", "replace")
    lines = [line for line in chunk.splitlines() if line.strip()]
    index = _close_index(layout)
    out: List[Tuple[date, float]] = []
    for line in lines[-limit:]:
        fields = line.split(",")
        if len(fields) <= index:
            continue
        try:
            day = date.fromisoformat(fields[0][:10])
            close = float(fields[index])
        except ValueError:
            continue
        if close > 0:
            out.append((day, close))
    return out


def _stamp(day: date, layout: Layout) -> str:
    if not layout.tz_stamped:
        return day.isoformat()
    offset = datetime(day.year, day.month, day.day, tzinfo=EASTERN).strftime("%z")
    return f"{day.isoformat()} 00:00:00{offset[:3]}:{offset[3:]}"


def _num(value: float, layout: Layout) -> str:
    if layout.six_decimals:
        return f"{value:.6f}"
    return repr(float(value))


def _format_row(
    layout: Layout,
    day: date,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: float,
) -> str:
    """One CSV line in the file's own layout (``adjclose`` mirrors ``close``)."""

    values = {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "adjclose": close,
    }
    fields = [_stamp(day, layout)]
    for name in layout.columns[1:]:
        if name == "volume":
            fields.append(str(int(round(volume))))
        elif name in values:
            fields.append(_num(values[name], layout))
        else:
            raise ValueError(f"unknown column {name!r}")
    return ",".join(fields)


def _append_rows(path: str, layout: Layout, rows: List[str]) -> None:
    """Append ``rows`` in the file's own line ending, adding a separator if needed."""

    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 1))
        last_byte = fh.read(1)
    prefix = "" if last_byte in (b"\n", b"") else layout.newline
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(prefix + layout.newline.join(rows) + layout.newline)


def _drop_stale_tail(path: str, layout: Layout) -> int:
    """Drop a trailing run of flat post-delisting prints; returns rows removed.

    A delisted name can end its series with flat prints at the deal price
    (``open == high == low == close``) carrying a sliver of the last real
    session's volume.  Yahoo keeps serving them, so a refresh would append
    them again; trimming the tail here keeps the panel clean on disk.
    """

    if not {"open", "high", "low", "close", "volume"} <= set(layout.columns):
        return 0
    with open(path, "r", encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines()
    if len(lines) < 3:
        return 0
    cols = [layout.columns.index(name)
            for name in ("open", "high", "low", "close", "volume")]
    bars: List[Tuple[float, float, float, float, float]] = []
    for line in lines[1:]:
        fields = line.split(",")
        try:
            bars.append(tuple(float(fields[i]) for i in cols))  # type: ignore[arg-type]
        except (IndexError, ValueError):
            return 0
    real = [i for i, (_o, h, l, _c, _v) in enumerate(bars) if h > l]
    if not real:
        return 0
    last = real[-1]
    tail = bars[last + 1:]
    if not tail:
        return 0
    if any(not (o == h == l == c) for o, h, l, c, _v in tail):
        return 0
    ref = bars[last][4]
    if ref <= 0 or max(v for *_rest, v in tail) >= ref * STALE_VOL_FRAC:
        return 0
    keep = lines[: last + 2]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(layout.newline.join(keep) + layout.newline)
    return len(tail)


def refresh_csv(
    path: str,
    *,
    fetcher: Callable[[str, date, date], List[Any]],
    expected: date,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Append the missing tail to one CSV; returns a per-file report."""

    ticker = os.path.basename(path)[:-4]
    layout = _detect_layout(path)
    if not dry_run:
        _drop_stale_tail(path, layout)
    anchors = _read_anchors(path, layout)
    if not anchors:
        return {"ticker": ticker, "status": "empty"}
    last_day = anchors[-1][0]
    if last_day >= expected:
        return {"ticker": ticker, "status": "current", "last": last_day.isoformat()}
    if dry_run:
        return {"ticker": ticker, "status": "stale", "last": last_day.isoformat()}

    since = last_day - timedelta(days=LOOKBACK_DAYS)
    try:
        bars = fetcher(ticker, since, expected)
    except Exception as exc:  # noqa: BLE001 - one ticker must not kill the run
        logger.warning("[ResearchPanel] %s fetch failed: %s", ticker, exc)
        return {"ticker": ticker, "status": "failed", "error": str(exc)[:200]}

    new_rows, ratio = splice(dict(anchors), bars)
    if not new_rows:
        return {"ticker": ticker, "status": "no_anchor", "last": last_day.isoformat()}

    lines = [_format_row(layout, *row[:6]) for row in new_rows]
    _append_rows(path, layout, lines)
    dropped = _drop_stale_tail(path, layout)
    if dropped >= len(lines):
        return {"ticker": ticker, "status": "current",
                "last": last_day.isoformat(), "dropped_stale": dropped}
    return {
        "ticker": ticker,
        "status": "updated",
        "last": last_day.isoformat(),
        "through": new_rows[-1][0].isoformat(),
        "appended": len(lines) - dropped,
        "dropped_stale": dropped,
        "ratio": ratio,
    }


def panel_root(root: Optional[str] = None) -> str:
    return root or str(django_settings.DATA_DIR)


def panel_files(
    root: str,
    dirs: Sequence[str] = PANEL_DIRS,
    tickers: Optional[Sequence[str]] = None,
) -> List[str]:
    """Every CSV in the panel directories, optionally filtered to ``tickers``."""

    wanted = {t.upper() for t in tickers} if tickers else None
    out: List[str] = []
    for name in dirs:
        directory = os.path.join(root, name)
        if not os.path.isdir(directory):
            continue
        for filename in sorted(os.listdir(directory)):
            if not filename.endswith(".csv"):
                continue
            if wanted is not None and filename[:-4].upper() not in wanted:
                continue
            out.append(os.path.join(directory, filename))
    return out


def refresh_research_panel(
    *,
    root: Optional[str] = None,
    dirs: Sequence[str] = PANEL_DIRS,
    tickers: Optional[Sequence[str]] = None,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
    expected: Optional[date] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Bring every research CSV up to ``expected`` (default: last NYSE session)."""

    expected = expected or expected_decision_session()
    root = panel_root(root)
    files = panel_files(root, dirs, tickers)
    fetcher = fetcher or fetch_adjusted

    counts: Dict[str, int] = {
        "current": 0,
        "stale": 0,
        "updated": 0,
        "failed": 0,
        "no_anchor": 0,
        "empty": 0,
    }
    appended = 0
    failed: List[str] = []
    for path in files:
        result = refresh_csv(
            path, fetcher=fetcher, expected=expected, dry_run=dry_run
        )
        status = result["status"]
        counts[status] = counts.get(status, 0) + 1
        appended += result.get("appended", 0)
        if status == "failed":
            failed.append(result["ticker"])

    return {
        "expected": expected.isoformat(),
        "root": root,
        "files": len(files),
        "stale": counts["stale"],
        "updated": counts["updated"],
        "appended": appended,
        "current": counts["current"],
        "failed": failed,
        "no_anchor": counts["no_anchor"],
        "empty": counts["empty"],
        "dry_run": dry_run,
    }


def _last_date(path: str) -> Optional[date]:
    """The newest date in one CSV (reads only the tail of the file)."""

    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 4096))
        chunk = fh.read().decode("utf-8", "replace")
    for line in reversed(chunk.splitlines()):
        if not line.strip():
            continue
        try:
            return date.fromisoformat(line.split(",", 1)[0][:10])
        except ValueError:
            continue
    return None


def panel_last_session(
    root: Optional[str] = None, dirs: Sequence[str] = PANEL_DIRS
) -> Optional[date]:
    """Newest session date across the research CSVs (``None`` when there are none)."""

    newest: Optional[date] = None
    for path in panel_files(panel_root(root), dirs):
        day = _last_date(path)
        if day is not None and (newest is None or day > newest):
            newest = day
    return newest


def panel_is_stale(
    root: Optional[str] = None,
    dirs: Sequence[str] = PANEL_DIRS,
    expected: Optional[date] = None,
) -> bool:
    """True when the panel exists and its newest session is behind ``expected``.

    A deployment without the CSVs (the live container) has nothing to refresh,
    so an empty panel is not stale.
    """

    expected = expected or expected_decision_session()
    last = panel_last_session(root, dirs)
    return last is not None and last < expected


_REFRESH_LOCK = threading.Lock()
_REFRESH_THREAD: Optional[threading.Thread] = None
_REFRESH_STOP = threading.Event()
_REFRESH_STARTED_LOCK = threading.Lock()
_LAST_REFRESH_ATTEMPT: Optional[float] = None
_LAST_REFRESH_RESULT: Optional[Dict[str, Any]] = None


def refresh_research_panel_if_stale(
    *,
    root: Optional[str] = None,
    dirs: Sequence[str] = PANEL_DIRS,
    fetcher: Optional[Callable[[str, date, date], List[Any]]] = None,
    cooldown_seconds: float = REFRESH_COOLDOWN_SECONDS,
    expected: Optional[date] = None,
) -> Dict[str, Any]:
    """Refresh the panel only when its newest session is behind ``expected``."""

    global _LAST_REFRESH_ATTEMPT, _LAST_REFRESH_RESULT
    expected = expected or expected_decision_session()
    if not panel_is_stale(root=root, dirs=dirs, expected=expected):
        return {
            "attempted": False,
            "reason": "up_to_date",
            "expected": expected.isoformat(),
        }

    now = time.monotonic()
    with _REFRESH_LOCK:
        if (
            _LAST_REFRESH_ATTEMPT is not None
            and now - _LAST_REFRESH_ATTEMPT < cooldown_seconds
        ):
            return {
                "attempted": False,
                "reason": "cooldown",
                "expected": expected.isoformat(),
            }
        _LAST_REFRESH_ATTEMPT = now
        try:
            result = {
                "attempted": True,
                **refresh_research_panel(
                    root=root, dirs=dirs, fetcher=fetcher, expected=expected
                ),
            }
        except Exception as exc:  # noqa: BLE001 - must not kill a cycle
            logger.warning("[ResearchPanel] refresh failed: %s", exc)
            result = {
                "attempted": True,
                "expected": expected.isoformat(),
                "error": str(exc),
            }
        _LAST_REFRESH_RESULT = result
        return result


def start_research_panel_refresh_thread(
    interval_seconds: float = REFRESH_INTERVAL_SECONDS,
) -> threading.Thread:
    """Background worker that keeps the research CSV panel current each session."""

    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            return _REFRESH_THREAD
        _REFRESH_STOP.clear()

        def _worker():
            while not _REFRESH_STOP.is_set():
                try:
                    refresh_research_panel_if_stale()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[ResearchPanel] background refresh note: %s", exc)
                if _REFRESH_STOP.wait(max(60.0, float(interval_seconds))):
                    break

        thread = threading.Thread(
            target=_worker, daemon=True, name="ResearchPanelRefreshThread"
        )
        thread.start()
        _REFRESH_THREAD = thread
        logger.info("[ResearchPanel] Daily refresh worker started.")
        return thread


def stop_research_panel_refresh_thread(timeout: float = 2.0) -> None:
    global _REFRESH_THREAD
    with _REFRESH_STARTED_LOCK:
        _REFRESH_STOP.set()
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            _REFRESH_THREAD.join(timeout=timeout)
        _REFRESH_THREAD = None


__all__ = [
    "ANCHOR_ROWS",
    "LOOKBACK_DAYS",
    "PANEL_DIRS",
    "REFRESH_COOLDOWN_SECONDS",
    "REFRESH_INTERVAL_SECONDS",
    "Layout",
    "panel_files",
    "panel_is_stale",
    "panel_last_session",
    "panel_root",
    "refresh_csv",
    "refresh_research_panel",
    "refresh_research_panel_if_stale",
    "start_research_panel_refresh_thread",
    "stop_research_panel_refresh_thread",
]
