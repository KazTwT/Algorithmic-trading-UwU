"""Deterministic runner for V19 VOLCLOCK (intraday volume-clock book).

The engine needs 1-minute regular-session bars (09:30-16:00 ET) per ticker.
No minute history is committed to the repo: the 17-ETF and 69-stock snapshots
are daily O/C/V only.  Point the runner at a bounded IEX minute store::

    python tools/v19_volclock.py --data /tmp/v19_minute --arms --json

CSV schema per ticker (``<TICKER>.csv``)::

    date,minute,open,high,low,close,volume

``minute`` is minutes from midnight ET (570 == 09:30).  A ``time`` column
(``HH:MM``) is also accepted.  If the store is absent or thin the runner exits
non-zero with an explicit DATA BLOCKER rather than fabricating bars.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_volclock import (  # noqa: E402
    MinuteBar,
    VolclockConfig,
    run_volclock,
)

DEFAULT_DATA = Path("/tmp/v19_minute")
MIN_SESSIONS = 120


def _minute_from_row(row: dict) -> int:
    if row.get("minute"):
        return int(float(row["minute"]))
    t = row.get("time", "").strip()
    hh, mm = t.split(":")[:2]
    return int(hh) * 60 + int(mm)


def _load_ticker(path: Path) -> list[MinuteBar]:
    out: list[MinuteBar] = []
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                d = datetime.strptime(row["date"][:10], "%Y-%m-%d").date()
                out.append(MinuteBar(
                    date=d,
                    minute=_minute_from_row(row),
                    open=float(row["open"]),
                    high=float(row.get("high", row["open"])),
                    low=float(row.get("low", row["open"])),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                ))
            except (KeyError, ValueError):
                continue
    return out


def _load(data_dir: Path) -> dict[str, list[MinuteBar]]:
    if not data_dir.exists():
        return {}
    bars: dict[str, list[MinuteBar]] = {}
    for p in sorted(data_dir.glob("*.csv")):
        b = _load_ticker(p)
        if b:
            bars[p.stem.upper()] = b
    return bars


def _blocker(reason: str) -> int:
    print(json.dumps({
        "strategy": "VOLCLOCK",
        "verdict": "DATA_BLOCKER",
        "reason": reason,
        "committed_minute_history": False,
        "iex_minute_start": "2020-08 (premarket bars often null)",
        "daily_snapshots_are_not_intraday": True,
        "note": "No synthetic bars, no back-fill; minute validation must run in a bounded fetch job.",
    }, indent=2))
    return 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--capital", type=float, default=100_000.0)
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data_dir = Path(args.data)
    bars = _load(data_dir)
    if not bars:
        return _blocker(f"no minute CSVs under {data_dir}")

    sessions = {t: len({b.date for b in v}) for t, v in bars.items()}
    usable = {t: v for t, v in bars.items() if sessions[t] >= MIN_SESSIONS}
    if len(usable) < 2:
        return _blocker(
            f"need >=2 tickers with >={MIN_SESSIONS} sessions; got "
            f"{len(usable)} of {len(bars)} (sessions={sessions})")

    arms = ["intraday", "overnight", "session"] if args.arms else ["intraday"]
    results = {}
    for arm in arms:
        cfg = VolclockConfig(arm=arm)
        results[arm] = run_volclock(usable, cfg, capital=args.capital)

    payload = {"strategy": "VOLCLOCK", "tickers": sorted(usable),
               "sessions": sessions, "arms": results,
               "note": "survivorship/venue-biased; IEX only; non-promotable"}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for arm, r in results.items():
            print(f"{arm:10s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:6.2f}%  "
                  f"Sharpe {r['sharpe']:5.2f}  worst {r['worst_day']*100:6.2f}%  "
                  f"sessions {r['sessions']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
