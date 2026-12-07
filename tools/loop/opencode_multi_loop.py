"""Run a multi-chat OpenCode pipeline: Scout -> Fixer -> Reviewer.

One controller drives three long-lived chats in the same project:

  * Scout    - read-only audit; files tagged defects/improvements as GitHub issues.
  * Fixer    - fixes open issues by severity (critical -> high -> medium -> low).
  * Reviewer - adversarial verification of the working diff and check output.

The single-chat harness in ``opencode_review_loop.py`` is untouched; this
script has its own state file (``multi-loop-state.json``) and its own job
wrapper so both modes can coexist.

One cycle is:

    scout (file/find issues) -> fixer (fix them) -> guarded check -> reviewer

The Scout rotates through 20 audit areas. It must produce 20 consecutive
hunts that file nothing new before the controller switches from defect
hunting to whole-app improvement hunting; 20 further clean hunts end the run.
If the reviewer says DONE and the check passes, the claimed issues are marked
verified and the Scout hunts again. The run stops cleanly when every open
issue is verified after the clean streaks, when the hunt limit is reached, or
when the stagnation circuit breaker trips.
"""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

import opencode_review_loop as base

PROJECT = base.PROJECT
OPENCODE = base.OPENCODE
MODEL = base.MODEL
CHECK = base.CHECK
STATE_FILE = Path(__file__).with_name("multi-loop-state.json")
BLOCKER_LOG = Path(__file__).with_name("multi-loop-blockers.md")
LOG_FILE = Path(__file__).with_name("OpenCode multi-loop output.txt")
HARNESS_DIR = Path(__file__).resolve().parent
CIRCUIT_BREAKER_THRESHOLD = 3
CLEAN_STREAK_DEFAULT = 20

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}

# (name, color, description). ``gh label create --force`` is idempotent, so the
# controller can bootstrap the whole taxonomy before the first hunt.
LABELS = [
    ("critical", "B60205", "Severity: critical - data loss, real-money order error, security breach, crash"),
    ("high", "D93F0B", "Severity: high - wrong trading behavior, broken sync, race, major UI breakage"),
    ("medium", "FBCA04", "Severity: medium - edge-case bug, degraded UX, missing validation, test gap"),
    ("low", "0E8A16", "Severity: low - minor inconvenience, cosmetic, docs, small perf win"),
    ("bug", "D73A4A", "Type: code does not match intended behavior"),
    ("failure", "B60205", "Type: runtime/test failure, crash, unhandled exception"),
    ("feature", "A2EEEF", "Type: new capability"),
    ("enhancement", "84B6EB", "Type: improvement to existing behavior"),
    ("performance", "F9D0C4", "Type: speed, memory, query count"),
    ("security", "EE0701", "Type: auth, secrets, input validation, sensitive logging"),
    ("ux", "C5DEF5", "Type: usability, accessibility, layout, empty states"),
    ("tech-debt", "BFD4F2", "Type: refactor, maintainability, duplication"),
    ("test", "D4C5F9", "Type: missing or weak tests"),
    ("docs", "0075CA", "Type: README, runbook, config docs"),
    ("execution", "5319E7", "Area: orders, routing, delta netting, idempotency"),
    ("broker", "1D76DB", "Area: SnapTrade, Alpaca, sync, buying power"),
    ("data", "006B75", "Area: quotes, history, backfill, timezone, market calendar"),
    ("ui", "C2E0C6", "Area: dashboard, signals, templates"),
    ("strategy", "B60205", "Area: V10.1 signal and invariants"),
    ("universe", "FEF2C0", "Area: symbol universe, eligibility, discovery"),
    ("infra", "BFDADC", "Area: locks, jobs, logging, observability, tests"),
    ("not-planned", "6A737D", "Triage: unrealistic or harmful idea; closed as not planned"),
]

