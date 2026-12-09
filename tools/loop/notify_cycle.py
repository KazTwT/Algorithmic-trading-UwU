#!/usr/bin/env python3
"""Comment on a pinned GitHub issue after every council cycle."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ASSIGNEE = os.environ.get("COUNCIL_ASSIGNEE", "KazTwT")
STATUS = os.environ.get("CYCLE_STATUS", "unknown")
RUN_URL = (
    f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
    f"{os.environ.get('GITHUB_REPOSITORY', 'KazTwT/Algorithmic-trading-UwU')}/"
    f"actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
)
TITLE = "V19 council live status"


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def main() -> int:
    latest = {}
    path = Path("council/latest.json")
    if STATUS == "success" and path.is_file():
        latest = json.loads(path.read_text(encoding="utf-8"))

    if STATUS != "success" or latest.get("gatekeeper_verdict") != "PASS":
        print("no passing result; staying silent")
        return 0
    try:
        cagr = float(latest.get("cagr_oos"))
    except (TypeError, ValueError):
        print("no measured CAGR; staying silent")
        return 0
    if cagr < 0.35:
        print(f"CAGR {cagr:.2%} is below the floor; staying silent")
        return 0
    if str(latest.get("stage", "")).upper() != "B":
        print("candidate is still Stage A; staying silent")
        return 0
    try:
        drawdown = abs(float(latest.get("max_drawdown_measured")))
    except (TypeError, ValueError):
        print("no measured drawdown; staying silent")
        return 0
    if drawdown > 0.30:
        print(f"drawdown {drawdown:.2%} exceeds 30%; staying silent")
        return 0

    consensus = latest.get("consensus") is True
    strategy = latest.get("strategy_name") or "none declared"
    verdict = latest.get("gatekeeper_verdict") or "none"
    next_test = latest.get("next_test") or "not recorded"
    body = f"""@{ASSIGNEE} council cycle finished.

| Field | Value |
|---|---|
| Cycle status | **{STATUS}** |
| Consensus | **{"yes" if consensus else "no"}** |
| Strategy | `{strategy}` |
| Gatekeeper | **{verdict}** |
| Next test | {next_test} |
| Run | {RUN_URL} |

{"A consensus issue was created or updated separately." if consensus else "No new consensus was declared this cycle; the council continues automatically."}
"""
    gh("label", "create", "v19-status", "--color", "0E8A16",
       "--description", "V19 council cycle status", "--force", check=False)
    listing = gh(
        "issue", "list", "--state", "open", "--label", "v19-status",
        "--json", "number,title", "--limit", "10",
    )
    issues = json.loads(listing.stdout or "[]")
    issue = next((item for item in issues if item.get("title") == TITLE), None)
    if issue:
        gh("issue", "comment", str(issue["number"]), "--body", body)
        print(f"commented on status issue #{issue['number']}")
    else:
        created = gh(
            "issue", "create", "--title", TITLE, "--body", body,
            "--label", "v19-status", "--assignee", ASSIGNEE,
        )
        print(created.stdout.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
