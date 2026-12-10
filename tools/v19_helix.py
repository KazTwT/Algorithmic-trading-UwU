"""Deterministic runner for V19 HELIX (as-filed net share-retirement engine).

This cycle's cheap, decisive experiment is a *data* test: can the restored
as-filed SEC panel actually support the frozen HELIX holdout?  The runner audits
the panel, reports coverage, and names every blocker instead of fabricating a
backtest.

    python tools/v19_helix.py --json

Exit code 0 = audit ran (blockers may still be reported in the JSON).  Exit code
2 = a required input is missing entirely.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_helix import (  # noqa: E402
    HelixConfig,
    audit_panel,
    load_crosswalk,
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fsds", default=str(ROOT / "data" / "sec_fundamentals"))
    ap.add_argument("--stock-data", default="/tmp/v19_sp1500")
    ap.add_argument("--crosswalk", default=str(ROOT / "data" / "sec_ticker_cik.csv"))
    ap.add_argument("--holdout-start", default="2025-01-01")
    ap.add_argument("--holdout-end", default="2026-12-31")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    holdout_start = date.fromisoformat(args.holdout_start)
    holdout_end = date.fromisoformat(args.holdout_end)
    cfg = HelixConfig()

    payload: dict = {
        "strategy": "HELIX",
        "config": cfg.__dict__,
        "holdout": [holdout_start.isoformat(), holdout_end.isoformat()],
        "blockers": [],
    }

    try:
        audit = audit_panel(args.fsds, holdout_start, holdout_end)
    except FileNotFoundError as exc:
        payload["blockers"].append(str(exc))
        print(json.dumps(payload, indent=2, sort_keys=True) if args.json else exc)
        return 2
    payload["panel"] = audit.to_dict()
    payload["blockers"].extend(
        n for n in audit.notes if n.startswith("BLOCKER")
    )

    stock_dir = Path(args.stock_data)
    if stock_dir.is_dir():
        tickers = sorted(p.stem.upper() for p in stock_dir.glob("*.csv"))
        payload["price_files"] = len(tickers)
    else:
        payload["price_files"] = 0
        payload["blockers"].append(
            f"BLOCKER: no price snapshot at {stock_dir}"
        )

    try:
        crosswalk = load_crosswalk(args.crosswalk)
        payload["crosswalk_entries"] = len(crosswalk)
        payload["mapped_tickers"] = sum(
            1 for t in tickers if t in crosswalk
        ) if stock_dir.is_dir() else 0
    except FileNotFoundError as exc:
        payload["crosswalk_entries"] = 0
        payload["mapped_tickers"] = 0
        payload["blockers"].append(str(exc))
        payload["blockers"].append(
            "BLOCKER: cannot join as-filed CIK facts to price files without a "
            "free SEC ticker<->CIK crosswalk. Any HELIX P&L before this exists "
            "is not reproducible and is non-promotable."
        )

    if payload["blockers"]:
        payload["verdict"] = "DATA_BLOCKED"
    else:
        payload["verdict"] = (
            "READY_TO_BACKTEST"
            if payload.get("mapped_tickers", 0) > 0
            else "DATA_BLOCKED"
        )

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        p = payload["panel"]
        print(f"# V19 HELIX data audit  panel={p['path']}")
        print(f"# accepted {p['accepted_min']}..{p['accepted_max']}  "
              f"filings={p['filings']:,}  tag_rows={p['rows']:,}")
        for tag, n in sorted(p["tag_rows"].items()):
            print(f"#   {tag:<45} rows={n:>9,} ciks={p['tag_ciks'].get(tag, 0):>5,}")
        print(f"# buyback∩shares CIKs={p['buyback_and_shares_ciks']:,}  "
              f"holdout_rows={p['holdout_rows']:,}  price_files={payload['price_files']:,}  "
              f"crosswalk={payload['crosswalk_entries']:,}")
        for b in payload["blockers"]:
            print(f"# BLOCKER: {b}")
        print(f"# verdict={payload['verdict']}")
    return 0 if payload["verdict"] != "DATA_BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