# One focused audit per hunt. The controller rotates through these so the
# Scout cannot declare victory after only re-reading the same files.
HUNT_AREAS = [
    ("Execution & order routing",
     "Delta netting, order types (MARKET/LIMIT/STOP/TRAILING_STOP), quantity signs, open-order "
     "lockout, duplicate/stray orders, idempotency, cash-only sizing, missing-price handling."),
    ("Cross-process locks & concurrency",
     "The rebalance lock, overlapping V10.1 cycles, opposite BIL orders, thread/process races, "
     "stale lock files, lock release on crash, test isolation from production state."),
    ("Broker sync & fallbacks",
     "SnapTrade/Alpaca sync, buying power selection (cash-only, never RegT margin), positions, "
     "last_synced_at, retries, partial failures, exception swallowing, fallback behavior."),
    ("Quotes, history & backfill",
     "QQQ/TQQQ/QLD/BIL quote gaps and staleness, adjusted/close nulls, target-aware backfill, "
     "duplicate rows, cache invalidation, data freshness checks."),
    ("Market calendar & timezones",
     "Pre-market/open/post-close, weekends, holidays, DST, session-N close -> N+1 open, "
     "post-close completed-session classification, naive vs aware datetimes."),
    ("Overnight / 23-hour sessions",
     "23/5 launch (2026-12-06): RTH-close vs overnight-bar pinning, daily-bar session tags, "
     "expected_decision_session at 20:00 ET, holiday/weekend spans, execution at the next RTH "
     "open, working DAY orders into the overnight book, thin-book spread/volume guards."),
    ("Strategy V10.1 invariants",
     "SMA200 + 1.25% buffer, 20-day volatility ladder, leverage selection, signal timing, "
     "cash-only $0 margin, any code path that can violate these rules."),
    ("Universe & discovery",
     "Retired S&P 500 scanner seeding, universe eligibility, symbol metadata, delisted/renamed "
     "tickers, watchlists, symbol normalization, empty/oversized universes."),
    ("Dashboard & signals UI",
     "Never-synced portfolios, empty states, legacy momentum fields, mobile header overflow, "
     "stale labels, broken links, accessibility, template errors."),
    ("Security & secrets",
     "API keys/tokens in code or logs, .env handling, auth/permissions, CSRF, input validation, "
     "sensitive data in error messages, debug settings in production."),
    ("Tests & test isolation",
     "Flaky tests, over-mocking, weakened assertions, synthetic writes to production logs/DB, "
     "shared singletons/caches, ordering dependence, missing regression tests."),
    ("Error handling & observability",
     "Swallowed exceptions, bare excepts, silent failures, missing logs/alerts, health checks, "
     "misleading status codes, partial-write recovery."),
    ("Performance & resource use",
     "N+1 queries, unbounded querysets, large payloads, repeated history downloads, memory growth, "
     "slow dashboard views, unnecessary network calls."),
    ("Data integrity & persistence",
     "Transactions, migrations, unique constraints, decimal precision, null handling, orphan rows, "
     "real user rows mutated by tests, schema drift."),
    ("Configuration & startup",
     "Settings, environment variables, AutoTrader boot sequence, management commands, startup "
     "ordering, missing-config behavior, idempotent boot."),
    ("API views & serializers",
     "Input validation, status codes, pagination, permissions, error shapes, inconsistent JSON, "
     "unhandled 500s, API contract drift."),
    ("Logging & audit trail",
     "Trade execution audit log, test contamination, log rotation, PII/secrets, duplicate entries, "
     "missing correlation IDs."),
    ("Dependencies & packaging",
     "Pinned versions, unused/conflicting packages, import-time side effects, Python version "
     "compatibility, requirements drift, vendored code."),
    ("Docs & runbooks",
     "README accuracy, setup steps, env var docs, operational runbooks, stale instructions, "
     "missing troubleshooting notes."),
    ("Developer experience & tooling",
     "Test commands, lint/format config, CI scripts, pre-commit hooks, reproducible local setup, "
     "clear failure messages."),
    ("End-to-end regression sweep",
     "Re-read the diff, rerun the guarded suite, inspect git status, look for new warnings, "
     "verify previous fixes still hold, and hunt for anything the other areas missed."),
]

ROLE_INFO = {
    "scout": {"label": "Scout", "agent": "plan", "read_only": True},
    "fixer": {"label": "Fixer", "agent": "build", "read_only": False},
    "reviewer": {"label": "Reviewer", "agent": "plan", "read_only": True},
}


# ---------------------------------------------------------------------------
# GitHub helpers
# ---------------------------------------------------------------------------

def gh_exe():
    candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "gh-cli" / "bin" / "gh.exe"
    return candidate if candidate.is_file() else Path("gh")


def gh_repo(project):
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"], cwd=project,
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?$", result.stdout.strip())
    return f"{match.group(1)}/{match.group(2)}" if match else None


def fetch_issues(project, repo):
    """Return ``(numbers, issues, error)`` for open issues.

    ``numbers`` is ``None`` when the GitHub call fails, so callers can avoid
    treating an outage as "no issues". ``issues`` is the raw list of dicts
    (number, title, labels, url) so callers can sort by severity.
    """
    command = [str(gh_exe()), "issue", "list", "--state", "open", "--limit", "200",
               "--json", "number,title,labels,url"]
    if repo:
        command += ["--repo", repo]
    try:
        result = subprocess.run(
            command, cwd=project, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, [], f"(gh issue list failed: {exc})"
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        return None, [], "(gh issue list failed: " + (detail[-1] if detail else f"exit {result.returncode}") + ")"
    try:
        issues = json.loads(result.stdout)
    except ValueError:
        return None, [], "(gh issue list returned non-JSON output)"
    numbers = {int(issue["number"]) for issue in issues}
    return numbers, issues, None


def issue_labels(issue):
    return {str(label.get("name", "")).lower() for label in (issue.get("labels") or [])}


def issue_severity(issue):
    labels = issue_labels(issue)
    for name, rank in SEVERITY_ORDER.items():
        if name in labels:
            return rank
    return len(SEVERITY_ORDER)


def format_issues(issues, verified):
    """Render open issues sorted critical -> high -> medium -> low."""
    visible = [issue for issue in issues if int(issue["number"]) not in verified]
    if not visible:
        return "(no unverified open issues)"
    visible.sort(key=lambda issue: (issue_severity(issue), int(issue["number"])))
    lines = []
    for issue in visible:
        labels = ", ".join(sorted(issue_labels(issue))) or "unlabeled"
        lines.append(f"#{issue['number']} [{labels}] {issue['title']}")
    return "\n".join(lines)


def ensure_labels(project, repo):
    """Create/refresh the severity + type + area label taxonomy once."""
    base_command = [str(gh_exe()), "label", "create"]
    if repo:
        base_command += ["--repo", repo]
    failed = 0
    for name, color, description in LABELS:
        result = subprocess.run(
            [*base_command, name, "--color", color, "--description", description, "--force"],
            cwd=project, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            failed += 1
    if failed:
        print(f"[labels] {failed} label(s) could not be created; the Scout will retry.", flush=True)


def claimed_issues(report):
    """Parse the Fixer's ``FIXED: #1, #4`` trailer, falling back to mentions."""
    match = re.search(r"(?im)^\s*FIXED\s*:\s*(.+)$", report or "")
    text = match.group(1) if match else (report or "")
    return {int(number) for number in re.findall(r"#(\d{1,6})", text)}


# ---------------------------------------------------------------------------
# Windows job runner (self-contained; does not route review sessions)
# ---------------------------------------------------------------------------

def run_in_job_streaming(command, cwd, env=None, line_callback=None):
    kernel = base.windows_api()
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    proc = None
    try:
        limits = base.ExtendedLimit()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        os.set_handle_inheritable(job, True)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [job]}
        try:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--job-child", str(job), *command],
                cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                startupinfo=startup, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        finally:
            os.set_handle_inheritable(job, False)
        collected = []
        for line in proc.stdout:
            collected.append(line)
            if line_callback is not None:
                line_callback(line)
        proc.wait()
        return subprocess.CompletedProcess(command, proc.returncode, "".join(collected), "")
    finally:
        if job:
            kernel.CloseHandle(job)
        if proc is not None:
            try:
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.wait()


def job_child(handle, command):
    kernel = base.windows_api()
    if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)
    return subprocess.call(command)


