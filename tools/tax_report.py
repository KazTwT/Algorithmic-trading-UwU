#!/usr/bin/env python3
"""After-tax report for the Alpaca paper account (FIFO, estimated rates).

Paper trading has no tax. This script reconstructs realized P&L from fills and
estimates what the liability *would* have been, plus the cash reserve to keep
aside. Rates are configurable and are estimates, not tax advice.

Any broker adapter can feed `trading.services.tax_accounting`; only the Alpaca
activities fetch is implemented here.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trading.services.tax_accounting import (  # noqa: E402
    after_tax_view,
    realized_gains,
    tax_summary,
)

TRADE_API = (os.environ.get("ALPACA_BASE_URL") or "https://paper-api.alpaca.markets").rstrip("/")
KEY = os.environ.get("ALPACA_API_KEY", "").strip()
SECRET = os.environ.get("ALPACA_SECRET_KEY", "").strip()


def die(msg: str) -> None:
    print(f"ABORT: {msg}", file=sys.stderr)
    raise SystemExit(2)


def http(url: str):
    req = urllib.request.Request(url)
    req.add_header("APCA-API-KEY-ID", KEY)
    req.add_header("APCA-API-SECRET-KEY", SECRET)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def fetch_fills(since: str) -> list[dict]:
    """Fetch FILL activities one calendar day at a time, deduped by id.

    The activities endpoint paginates with a ``Next-Page-Token`` response
    header; paging by date avoids re-reading the same page and keeps a daily
    book (well under 100 fills/day) complete.
    """
    start = datetime.fromisoformat(since).date()
    end = datetime.now().date()
    fills: list[dict] = []
    seen: set[str] = set()
    day = start
    while day <= end:
        query = {
            "activity_types": "FILL",
            "date": day.isoformat(),
            "page_size": "100",
            "direction": "asc",
        }
        rows = http(f"{TRADE_API}/v2/account/activities?{urllib.parse.urlencode(query)}")
        if isinstance(rows, list):
            for row in rows:
                rid = str(row.get("id") or "")
                if rid and rid in seen:
                    continue
                if rid:
                    seen.add(rid)
                when = datetime.fromisoformat(
                    str(row["transaction_time"]).replace("Z", "+00:00")
                )
                fills.append(
                    {
                        "symbol": row["symbol"],
                        "side": row["side"],
                        "qty": row["qty"],
                        "price": row["price"],
                        "time": when,
                    }
                )
        day += timedelta(days=1)
    return fills


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-equity", type=float, default=100000.0)
    ap.add_argument(
        "--since",
        default=(datetime.now().date() - timedelta(days=30)).isoformat(),
        help="First calendar day of fills to include (default: 30 days ago)",
    )
    ap.add_argument("--short-rate", type=float, default=float(os.environ.get("ST_TAX_RATE", "0.32")))
    ap.add_argument("--long-rate", type=float, default=float(os.environ.get("LT_TAX_RATE", "0.15")))
    ap.add_argument("--state-rate", type=float, default=float(os.environ.get("STATE_TAX_RATE", "0.05")))
    ap.add_argument("--output", default="tools/loop/v11-tax-last.json")
    args = ap.parse_args()

    if not KEY or not SECRET:
        die("ALPACA_API_KEY / ALPACA_SECRET_KEY not set")
    if "paper" not in TRADE_API:
        die(f"refusing non-paper endpoint: {TRADE_API}")

    account = http(f"{TRADE_API}/v2/account")
    equity = float(account["equity"])
    fills = fetch_fills(args.since)
    rows = realized_gains(fills)

    from collections import defaultdict

    bought: dict[str, float] = defaultdict(float)
    sold: dict[str, float] = defaultdict(float)
    for fill in fills:
        if str(fill["side"]).lower() == "buy":
            bought[fill["symbol"]] += float(fill["qty"])
        else:
            sold[fill["symbol"]] += float(fill["qty"])
    unmatched = sum(max(0.0, sold[sym] - bought[sym]) for sym in sold)
    if unmatched > 1e-6:
        print(
            f"WARNING: {unmatched:.4f} shares sold without matching buys in the window; "
            "the report only covers fills since --since."
        )
    summary = tax_summary(
        rows,
        short_rate=args.short_rate,
        long_rate=args.long_rate,
        state_rate=args.state_rate,
    )
    view = after_tax_view(equity, args.start_equity, summary)
    payload = {"fills": len(fills), **summary, **view}

    print(f"fills={len(fills)} matched={summary['fills_matched']}")
    print(
        f"realized: short ${summary['realized_short_term']:,.2f} "
        f"long ${summary['realized_long_term']:,.2f} "
        f"net ${summary['realized_net']:,.2f}"
    )
    print(
        f"estimated tax: federal ${summary['estimated_federal_tax']:,.2f} "
        f"state ${summary['estimated_state_tax']:,.2f} "
        f"total ${summary['estimated_tax']:,.2f}"
    )
    print(
        f"equity ${view['equity']:,.2f} | pre-tax P&L ${view['pretax_pnl']:,.2f} "
        f"({view['pretax_return_pct']:.2f}%) | after-tax P&L ${view['after_tax_pnl']:,.2f} "
        f"({view['after_tax_return_pct']:.2f}%) | reserve {view['reserve_pct_of_equity']:.2f}% of equity"
    )
    if summary["loss_carryforward"]:
        print(f"loss carryforward ${summary['loss_carryforward']:,.2f}")

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
