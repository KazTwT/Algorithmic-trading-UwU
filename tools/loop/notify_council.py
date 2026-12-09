#!/usr/bin/env python3
"""Notify the operator when the council declares a new test candidate.

GitHub issues are used because they create a normal GitHub notification and
email for the repository owner. The script is idempotent per strategy name.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ASSIGNEE = os.environ.get("COUNCIL_ASSIGNEE", "KazTwT")
RUN_URL = (
    f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
    f"{os.environ.get('GITHUB_REPOSITORY', 'KazTwT/Algorithmic-trading-UwU')}/"
    f"actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
)


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _pct(value) -> str:
    try:
        return f"{float(value):.1%}"
    except (TypeError, ValueError):
        return "not scored"


def body(payload: dict) -> str:
    reasons = payload.get("gatekeeper_reasons") or []
    reason_lines = "\n".join(f"- {item}" for item in reasons) or "- none recorded"
    verdict = payload.get("gatekeeper_verdict") or "unknown"
    return f"""## V19 GOOD RESULT

The council declared a new composite for testing.

| Field | Value |
|---|---|
| Strategy | `{payload.get('strategy_name')}` |
| New composite | `{payload.get('new_composite')}` |
| Next test | {payload.get('next_test')} |
| PASS CAGR | {payload.get('pass_cagr')} |
| KILL CAGR | {payload.get('kill_cagr')} |
| Max drawdown | {payload.get('max_drawdown')} |
| After-tax, school paid (Path A) | {_pct(payload.get('after_tax_path_a'))} |
| After-tax, school paid elsewhere (Path B) | {_pct(payload.get('after_tax_path_b'))} |
| Required CAGR for $100k left | {_pct(payload.get('required_cagr'))} |
| Gatekeeper verdict | **{verdict}** |

### Novel interaction
{payload.get('novel_interaction')}

### Required ablation
{payload.get('ablation')}

### Components
{', '.join(payload.get('components') or []) or 'not listed'}

### Gatekeeper reasons
{reason_lines}

This is consensus on a **test candidate**, not a promotion. Live trading stays
disabled until measured net OOS evidence clears the pre-registered gate.

Run: {RUN_URL}
Branch: `loop/v19`
Transcript: `docs/strategy_v19_council.md`
"""


def main() -> int:
    latest_path = Path("council/latest.json")
    if not latest_path.is_file():
        print("no council/latest.json; nothing to notify")
        return 0
    payload = json.loads(latest_path.read_text(encoding="utf-8"))
    if payload.get("consensus") is not True or not payload.get("strategy_name"):
        print("no consensus in latest council run")
        return 0
    if payload.get("gatekeeper_verdict") != "PASS":
        print("candidate not accepted by Gatekeeper; staying silent")
        return 0
    try:
        cagr = float(payload.get("cagr_oos"))
    except (TypeError, ValueError):
        print("candidate has no measured CAGR; staying silent")
        return 0
    try:
        required = float(payload.get("required_cagr"))
    except (TypeError, ValueError):
        required = 0.35
    if cagr < required:
        print(
            f"candidate CAGR {cagr:.2%} is below the after-tax required "
            f"{required:.2%}; staying silent"
        )
        return 0
    if str(payload.get("stage", "")).upper() != "B":
        print("candidate is still Stage A; staying silent")
        return 0
    try:
        drawdown = abs(float(payload.get("max_drawdown_measured")))
    except (TypeError, ValueError):
        print("candidate has no measured drawdown; staying silent")
        return 0
    if drawdown > 0.30:
        print(f"drawdown {drawdown:.2%} exceeds 30%; staying silent")
        return 0

    name = str(payload["strategy_name"]).strip()
    notified_path = Path("council/notified.json")
    notified = {}
    if notified_path.is_file():
        notified = json.loads(notified_path.read_text(encoding="utf-8"))
    if notified.get(name) == payload.get("run_utc"):
        print(f"already notified for {name} at {payload.get('run_utc')}")
        return 0

    gh("label", "create", "v19-good", "--color", "5319E7",
       "--description", "V19 candidate that cleared the real-money gate", "--force",
       check=False)
    title = f"V19 GOOD RESULT: {name}"
    existing = gh(
        "issue", "list", "--state", "all", "--label", "v19-good",
        "--search", f'"{name}" in:title', "--json", "number,title,state", "--limit", "10",
    )
    issues = json.loads(existing.stdout or "[]")
    issue = next((item for item in issues if item.get("title") == title), None)
    if issue:
        gh("issue", "comment", str(issue["number"]), "--body", body(payload))
        print(f"commented on issue #{issue['number']}: {title}")
    else:
        created = gh(
            "issue", "create", "--title", title, "--body", body(payload),
            "--label", "v19-good", "--assignee", ASSIGNEE,
        )
        print(created.stdout.strip())

    notified[name] = payload.get("run_utc")
    notified_path.parent.mkdir(parents=True, exist_ok=True)
    notified_path.write_text(json.dumps(notified, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