# ---------------------------------------------------------------------------
# One role turn
# ---------------------------------------------------------------------------

def role_turn(project, role, prompt, session, fallback_label):
    info = ROLE_INFO[role]
    title = base.session_title(session, project)
    print(f"\n=== {info['label']} turn | phase: {role} | "
          f"chat: {base.chat_label(title or fallback_label)} ===", flush=True)

    model = base.REVIEW_MODEL if role == "reviewer" else MODEL
    brief_path = None
    if len(prompt) > 20000:
        # Windows caps a command line at ~32 KB; deliver oversized prompts as
        # an attached brief instead of an argv argument (WinError 206).
        brief_dir = Path(tempfile.gettempdir()) / "opencode-prompts"
        brief_dir.mkdir(parents=True, exist_ok=True)
        brief_path = brief_dir / f"brief-{uuid.uuid4().hex}.md"
        brief_path.write_text(prompt, encoding="utf-8")
        command = [str(OPENCODE), "run", "--model", model, "--format", "json",
                   "--auto", "--agent", info["agent"], "--session", session,
                   "--file", str(brief_path),
                   "Read the attached brief and carry it out exactly; it holds the "
                   "full context, diff, checklist and required output format."]
    else:
        command = [str(OPENCODE), "run", "--model", model, "--format", "json", "--auto",
                   "--agent", info["agent"], "--session", session, prompt]
    env = dict(os.environ, OPENCODE_CONFIG=str(Path(__file__).with_name("opencode-loop.jsonc")))

    def attempt():
        stream = {"session": session, "text": "", "parts": []}

        def handle_line(raw_line):
            line = raw_line.strip()
            if not line:
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                print(line, flush=True)
                return
            etype = event.get("type")
            sid = event.get("sessionID")
            if sid:
                stream["session"] = sid
            if etype == "error":
                raise RuntimeError(f"OpenCode reported an error: {event.get('error')}")
            if etype == "text":
                text = event.get("part", {}).get("text", "")
                if not text:
                    return
                previous = stream["text"]
                delta = text[len(previous):] if previous and text.startswith(previous) else text
                stream["text"] = text
                if delta:
                    stream["parts"].append(delta)
                    print(delta, end="", flush=True)
            elif etype == "tool":
                part = event.get("part", {})
                state = part.get("state") or {}
                name = part.get("name") or part.get("tool") or "tool"
                print(f"\n[tool] {name} ({state.get('status', 'unknown')})", flush=True)

        result = run_in_job_streaming(command, cwd=project, env=env, line_callback=handle_line)
        if result.returncode:
            raise RuntimeError(
                f"OpenCode exited with code {result.returncode}: {result.stdout[-4000:]}")
        print(flush=True)
        summary = "".join(stream["parts"]).strip() or stream["text"].strip()
        if not summary:
            raise RuntimeError("OpenCode returned no response text.")
        return stream["session"], summary

    try:
        for number in range(1, 4):
            try:
                seen_session, summary = attempt()
                break
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                if number == 3:
                    raise
                print(f"\n[retry] {info['label']} turn failed (attempt {number}/3): {exc}", flush=True)
                print("[retry] Waiting 15 seconds, then resending the same prompt...", flush=True)
                time.sleep(15)
    finally:
        if brief_path is not None:
            try:
                brief_path.unlink()
            except OSError:
                pass
    if not title:
        # The chat title is generated from the first prompt; cache it now.
        base.session_title(session, project, refresh=True)
    return seen_session, summary


# ---------------------------------------------------------------------------
# Read-only guard
# ---------------------------------------------------------------------------

RUNTIME_ARTIFACT_PREFIXES = (
    "tmp/", "scratch/", ".agents/", "__pycache__/", ".pytest_cache/", "htmlcov/",
    ".mypy_cache/", ".ruff_cache/",
)
RUNTIME_ARTIFACT_NAMES = {
    "db.sqlite3", ".env", ".coverage", "trade_execution_audit.jsonl",
}


def is_runtime_artifact(path):
    """Ignore files that test runs legitimately touch, so the guard stays useful."""
    normalized = path.replace("\\", "/")
    if normalized in RUNTIME_ARTIFACT_NAMES:
        return True
    if any(normalized.startswith(prefix) or "/" + prefix in normalized
           for prefix in RUNTIME_ARTIFACT_PREFIXES):
        return True
    return normalized.endswith((".pyc", ".pyo", ".log"))


def tracked_changes(project):
    """Return every modified, staged, or untracked (non-ignored) source path."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"], cwd=project, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    if result.returncode:
        return ()
    paths = set()
    for line in result.stdout.splitlines():
        if len(line) <= 3:
            continue
        name = line[3:].strip()
        if " -> " in name:
            name = name.split(" -> ", 1)[1]
        if name and not is_runtime_artifact(name):
            paths.add(name)
    return tuple(sorted(paths))


def head_commit(project):
    """Return the current HEAD, so a role cannot hide changes in a commit."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=project, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def readonly_violation(project, before_paths, before_head):
    """Return a reason string if a read-only turn changed files or history."""
    head_after = head_commit(project)
    if before_head and head_after and before_head != head_after:
        return "changed git HEAD"
    after = tracked_changes(project)
    if after != before_paths:
        added = sorted(set(after) - set(before_paths))
        return "changed tracked files: " + ", ".join(added[:10])
    return None


