#!/usr/bin/env python3
"""Deterministic runner for V19 META CONDUIT (meta lane).

Consumes one committed, non-banned sleeve's daily net returns and a defensive
ballast, then prints the extreme-tail-budget frontier and the best blend that
satisfies the operator's hard risk gates.

The only positive non-banned high-CAGR sleeve available to this council is the
macro lane's NFCI financial-conditions sleeve.  It is imported from
``trading.services.strategy_v19_nfci_shock``; if that module is not present on
the branch the runner stops with an explicit DATA_BLOCKER instead of fabricating
a number.

Repro (after the macro module is on the integration branch)::

    python tools/v19_meta_conduit.py \
        --stocks /tmp/v19_stocks --macro /tmp/v19_macro \
        --extra /tmp/v19_extra \
        --start 2010-01-04 --end 2026-12-08

Everything here is survivorship-biased and non-promotable until a point-in-time
membership file exists.  No broker, execution, V10.1 or live-risk code is read.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_meta_conduit import build_frontier, gap_budget_weight


def _load_adjclose(extra_dir: Path, symbol: str, index: pd.DatetimeIndex) -> pd.Series:
    path = extra_dir / f"{symbol}.csv"
    if not path.exists():
        return pd.Series(1.0, index=index)
    # Committed Yahoo files label the last two columns backwards; read by position.
    frame = pd.read_csv(
        path, header=0, names=["date", "open", "high", "low", "close", "volume", "adjclose"]
    )
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.set_index("date").sort_index()
    frame["adjclose"] = pd.to_numeric(frame["adjclose"], errors="coerce")
    return frame["adjclose"].reindex(index).ffill()


def _fmt(row) -> str:
    return (
        f"w={row.weight:4.2f}  CAGR {row.cagr*100:7.2f}%  DD {row.max_drawdown*100:7.2f}%  "
        f"WDay {row.worst_day*100:7.2f}%  WMon {row.worst_month*100:7.2f}%  "
        f"rec {row.recovery_months:5.1f}mo  {'PASS' if row.eligible else 'fail'}"
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", default="/tmp/v19_stocks")
    ap.add_argument("--macro", default="/tmp/v19_macro")
    ap.add_argument("--extra", default="/tmp/v19_extra")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-08")
    ap.add_argument("--sleeve", default="nfci")
    ap.add_argument("--leverage", type=float, default=1.0)
    ap.add_argument("--required-cagr", type=float, default=0.40)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.sleeve != "nfci":
        print(f"DATA_BLOCKER: unknown sleeve {args.sleeve!r}")
        return 2
    try:
        from trading.services.strategy_v19_nfci_shock import run as sleeve_run
    except Exception as exc:  # noqa: BLE001
        print(
            "DATA_BLOCKER: trading.services.strategy_v19_nfci_shock is not on this "
            f"branch ({exc}). Merge origin/loop/v19-macro before running CONDUIT."
        )
        return 2

    sleeve = sleeve_run(
        stocks_dir=args.stocks, macro_dir=args.macro,
        start=args.start, end=args.end,
        leverage=args.leverage, armed_leverage=0.5,
    )
    sleeve_returns = sleeve.daily_return.dropna()
    index = sleeve_returns.index

    spy = _load_adjclose(Path(args.extra), "SPY", index).pct_change()
    qqq = _load_adjclose(Path(args.extra), "QQQ", index).pct_change()
    tlt = _load_adjclose(Path(args.extra), "TLT", index).pct_change()
    gld = _load_adjclose(Path(args.extra), "GLD", index).pct_change()
    ballast = (0.2 * spy + 0.1 * qqq + 0.35 * tlt + 0.35 * gld).reindex(index).fillna(0.0)

    frontier = build_frontier(sleeve_returns, ballast)
    best = frontier.best_eligible()
    tail_cap = gap_budget_weight(float(sleeve_returns.min()))

    print(f"sleeve {args.sleeve}: worst day {sleeve_returns.min()*100:.2f}%  "
          f"gap-budget weight cap {tail_cap:.3f}")
    for row in frontier.rows:
        print(_fmt(row))
    if best is None:
        print("RESULT: KILL -- no blend satisfies the risk gates")
        result = {"verdict": "KILL", "reason": "no eligible blend"}
    else:
        verdict = "KEEP" if best.cagr >= args.required_cagr else "KILL"
        print(f"RESULT: {verdict} -- best eligible CAGR {best.cagr*100:.2f}% "
              f"vs required {args.required_cagr*100:.2f}%")
        result = {
            "verdict": verdict,
            "best_weight": best.weight,
            "cagr": round(best.cagr, 4),
            "max_drawdown": round(best.max_drawdown, 4),
            "worst_day": round(best.worst_day, 4),
            "worst_month": round(best.worst_month, 4),
            "recovery_months": round(best.recovery_months, 1),
            "tail_weight_cap": round(tail_cap, 4),
        }
    if args.json:
        print(json.dumps(result, indent=2))
    return 0 if result.get("verdict") == "KEEP" else 1


if __name__ == "__main__":
    raise SystemExit(main())