# ---------------------------------------------------------------------------
# State and post-mortem
# ---------------------------------------------------------------------------

def save_state(state):
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(temporary, STATE_FILE)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1)


def clear_state():
    STATE_FILE.unlink(missing_ok=True)


def write_blocker_log(state):
    project = state.get("project", ".")
    with BLOCKER_LOG.open("w", encoding="utf-8") as handle:
        handle.write("# Multi-Chat Loop Blockers\n\n")
        handle.write("The pipeline stopped because it made no progress across three identical\n")
        handle.write("rounds, a read-only role changed tracked files, or GitHub was unavailable.\n\n")
        handle.write("## Run State\n")
        handle.write(f"- Mode: {state.get('mode', 'N/A')}\n")
        handle.write(f"- Hunts completed: {state.get('hunts', 'N/A')}\n")
        handle.write(f"- Clean streak: {state.get('clean_streak', 'N/A')}\n")
        handle.write(f"- Round: {state.get('round', 'N/A')}\n")
        handle.write(f"- Phase: {state.get('phase', 'N/A')}\n")
        handle.write(f"- Check exit code: {state.get('status', 'N/A')}\n")
        handle.write(f"- Consecutive identical rounds: {state.get('progress', {}).get('count', 'N/A')}\n")
        handle.write(f"- Tree fingerprint: {state.get('progress', {}).get('tree', 'N/A')}\n")
        handle.write(f"- Failure signature: {state.get('progress', {}).get('failure', 'N/A')}\n")
        handle.write(f"- Verified issues: {state.get('verified') or '(none)'}\n\n")
        handle.write("## Role Chats\n")
        for role, session in (state.get("sessions") or {}).items():
            handle.write(f"- {role}: {session}\n")
        handle.write("\n## Last Check Feedback\n```\n")
        handle.write((state.get("feedback") or "(none recorded)")[:4000])
        handle.write("\n```\n\n## Last Reviewer Verdict\n```\n")
        handle.write((state.get("last_review") or "(none recorded)")[:4000])
        handle.write("\n```\n\n## Git Status\n```\n")
        try:
            status = subprocess.run(
                ["git", "status", "--porcelain"], cwd=project, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            handle.write(status.stdout or "(clean working tree)\n")
        except (OSError, subprocess.SubprocessError):
            handle.write("Unable to capture git status\n")
        handle.write("```\n")


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def scout_prompt(task, issues_text, repo, verified, mode, hunt_number, required, area_name,
                 area_description, clean_streak=0, mandatory_improvement=False):
    repo_arg = f"--repo {repo}" if repo else ""
    verified_text = ", ".join(f"#{number}" for number in sorted(verified)) or "(none yet)"
    if mode == "defects":
        mode_text = (
            "DEFECT HUNT: find real bugs, failures, regressions, edge-case breakage, and minor "
            "inconveniences. Prefer evidence from code, tests, and read-only runtime checks."
        )
    else:
        mode_text = (
            "IMPROVEMENT HUNT: find high-leverage improvements across the whole app, not only the "
            "strategy. Cover the universe/discovery layer, UI/UX, performance, architecture, "
            "observability, tests, docs, security hardening, and developer experience. Do not refile "
            "defects that are already open."
        )
    return (
        "You are the Bug Scout for a Django trading application. You are the discovery engine: you "
        "find real defects and improvements and file them as well-tagged GitHub issues.\n"
        "You are strictly READ-ONLY: never edit, write, or create files in this repository, never "
        "change git state, and never fix anything. Use read/search/grep/git/gh and read-only test "
        "commands only. Never run a command that mutates the database, places an order, or writes to logs.\n\n"
        "TASK CONTEXT:\n" + base.task_digest(task) + "\n\n"
        "CURRENT MODE: " + mode + "\n" + mode_text + "\n\n"
        "DEEP AUDIT (the easy backlog is gone; assume something is still hiding):\n"
        "- Read every file in the focus area end to end, not just the obvious function, and trace every caller.\n"
        "- Take the three most dangerous inputs (missing, stale, concurrent) and follow them through every branch.\n"
        "- Run the most relevant existing test modules and try to construct a failing scenario in a scratch "
        "script outside the repo.\n"
        "- Check the last 30 commits touching this area for regressions or half-landed fixes.\n"
        "- Look one module away: the bug often lives in the caller, serializer, template, command or signal.\n"
        "- Report what you ruled out and why, not only what you found. A shallow pass is not acceptable.\n\n"
        "FEATURES AND IMPROVEMENTS (every hunt, both modes):\n"
        "- While auditing, note credible features, performance wins, UX/observability/docs improvements, and "
        "file the strongest one with type feature/enhancement/performance/ux/tech-debt/test/docs.\n"
        "- An improvement must be concrete, bounded and measurably better (or clearly valuable); no "
        "vague wishlists and no change that weakens V10.1, cash-only or security.\n"
        "- If an idea is unrealistic, would make the app worse, or conflicts with the invariants, do not "
        "leave it as work: add the `not-planned` label and close it as not planned with a one-line reason.\n"
        "- Never use `not-planned` for a real bug or failure; those stay open.\n\n"
        + ("MANDATORY THIS HUNT: before reporting, spend a dedicated pass looking for one concrete "
           "improvement in the focus area or an adjacent module, and file at least one with type "
           "feature/enhancement/performance/ux/tech-debt/test/docs. Defect hunting must not crowd "
           "this out. If you genuinely find none, write 'IMPROVEMENTS: none - <specific reason and "
           "the alternatives you considered>'.\n\n" if mandatory_improvement else "")
        + "HUNT " + str(hunt_number) + " OF " + str(required) + " | FOCUS AREA: " + area_name + "\n"
        + area_description + "\n\n"
        "OPEN GITHUB ISSUES RIGHT NOW (use this for dedup):\n" + issues_text + "\n\n"
        "ALREADY VERIFIED AS FIXED THIS RUN (do not refile): " + verified_text + "\n\n"
        "AUDIT STAGES (do all that apply, and follow evidence, not guesses):\n"
        "1. RECON: git status, recent commits, open issues, test baseline, entry points.\n"
        "2. STATIC: read the focus area's code paths and their callers; trace data and money flows.\n"
        "3. DYNAMIC: run targeted read-only tests or management commands that do not mutate real data.\n"
        "4. EDGE CASES: empty/missing/stale/malformed inputs, zero/negative values, weekends/holidays, "
        "pre-market/open/post-close, duplicate calls, retries, partial failures.\n"
        "5. CONCURRENCY: overlapping runs, locks, races, idempotency, stale state, cross-process behavior.\n"
        "6. INVARIANTS: V10.1 signal rules, SMA200 + 1.25% buffer, 20-day vol ladder, session-N close -> "
        "session-N+1 open, cash-only $0 margin debt, untracked artifacts.\n"
        "7. REGRESSION: check whether a previous fix regressed or a test hides the real behavior.\n"
        "8. IMPACT: decide severity and type from evidence, not vibes.\n\n"
        "TAGGING (mandatory for every new issue):\n"
        "- Exactly one severity label: critical | high | medium | low.\n"
        "- At least one type label: bug | failure | feature | enhancement | performance | security | ux | "
        "tech-debt | test | docs.\n"
        "- Triage: `not-planned` only on an idea you close as not planned; never on open work.\n"
        "- Optional area label: execution | broker | data | ui | strategy | universe | infra.\n"
        "Severity rubric:\n"
        "- critical: data loss/corruption, real-money order error (wrong side/qty, margin violation), "
        "security breach, startup crash, production outage, V10.1 invariant violation.\n"
        "- high: wrong trading behavior that can lose money or block trading, broken broker sync, stale "
        "data that changes signals, race producing duplicate/opposite orders, major UI breakage.\n"
        "- medium: incorrect but non-trading-critical behavior, edge-case failure, degraded UX, missing "
        "validation, a test gap that hides a real bug.\n"
        "- low: minor inconvenience, cosmetic issue, docs, small performance win.\n"
        "Type rubric:\n"
        "- bug: code does not match intended behavior. failure: runtime/test failure or crash.\n"
        "- feature: new capability. enhancement: improvement to existing behavior.\n"
        "- performance/security/ux/tech-debt/test/docs: as named.\n\n"
        "DEDUP RULES:\n"
        "- Compare every candidate with the open issues above and with recent commits.\n"
        "- Do not file duplicates. If an existing issue is incomplete, file only the distinct new defect.\n"
        "- If a defect is already fixed in the working tree but not verified, do not refile it; note it.\n\n"
        "FILING:\n"
        "Before filing, ensure any label you use exists:\n"
        "  " + str(gh_exe()) + " label create <name> --color <hex> --description \"<desc>\" --force\n"
        "Then file with:\n"
        "  " + str(gh_exe()) + " issue create " + repo_arg + " --title \"<concise title>\" "
        "--label \"<severity>,<type>[,<area>]\" --body \"<body>\"\n"
        "Body must include: symptom, exact reproduction commands, expected vs actual, root-cause "
        "hypothesis, affected files/functions, severity justification, and the regression test that "
        "would catch it. Be concise but specific enough that the Fixer can act without re-investigating.\n\n"
        "REPORT (end of turn, exactly these lines):\n"
        "MODE: " + mode + "\n"
        "HUNT: " + str(hunt_number) + " | CLEAN STREAK: " + str(clean_streak) + "/"
        + str(required) + " | AREA: " + area_name + "\n"
        "NEW: #<num> [severity,type] <title> (or 'NEW: none')\n"
        "IMPROVEMENTS: #<num> [type] <title> (or 'IMPROVEMENTS: none - <reason>')\n"
        "EXISTING: #<num> [severity,type] <title> worth fixing next (or 'EXISTING: none')\n"
        "EVIDENCE: the commands/tests you ran\n"
        "If nothing new: 'NEW: none' plus a one-line justification of what you checked and why it is clean."
    )


def fixer_prompt(task, scout_report, issues_text, feedback="", instruction=""):
    extra = ""
    if instruction:
        extra += "\nREVIEWER INSTRUCTION FOR THIS TURN:\n" + instruction + "\n"
    if feedback:
        extra += "\nGUARDED CHECK IS CURRENTLY FAILING:\n" + feedback + "\n"
    return (
        "You are the Fixer. Fix the highest-severity open issues first, root-cause only.\n"
        "Priority order is strict: critical -> high -> medium -> low; within a severity, oldest first. "
        "Do not start a lower-severity issue while a higher-severity one is still open and actionable.\n\n"
        "TASK CONTEXT:\n" + base.task_digest(task) + "\n\n"
        "SCOUT REPORT:\n" + (scout_report or "(none yet)") + "\n\n"
        "OPEN ISSUES (already sorted by severity; verified ones omitted):\n" + issues_text + "\n"
        + extra + "\n"
        "STAGES:\n"
        "1. TRIAGE: read the issue, reproduce the symptom, and state the confirmed root cause in one line.\n"
        "2. PLAN: choose the smallest cohesive change; list the files you will touch.\n"
        "3. FIX: edit application code/tests/UI. Never edit the harness folder " + str(HARNESS_DIR) + ".\n"
        "4. TEST: run the targeted regression test, the edge cases, and the full guarded suite.\n"
        "5. HARDEN: add a regression test that fails before the fix and passes after it.\n"
        "6. CLEANUP: remove temp artifacts; git status must show only intentional changes.\n"
        "7. REPORT: list issues addressed, files changed, commands/results, and what remains.\n\n"
        "RULES:\n"
        "- Preserve the locked invariants: Strategy V10.1 (QQQ/TQQQ/QLD/BIL; session-N close -> session-N+1 "
        "open; SMA200 + 1.25% buffer; 20-day vol ladder; cash-only, $0 margin debt).\n"
        "- Keep .env, db.sqlite3, tmp/, scratch/, .agents/ untracked; never mutate real user rows in tests.\n"
        "- No over-mocking, no weakened assertions, no fake prices/cash, no silent exception swallowing.\n"
        "- Never prefer RegT margin buying power; cash-only is mandatory.\n"
        "- Do not commit; leave changes in the working tree. Do not touch the harness folder.\n"
        "- If a fix regresses something, revert it and try a cleaner approach.\n\n"
        "End with a single line: FIXED: #<num>, #<num> (or FIXED: none)."
    )


def review_prompt(project, task, feedback, fixer_report, scout_report, claimed, changed, repeat):
    scope = "\n".join(changed[:40]) if changed else "(no working-tree changes detected)"
    diff_text = base.working_diff(project, changed)
    claimed_text = ", ".join(f"#{number}" for number in claimed) or "(none reported)"
    escalation = ""
    if repeat >= 3:
        escalation = (
            "\nThe same failure has repeated with no working-tree change. Do not repeat the previous "
            "instruction; either name a different concrete, test-backed fix or reply BLOCKED with the blocker.\n"
        )
    return (
        "You are an adversarial reviewer. Judge only the material below for THIS round; ignore unrelated "
        "code, old chat context, and speculation. Your job is to catch band-aids, regressions, and false "
        "DONE claims.\n\n"
        "CORE TASK (abridged):\n" + base.task_digest(task) + "\n\n"
        "SCOUT REPORT:\n" + (scout_report or "(none)") + "\n\n"
        "FIXER REPORT:\n" + (fixer_report or "(none)") + "\n\n"
        "ISSUES THE FIXER CLAIMS TO HAVE FIXED: " + claimed_text + "\n\n"
        "CHANGED OR UNTRACKED FILES TO INSPECT (do not re-review unrelated code):\n" + scope + "\n\n"
        "WORKING-TREE DELTA:\n" + diff_text + "\n\n"
        "EXACT CONTROLLER CHECK OUTPUT:\n" + CHECK + "\n" + feedback + "\n"
        + escalation +
        "REVIEW CHECKLIST:\n"
        "1. Root cause: does the diff fix the cause, not just the symptom?\n"
        "2. Regression test: is there a test that would fail before and pass after?\n"
        "3. Invariants: V10.1 signal, SMA200+buffer, vol ladder, session timing, cash-only $0 margin intact?\n"
        "4. Shortcuts: any over-mocking, weakened assertions, fake prices/cash, swallowed exceptions, "
        "or hidden production behavior?\n"
        "5. Labels: are the issue severity/type labels accurate?\n"
        "6. Scope: is the diff focused, free of temp artifacts, secrets, and unrelated churn?\n"
        "7. Regressions: did this change break any other path or test?\n"
        "8. Evidence: do the claimed test commands actually pass?\n\n"
        "Reply DONE only when every claimed issue is genuinely fixed, the check passes, and the diff is "
        "clean. If work remains, reply with only the next actionable prompt for the Fixer. If a permission "
        "or data blocker prevents completion, reply BLOCKED: followed by the specific blocker."
    )


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

def scout_issue_text(numbers, issues, error):
    if numbers is None:
        return error or "(GitHub unavailable)"
    if not issues:
        return "(no open issues)"
    return format_issues(issues, set())


def run_loop(project, task, iterations, resume=None, repo=None,
             clean_streak_required=CLEAN_STREAK_DEFAULT):
    project = Path(project)
    state = resume or {
        "project": str(project),
        "task": task,
        "repo": None,
        "round": 1,
        "phase": "scout",
        "mode": "defects",
        "hunt_index": 0,
        "hunts": 0,
        "clean_streak": 0,
        "sessions": {},
        "verified": [],
        "prompt": "",
        "fix_instruction": "",
        "scout_report": "",
        "fixer_report": "",
        "claimed": [],
        "feedback": "",
        "status": None,
        "progress": {},
        "last_review": "",
        "gh_failures": 0,
    }
    task = state["task"]
    sessions = state.setdefault("sessions", {})
    for role in ROLE_INFO:
        if not sessions.get(role):
            sessions[role] = "ses_" + uuid.uuid4().hex
    repo = state.get("repo") or repo or gh_repo(project)
    state["repo"] = repo
    state.setdefault("mode", "defects")
    state.setdefault("hunt_index", 0)
    state.setdefault("hunts", 0)
    state.setdefault("clean_streak", 0)
    verified = {int(number) for number in state.get("verified") or []}
    start_hunts = state["hunts"]

    if not state.get("labels_ready"):
        ensure_labels(project, repo)
        state["labels_ready"] = True
        save_state(state)

    while True:
        phase = state["phase"]

        # Hard-stop guard: a previously tripped run stays stopped on resume
        # unless the working tree actually changed.
        saved = state.get("progress") or {}
        if (saved.get("count", 0) >= CIRCUIT_BREAKER_THRESHOLD and saved.get("tree")
                and state.get("status") not in (0, None)):
            if base.tree_fingerprint(project) == saved.get("tree"):
                print("\nCircuit breaker: the saved run is still stagnant; not resuming.", flush=True)
                write_blocker_log(state)
                print(f"See {BLOCKER_LOG.name}; fix the cause, then start again.", flush=True)
                return 2
            state["progress"] = {}

        if phase == "scout":
            if iterations is not None and state["hunts"] - start_hunts >= iterations:
                print("\nHunt limit reached. Start the launcher again to resume this run.", flush=True)
                save_state(state)
                return 1

            mode = state.get("mode", "defects")
            hunt_index = state.get("hunt_index", 0)
            area_name, area_description = HUNT_AREAS[hunt_index % len(HUNT_AREAS)]
            hunt_number = state.get("hunts", 0) + 1
            print(f"\n--- Hunt {hunt_number} | mode: {mode} | "
                  f"clean streak: {state.get('clean_streak', 0)}/{clean_streak_required} | "
                  f"area: {area_name} ---", flush=True)
            save_state(state)

            numbers_before, issues_before, error_before = fetch_issues(project, repo)
            issues_text = scout_issue_text(numbers_before, issues_before, error_before)
            before = tracked_changes(project)
            head_before = head_commit(project)
            _, summary = role_turn(
                project, "scout",
                scout_prompt(task, issues_text, repo, verified, mode, hunt_number,
                             clean_streak_required, area_name, area_description,
                             state.get("clean_streak", 0)),
                sessions["scout"], "Bug Scout",
            )
            violation = readonly_violation(project, before, head_before)
            if violation:
                print(f"\nREAD-ONLY VIOLATION: Scout {violation}", flush=True)
                state["feedback"] = "Scout " + violation
                save_state(state)
                write_blocker_log(state)
                return 1
            state["scout_report"] = summary
            state["hunts"] = hunt_number
            state["hunt_index"] = hunt_index + 1
            numbers_after, issues_after, error_after = fetch_issues(project, repo)
            if numbers_after is None:
                state["gh_failures"] = state.get("gh_failures", 0) + 1
                print(f"GitHub unavailable ({state['gh_failures']}/3): {error_after}", flush=True)
                if state["gh_failures"] >= 3:
                    state["feedback"] = "GitHub issue tracking unavailable: " + str(error_after)
                    save_state(state)
                    write_blocker_log(state)
                    return 1
                save_state(state)
                continue
            state["gh_failures"] = 0
            new_numbers = (numbers_after - numbers_before
                           if numbers_before is not None else None)
            if new_numbers:
                state["clean_streak"] = 0
                print("Scout filed new issue(s): "
                      + ", ".join(f"#{number}" for number in sorted(new_numbers)), flush=True)
            else:
                state["clean_streak"] = state.get("clean_streak", 0) + 1
                print(f"Scout filed no new issues (clean streak "
                      f"{state['clean_streak']}/{clean_streak_required}).", flush=True)

            if state["clean_streak"] >= clean_streak_required:
                if state.get("mode") == "defects":
                    state["mode"] = "improvements"
                    state["clean_streak"] = 0
                    state["hunt_index"] = 0
                    print(f"\n{clean_streak_required} clean defect hunts. Switching to "
                          "IMPROVEMENT hunting across the whole app.", flush=True)
                else:
                    open_unverified = (numbers_after - verified
                                       if numbers_after is not None else None)
                    if open_unverified is not None and not open_unverified:
                        print(f"\n{clean_streak_required} clean improvement hunts and every open "
                              "issue is verified. Stopping cleanly.", flush=True)
                        clear_state()
                        return 0

            open_unverified = (numbers_after - verified
                               if numbers_after is not None else None)
            if open_unverified:
                state["phase"] = "fixer"
                state["fix_instruction"] = ""
            else:
                # Nothing to fix: hunt again immediately instead of burning a
                # fixer/reviewer cycle on an empty backlog.
                state["phase"] = "scout"
            save_state(state)
            continue

        if phase == "fixer":
            print(f"\n--- Round {state['round']} | fixer ---", flush=True)
            save_state(state)
            numbers, issues, error = fetch_issues(project, repo)
            if numbers is None:
                issues_text = (error or "(GitHub unavailable)") + \
                    "\nWork from the scout report and the failing check instead."
            else:
                issues_text = format_issues(issues, verified)
            prompt = fixer_prompt(
                task, state.get("scout_report", ""), issues_text,
                state.get("feedback", "") if state.get("status") else "",
                state.get("fix_instruction", ""),
            )
            head_before = head_commit(project)
            _, summary = role_turn(project, "fixer", prompt, sessions["fixer"], "Fixer")
            if head_before and head_commit(project) != head_before:
                print("\nSTOPPED: Fixer changed git HEAD; the reviewer needs the working-tree diff.",
                      flush=True)
                state["feedback"] = "Fixer committed changes; commits are not supported."
                save_state(state)
                write_blocker_log(state)
                return 1
            state["fixer_report"] = summary
            state["claimed"] = sorted(claimed_issues(summary))
            state["fix_instruction"] = ""
            print("\nRunning project checks...", flush=True)
            status, output = base.check(project, CHECK)
            print(f"Check exit code: {status}", flush=True)
            feedback = base.failure_summary(status, output)
            print(feedback, flush=True)
            fingerprint = base.tree_fingerprint(project) if status else None
            failure_hash = hashlib.sha256(
                (str(status) + "\0" + feedback).encode("utf-8", errors="replace")
            ).hexdigest()
            previous = state.get("progress") or {}
            count = (previous.get("count", 0) + 1
                     if fingerprint and previous.get("tree") == fingerprint
                     and previous.get("failure") == failure_hash else 1)
            progress = {"tree": fingerprint, "failure": failure_hash, "count": count} if status else {}
            state["status"] = status
            state["feedback"] = feedback
            state["progress"] = progress
            state["phase"] = "reviewer"
            save_state(state)
            if status and fingerprint and count >= CIRCUIT_BREAKER_THRESHOLD:
                print(f"\nCircuit breaker triggered: {count} consecutive identical failures "
                      "with no working-tree changes.", flush=True)
                write_blocker_log(state)
                print(f"Post-mortem written to {BLOCKER_LOG.name}; exiting with code 2.", flush=True)
                return 2
            continue

        # reviewer
        print(f"\n--- Round {state['round']} | reviewer ---", flush=True)
        prompt = review_prompt(
            project, task, state.get("feedback", ""), state.get("fixer_report", ""),
            state.get("scout_report", ""), state.get("claimed") or [],
            base.changed_paths(project), state.get("progress", {}).get("count", 0),
        )
        state["review_prompt"] = prompt
        save_state(state)
        before = tracked_changes(project)
        head_before = head_commit(project)
        _, verdict = role_turn(project, "reviewer", prompt, sessions["reviewer"],
                               f"Review of round {state['round']}")
        violation = readonly_violation(project, before, head_before)
        if violation:
            print(f"\nREAD-ONLY VIOLATION: Reviewer {violation}", flush=True)
            state["feedback"] = "Reviewer " + violation
            save_state(state)
            write_blocker_log(state)
            return 1
        state["last_review"] = verdict
        one_line = " ".join(verdict.split())
        print(f"\nReviewer verdict: {one_line[:300]}{'...' if len(one_line) > 300 else ''}", flush=True)
        if verdict.startswith("BLOCKED:"):
            print("Stopped at a blocker. Resume after it is resolved.", flush=True)
            save_state(state)
            return 1
        if verdict.strip() == "DONE":
            if state.get("status") == 0:
                verified |= {int(number) for number in state.get("claimed") or []}
                state["verified"] = sorted(verified)
                state["round"] += 1
                state["phase"] = "scout"
                state["fixer_report"] = ""
                state["scout_report"] = ""
                state["prompt"] = ""
                save_state(state)
                print("\nCycle verified. Hunting again...", flush=True)
                continue
            state["phase"] = "fixer"
            state["fix_instruction"] = (
                "The reviewer marked DONE but the guarded check is failing. Fix the failing check."
            )
            save_state(state)
            continue
        # Not DONE: the Fixer continues with the reviewer's instruction.
        state["phase"] = "fixer"
        state["fix_instruction"] = verdict
        save_state(state)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class _Tee:
    """Write to the console and the run log at once; never fail on a dead console."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for stream in self.streams:
            try:
                stream.write(data)
                stream.flush()
            except Exception:
                pass
        return len(data)

    def flush(self):
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def install_log():
    handle = LOG_FILE.open("w", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.stdout, handle)
    sys.stderr = _Tee(sys.stderr, handle)
    return handle


def main():
    install_log()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--iterations", type=int, default=None,
                        help="Maximum number of Scout hunts in this launch; default unlimited")
    parser.add_argument("--clean-streak", type=int, default=CLEAN_STREAK_DEFAULT,
                        help="Consecutive clean hunts required per mode before advancing "
                             "(default: 20)")
    parser.add_argument("--task-file", type=str, default=None,
                        help="Read the task from a file instead of the interactive prompt")
    parser.add_argument("--resume", action="store_true",
                        help="Resume the saved multi-chat run without prompting")
    parser.add_argument("--repo", type=str, default=None,
                        help="GitHub owner/repo used for issue filing (default: origin remote)")
    args = parser.parse_args()
    if args.iterations is not None and args.iterations < 1:
        parser.error("--iterations must be positive")
    if args.clean_streak < 1:
        parser.error("--clean-streak must be positive")
    if not OPENCODE.is_file():
        parser.error(f"OpenCode CLI not found: {OPENCODE}")
    if not Path(args.project, "manage.py").is_file():
        parser.error(f"Django project not found: {args.project}")

    saved = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.is_file() else None
    if saved and saved.get("project") != str(args.project):
        parser.error("Saved run belongs to a different project")
    if args.resume and not saved:
        parser.error("No saved multi-chat run exists")

    resume = args.resume
    if args.task_file:
        try:
            task = base.load_task_from_file(args.task_file)
        except (OSError, FileNotFoundError) as exc:
            parser.error(str(exc))
        resume = False
    elif saved and not resume:
        choice = input("Press Enter to resume the saved multi-chat run, "
                       "or type NEW to start a different task:\n> ").strip().lower()
        if choice not in ("", "new"):
            parser.error("Enter NEW or press Enter")
        resume = not choice
        task = saved["task"] if resume else base.get_task_interactive()
    else:
        task = saved["task"] if resume else base.get_task_interactive()

    if not task:
        parser.error("A task is required; nothing was started")
    repo = args.repo or (saved or {}).get("repo") or gh_repo(args.project)
    print(f"\nProject: {args.project}\n"
          f"Roles: Scout / Fixer / Reviewer\n"
          f"Model: {MODEL}\n"
          f"Check: guarded {CHECK}\n"
          f"Repo: {repo or '(none)'}\n"
          f"Hunt limit: {args.iterations if args.iterations is not None else 'none'}\n"
          f"Clean streak per mode: {args.clean_streak}", flush=True)
    try:
        return run_loop(args.project, task, args.iterations,
                        resume=saved if resume else None, repo=repo,
                        clean_streak_required=args.clean_streak)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"\nStopped: {exc}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("\nStopped by user.", flush=True)
        return 130


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--job-child":
        sys.exit(job_child(int(sys.argv[2]), sys.argv[3:]))
    sys.exit(main())
