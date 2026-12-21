"""Run the Scout, Fixer and Reviewer chats concurrently in isolated worktrees.

Layout
------
* ``K:\\...\\Algorithmic-trading-in-python`` (the main checkout) is the Fixer's
  workspace.  It stays on branch ``loop/fixer``.
* ``K:\\...\\Algorithmic-trading-in-python.loop\\scout`` is a detached worktree
  pinned to the last verified ``loop/integration`` commit.  The Scout audits it
  read-only.
* ``K:\\...\\Algorithmic-trading-in-python.loop\\review`` is a detached worktree
  checked out at the exact commit under review.  The Reviewer tests it
  read-only.

Flow
----
1. The Fixer fixes issues by severity in the main checkout.  After every turn
   the controller snapshots the working tree as a commit on ``loop/fixer``
   (never the agent itself).
2. The Reviewer checks out the newest Fixer commit into the review worktree,
   runs the guarded Django check on that frozen snapshot, then adversarially
   reviews the diff.  If the check passes and it replies ``DONE``, the
   controller fast-forwards ``loop/integration`` to that commit and closes the
   issues named in the commit trailer.
3. The Scout keeps hunting against the latest verified integration commit.
   Because it never sees half-finished Fixer code, its findings are stable.

The three roles run as threads, each driving its own long-lived OpenCode chat.
A batch that fails review is never merged; the Fixer's next commit supersedes
it, so rejected work cannot leak into the integration branch.
"""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tempfile
import traceback
import uuid

import mission_checks
import opencode_multi_loop as multi
import opencode_review_loop as base

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------

MAIN_PROJECT = Path(base.PROJECT)
HARNESS_DIR = Path(__file__).resolve().parent
STATE_FILE = HARNESS_DIR / "concurrent-loop-state.json"
SEED_STATE = HARNESS_DIR / "multi-loop-state.json"
TASK_FILE = HARNESS_DIR / "Multi-chat task.txt"
LOG_FILE = HARNESS_DIR / "OpenCode concurrent output.txt"
BLOCKER_LOG = HARNESS_DIR / "concurrent-loop-blockers.md"
ROLE_LOG_FILES = {
    "scout": HARNESS_DIR / "Concurrent scout output.txt",
    "fixer": HARNESS_DIR / "Concurrent fixer output.txt",
    "reviewer": HARNESS_DIR / "Concurrent reviewer output.txt",
}

WORKTREE_ROOT = MAIN_PROJECT.parent / (MAIN_PROJECT.name + ".loop")
SCOUT_WT = WORKTREE_ROOT / "scout"
REVIEW_WT = WORKTREE_ROOT / "review"

BRANCH_INTEGRATION = "loop/integration"
BRANCH_FIXER = "loop/fixer"

MODEL = base.MODEL
CHECK = base.CHECK
CLEAN_STREAK_DEFAULT = 20
TURN_TIMEOUT = 90 * 60          # a normal free-model turn is 30-50 minutes
CHECK_TIMEOUT = 25 * 60        # a hung gate fails fast instead of blocking an hour
GIT_TIMEOUT = 180
RETRY_WAIT = 15
KNOWN_FLAKY = ("test_lock_is_exclusive_across_real_os_processes",
               "test_manual_order_endpoint_returns_409_when_lock_is_held",
               "test_lock_namespace_is_scoped_to_the_database",
               "test_test_runtime_lock_namespace_is_per_process")
MAX_REJECTIONS = 10             # consecutive rejections before the breaker trips
ROTATE_AFTER = int(os.environ.get("LOOP_ROTATE_AFTER", "0"))  # 0 = never replace a chat
MAX_EMPTY_BATCHES = 3
CHAT_RULE = (
    "CHAT IDENTITY: you are continuing the SAME chat as your previous turn. Never create, "
    "fork, rename, or switch to another session/chat, and never ask anyone to do so. "
    "Everything you need is in this conversation and on disk.\n\n"
)

STOP_EVENT = threading.Event()
STATE_LOCK = threading.RLock()
RUNNERS = []
TURN_LOCK = threading.Lock()
TURN_STATE = {"scout": False, "fixer": False, "reviewer": False}
ISSUE_CACHE = {"time": 0.0, "value": (None, [], None)}
ISSUE_CACHE_TTL = 30


# ---------------------------------------------------------------------------
# Console + per-role transcripts
# ---------------------------------------------------------------------------

class Console:
    """Thread-safe console + combined log writer."""

    def __init__(self, path):
        self._lock = threading.RLock()
        self._handle = path.open("a", encoding="utf-8", buffering=1)

    def emit(self, text, role=None):
        prefix = f"[{role}] " if role else ""
        with self._lock:
            for line in str(text).splitlines() or [""]:
                out = prefix + line
                try:
                    print(out, flush=True)
                except Exception:
                    pass
                try:
                    self._handle.write(out + "\n")
                    self._handle.flush()
                except Exception:
                    pass


CONSOLE = Console(LOG_FILE)
ROLE_LOGS = {role: path.open("a", encoding="utf-8", buffering=1)
             for role, path in ROLE_LOG_FILES.items()}


def role_log(role, text):
    handle = ROLE_LOGS.get(role)
    if handle is None:
        return
    try:
        handle.write(text)
        handle.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def git(project, *args, check=True, timeout=GIT_TIMEOUT):
    result = subprocess.run(
        ["git", *args], cwd=str(project), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if check and result.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {project}: "
            f"{(result.stderr or result.stdout).strip()[-1000:]}")
    return result


def branch_exists(name):
    result = git(MAIN_PROJECT, "rev-parse", "--verify", "--quiet",
                 f"refs/heads/{name}", check=False)
    return result.returncode == 0


def rev(name):
    result = git(MAIN_PROJECT, "rev-parse", name, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


MUTEX_HANDLE = None


def acquire_single_instance():
    """Hold a per-session named mutex so two controllers cannot run at once.

    The handle is intentionally kept for the life of the process; Windows
    releases the mutex when the process exits, so a crashed run never blocks
    the next launch.
    """
    global MUTEX_HANDLE
    digest = hashlib.sha1(str(MAIN_PROJECT).lower().encode("utf-8")).hexdigest()[:12]
    if os.name != "nt":
        import fcntl
        path = Path(tempfile.gettempdir()) / f"opencode-loop-{digest}.lock"
        handle = path.open("w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        MUTEX_HANDLE = handle
        return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.CreateMutexW(None, False, f"Local\\opencode-loop-{digest}")
    if not handle:
        # If the check itself fails, prefer running over refusing to start.
        return True
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel.CloseHandle(handle)
        return False
    MUTEX_HANDLE = handle
    return True


def integration_sha():
    return rev(BRANCH_INTEGRATION)


def fixer_tip():
    return rev(BRANCH_FIXER)


def current_branch(project):
    return git(project, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()


def update_worktree(path, sha):
    """Force a detached worktree to an exact commit, discarding stray edits."""
    git(path, "checkout", "--detach", "--force", sha)
    git(path, "clean", "-qfd", check=False)


def prepare_worktree(path):
    env = MAIN_PROJECT / ".env"
    if env.is_file() and not (path / ".env").exists():
        shutil.copy2(env, path / ".env")
    for sub in ("logs", "data", "tmp", "scratch"):
        (path / sub).mkdir(parents=True, exist_ok=True)


def ensure_worktree(path, sha):
    if path.is_dir() and git(path, "rev-parse", "--is-inside-work-tree",
                             check=False).returncode == 0:
        prepare_worktree(path)
        return
    if path.exists():
        # A stale/partial directory that git no longer tracks: only remove it
        # when it is empty, so we never delete a user's files.
        if any(path.iterdir()):
            raise RuntimeError(f"Worktree path exists but is not a git worktree: {path}")
        path.rmdir()
    path.parent.mkdir(parents=True, exist_ok=True)
    git(MAIN_PROJECT, "worktree", "add", "--detach", str(path), sha)
    prepare_worktree(path)


def changed_paths_between(a, b):
    result = git(MAIN_PROJECT, "diff", "--name-only", a, b, check=False)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()][:60]


MAX_DIFF_CHARS = 14000


def diff_between(a, b):
    stat = git(MAIN_PROJECT, "diff", "--stat", a, b, check=False).stdout.strip()
    body = git(MAIN_PROJECT, "diff", "--no-color", a, b, check=False).stdout.strip()
    if len(body) > MAX_DIFF_CHARS:
        body = body[:MAX_DIFF_CHARS].rstrip() + "\n...[diff truncated]"
    parts = []
    if stat:
        parts.append("git diff --stat:\n" + stat)
    if body:
        parts.append("Diff:\n" + body)
    return "\n\n".join(parts) or "(no diff)"


ISSUE_TRAILER = re.compile(r"(?i)^\s*(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\b")
ACCEPT_LINE = re.compile(r"(?im)^\s*ACCEPT\s*:\s*([^\n]*)")
REJECT_LINE = re.compile(r"(?im)^\s*REJECT\s*:")


def parse_partial_verdict(verdict, claimed):
    """Return ``(accepted, instruction)`` for an ACCEPT/REJECT reply, else ``None``.

    The Reviewer may sign off the issues it verified while sending the rest
    back, so one hard defect cannot hold a whole batch hostage.
    """
    match = ACCEPT_LINE.search(verdict or "")
    if not match:
        return None
    accepted = {int(number) for number in re.findall(r"#(\d+)", match.group(1))}
    accepted &= {int(number) for number in claimed}
    reject = REJECT_LINE.search(verdict or "")
    instruction = verdict[reject.end():].strip() if reject else (verdict or "").strip()
    return accepted, instruction


SKIP_ADDITION = re.compile(
    r"(?im)^\+.*(?:@unittest\.skip|@skip\b|expectedFailure|mark\.skip|mark\.xfail|self\.skipTest)")


def disabled_test_additions(diff_text):
    """Count newly added skip/xfail/expectedFailure lines in a diff."""
    return len(SKIP_ADDITION.findall(diff_text or ""))


def issues_in_range(a, b):
    """Issue numbers named by ``Fixes/Closes/Resolves #n`` in a commit range."""
    if not a or not b or a == b:
        return set()
    result = git(MAIN_PROJECT, "log", "--format=%B", f"{a}..{b}", check=False)
    if result.returncode:
        return set()
    found = set()
    for line in result.stdout.splitlines():
        if ISSUE_TRAILER.match(line):
            found |= {int(number) for number in re.findall(r"#(\d+)", line)}
    return found


def raw_runtime_paths():
    result = git(MAIN_PROJECT, "status", "--porcelain", check=False)
    paths = []
    for line in result.stdout.splitlines():
        if len(line) <= 3:
            continue
        name = line[3:].strip()
        if " -> " in name:
            name = name.split(" -> ", 1)[1]
        if multi.is_runtime_artifact(name):
            paths.append(name)
    return paths


def commit_batch(state, claimed):
    """Snapshot the Fixer's working tree as a batch commit on loop/fixer."""
    runtime = raw_runtime_paths()
    git(MAIN_PROJECT, "add", "-A")
    if runtime:
        # Never commit test/run artifacts even if they slip past .gitignore.
        git(MAIN_PROJECT, "reset", "-q", "HEAD", "--", *runtime, check=False)
    staged = git(MAIN_PROJECT, "diff", "--cached", "--name-only", check=False).stdout.strip()
    if not staged:
        return None, []
    state["batch_number"] = state.get("batch_number", 0) + 1
    message = f"loop: batch {state['batch_number']}"
    if claimed:
        message += "\n\nFixes " + ", ".join(f"#{number}" for number in sorted(claimed))
    git(MAIN_PROJECT, "-c", "user.name=KazTwT",
        "-c", "user.email=323336409+KazTwT@users.noreply.github.com", "commit", "-m", message)
    sha = rev("HEAD")
    return sha, staged.splitlines()


# ---------------------------------------------------------------------------
# Guarded check
# ---------------------------------------------------------------------------

RAN_TESTS = re.compile(r"(?m)^Ran (\d+) tests? in ")


def test_count_from(text):
    match = RAN_TESTS.search(text or "")
    return int(match.group(1)) if match else None


def guarded_check(project_dir, floor=0):
    """Run check + migrations + tests from ``project_dir`` with the main venv."""
    python = MAIN_PROJECT / ".venv" / (
        Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    )
    if not python.is_file():
        python = Path(sys.executable)
    guard = HARNESS_DIR / "offline_test_guard.py"
    lines = []
    failed = False
    count = None
    guard_env = dict(os.environ)
    if os.environ.get("LOOP_TEST_TARGETS"):
        guard_env["GUARD_TEST_TARGETS"] = os.environ["LOOP_TEST_TARGETS"]
    for mode in ("check", "migrations", "test"):
        try:
            result = subprocess.run(
                [str(python), str(guard), str(project_dir), mode],
                cwd=str(project_dir), stdin=subprocess.DEVNULL, env=guard_env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", timeout=CHECK_TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            code, text = result.returncode, result.stdout
        except subprocess.TimeoutExpired as exc:
            code = -9
            text = (exc.stdout or "") + f"\n[guarded {mode} timed out after {CHECK_TIMEOUT}s]"
        if mode == "test":
            count = test_count_from(text)
            if code == 0 and count is not None and floor and count < floor:
                code = 1
                text += (f"\n[test count dropped: {count} tests run, floor is {floor}; "
                         "tests were deleted or disabled]")
        lines.append(f"{mode}: {'PASSED' if code == 0 else 'FAILED'} (exit {code})")
        if mode == "test" and count is not None:
            lines.append(f"tests run: {count}")
        if code:
            lines.extend(mission_checks.failure_digest(text))
        failed |= code != 0
    return int(failed), "\n".join(lines), count


def only_known_flaky(output):
    failures = re.findall(r"(?m)^(?:FAIL|ERROR): (\S+)", output)
    return bool(failures) and all(
        any(name in failure for name in KNOWN_FLAKY) for failure in failures)


def reviewer_check(project_dir, floor=0):
    """Guarded check with one retry for the timing-sensitive lock test."""
    status, output, count = guarded_check(project_dir, floor)
    if status and only_known_flaky(output):
        if os.name != "nt":
            # These exercise Windows cross-process lock semantics and cannot
            # pass on a POSIX runner; the Windows gate still covers them.
            output += ("\n(note: Windows-only cross-process lock tests are "
                       "excluded from this runner's gate)")
            return 0, output, count
        CONSOLE.emit("gate failed only on the timing-sensitive cross-process lock "
                     "test; retrying once", role="reviewer")
        status, output, count = guarded_check(project_dir, floor)
        if status == 0:
            output += "\n(note: the first run flaked on the cross-process lock test)"
    return status, output, count


# ---------------------------------------------------------------------------
# Windows job runner (killable from the supervisor)
# ---------------------------------------------------------------------------

class JobRunner:
    def __init__(self, role):
        self.role = role
        self._lock = threading.Lock()
        self._job = None
        self._proc = None
        self._kernel = base.windows_api() if os.name == "nt" else None

    def _run_posix(self, command, cwd, env, line_callback, timeout):
        proc = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", start_new_session=True,
        )
        with self._lock:
            self._proc = proc
        timer = None
        if timeout:
            timer = threading.Timer(timeout, self.kill)
            timer.daemon = True
            timer.start()
        collected = []
        try:
            for line in proc.stdout:
                collected.append(line)
                if line_callback is not None:
                    line_callback(line)
            proc.wait()
            return subprocess.CompletedProcess(command, proc.returncode,
                                               "".join(collected), "")
        finally:
            if timer:
                timer.cancel()
            with self._lock:
                self._proc = None
            try:
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, OSError):
                self.kill()

    def run(self, command, cwd, env, line_callback, timeout=TURN_TIMEOUT):
        if os.name != "nt":
            return self._run_posix(command, cwd, env, line_callback, timeout)
        job = self._kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = base.ExtendedLimit()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self._kernel.SetInformationJobObject(job, 9, ctypes.byref(limits),
                                                    ctypes.sizeof(limits)):
            self._kernel.CloseHandle(job)
            raise ctypes.WinError(ctypes.get_last_error())
        os.set_handle_inheritable(job, True)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [job]}
        proc = None
        try:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--job-child",
                 str(job), *command],
                cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", startupinfo=startup,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        finally:
            os.set_handle_inheritable(job, False)
        with self._lock:
            self._job = job
            self._proc = proc
        timer = None
        if timeout:
            timer = threading.Timer(timeout, self.kill)
            timer.daemon = True
            timer.start()
        collected = []
        try:
            for line in proc.stdout:
                collected.append(line)
                if line_callback is not None:
                    line_callback(line)
            proc.wait()
            return subprocess.CompletedProcess(command, proc.returncode,
                                               "".join(collected), "")
        finally:
            if timer:
                timer.cancel()
            with self._lock:
                still_ours = self._job is job
                self._job = None
                self._proc = None
            # If kill() already closed the handle, do not close it twice.
            if still_ours:
                try:
                    self._kernel.CloseHandle(job)
                except Exception:
                    pass
            try:
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass

    def kill(self):
        with self._lock:
            job, proc = self._job, self._proc
            self._job = self._proc = None
        if os.name != "nt":
            if proc is not None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    try:
                        proc.kill()
                    except OSError:
                        pass
            return
        if job:
            try:
                self._kernel.CloseHandle(job)
            except Exception:
                pass
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass


def job_child(handle, command):
    kernel = base.windows_api()
    if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)
    return subprocess.call(command)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def save_state(state):
    with STATE_LOCK:
        temporary = STATE_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(temporary, STATE_FILE)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1)


def update_state(state, **values):
    with STATE_LOCK:
        state.update(values)
        save_state(state)


def load_state():
    if STATE_FILE.is_file():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    seed = {}
    if SEED_STATE.is_file():
        seed = json.loads(SEED_STATE.read_text(encoding="utf-8"))
    task = seed.get("task") or (TASK_FILE.read_text(encoding="utf-8-sig").strip()
                                if TASK_FILE.is_file() else "")
    return {
        "project": str(MAIN_PROJECT),
        "task": task,
        "repo": seed.get("repo"),
        "sessions": seed.get("sessions") or {},
        "role_turns": seed.get("role_turns") or {},
        "mode": seed.get("mode", "defects"),
        "hunt_index": seed.get("hunt_index", 0),
        "hunts": seed.get("hunts", 0),
        "clean_streak": seed.get("clean_streak", 0),
        "verified": seed.get("verified") or [],
        "round": seed.get("round", 1),
        "gh_failures": 0,
        "scout_report": seed.get("scout_report", ""),
        "fixer_report": seed.get("fixer_report", ""),
        "claimed": seed.get("claimed") or [],
        "feedback": seed.get("feedback", ""),
        "status": seed.get("status"),
        "last_review": seed.get("last_review", ""),
        "defect_streak_done": False,
        "improvement_streak_done": False,
        "last_reviewed": None,
        "pending_feedback": None,
        "pending_close": [],
        "pending_push": [],
        "last_push": 0.0,
        "push_retry_after": 0.0,
        "no_progress": 0,
        "rejections": 0,
        "batch_number": 0,
        "stop_reason": "",
        "done": False,
        "started": time.time(),
    }


def write_blocker_log(state):
    with BLOCKER_LOG.open("w", encoding="utf-8") as handle:
        handle.write("# Concurrent Pipeline Blockers\n\n")
        handle.write("The pipeline stopped before the run was complete.\n\n")
        handle.write("## Run State\n")
        for key in ("mode", "hunts", "clean_streak", "round", "stop_reason",
                    "batch_number", "rejections", "no_progress"):
            handle.write(f"- {key}: {state.get(key)}\n")
        handle.write(f"- verified: {state.get('verified') or '(none)'}\n")
        handle.write(f"- integration: {integration_sha()}\n")
        handle.write(f"- fixer tip: {fixer_tip()}\n")
        handle.write("\n## Role Chats\n")
        for role, session in (state.get("sessions") or {}).items():
            handle.write(f"- {role}: {session}\n")
        handle.write("\n## Last Reviewer Verdict\n```\n")
        handle.write((state.get("last_review") or "(none)")[:4000])
        handle.write("\n```\n\n## Pending Feedback\n```\n")
        handle.write(json.dumps(state.get("pending_feedback"), indent=2)[:4000])
        handle.write("\n```\n\n## Git Status (main)\n```\n")
        handle.write(git(MAIN_PROJECT, "status", "--porcelain", check=False).stdout)
        handle.write("```\n\n## Recent Commits\n```\n")
        handle.write(git(MAIN_PROJECT, "log", "--oneline", "-12", check=False).stdout)
        handle.write("```\n")


# ---------------------------------------------------------------------------
# Issue helpers
# ---------------------------------------------------------------------------

def issue_lines(issues, exclude):
    visible = [issue for issue in issues if int(issue["number"]) not in exclude]
    if not visible:
        return "(no actionable unverified issues)"
    visible.sort(key=lambda issue: (multi.issue_severity(issue), int(issue["number"])))
    return "\n".join(
        f"#{issue['number']} [{', '.join(sorted(multi.issue_labels(issue))) or 'unlabeled'}] "
        f"{issue['title']}"
        for issue in visible)


def issue_list_text(numbers):
    return ", ".join(f"#{number}" for number in sorted(numbers)) or "(none)"


def close_issue(state, number):
    repo = state.get("repo")
    command = [str(multi.gh_exe()), "issue", "close", str(number),
               "--comment", "Verified by the concurrent pipeline: the guarded check "
                            "passed on the frozen commit and the Reviewer signed off."]
    if repo:
        command += ["--repo", repo]
    try:
        result = subprocess.run(
            command, cwd=str(MAIN_PROJECT), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        CONSOLE.emit(f"could not close #{number}: {exc}", role="reviewer")
        return False
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        CONSOLE.emit(f"could not close #{number}: "
                     f"{detail[-1] if detail else result.returncode}", role="reviewer")
        return False
    CONSOLE.emit(f"closed #{number}", role="reviewer")
    return True


def retry_pending_close(state):
    pending = list(state.get("pending_close") or [])
    if not pending:
        return
    remaining = []
    for number in pending:
        if not close_issue(state, number):
            remaining.append(number)
    with STATE_LOCK:
        state["pending_close"] = sorted(set(remaining))
        save_state(state)


def push_branches(state, *branches):
    """Mirror the controller-owned branches to origin; never abort the run."""
    branches = tuple(dict.fromkeys(b for b in branches if b))
    if not branches:
        return True
    refspecs = [f"refs/heads/{branch}:refs/heads/{branch}" for branch in branches]
    result = None
    try:
        result = git(MAIN_PROJECT, "push", "origin", *refspecs, check=False)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        CONSOLE.emit(f"push failed: {exc}", role="supervisor")
    if result is None or result.returncode:
        if result is not None:
            detail = (result.stderr or result.stdout).strip().splitlines()
            CONSOLE.emit(f"push failed: {detail[-1] if detail else result.returncode}",
                         role="supervisor")
        with STATE_LOCK:
            state["pending_push"] = sorted(set(state.get("pending_push") or []) | set(branches))
            state["push_retry_after"] = time.time() + 300
            save_state(state)
        return False
    with STATE_LOCK:
        state["pending_push"] = [branch for branch in (state.get("pending_push") or [])
                                 if branch not in branches]
        state["last_push"] = time.time()
        state["push_retry_after"] = 0.0
        save_state(state)
    CONSOLE.emit("pushed " + ", ".join(branches) + " to origin", role="supervisor")
    return True


def retry_pending_push(state):
    pending = list(state.get("pending_push") or [])
    if pending and time.time() >= (state.get("push_retry_after") or 0.0):
        push_branches(state, *pending)


# ---------------------------------------------------------------------------
# One role turn
# ---------------------------------------------------------------------------

def set_turn(role, value):
    with TURN_LOCK:
        TURN_STATE[role] = value


def roles_idle():
    with TURN_LOCK:
        return not any(TURN_STATE.values())


def fetch_issues_cached(state):
    """Cache issue polling so three workers + the supervisor do not hammer gh."""
    now = time.monotonic()
    if now - ISSUE_CACHE["time"] < ISSUE_CACHE_TTL:
        return ISSUE_CACHE["value"]
    value = multi.fetch_issues(MAIN_PROJECT, state.get("repo"))
    ISSUE_CACHE["time"] = now
    ISSUE_CACHE["value"] = value
    return value


def _role_turn(workdir, role, prompt, session, fallback_label, runner):
    info = multi.ROLE_INFO[role]
    prompt = CHAT_RULE + prompt
    if session and session_directory(session) is None:
        # A chat saved on another machine does not exist on this runner.
        CONSOLE.emit("saved chat is not on this runner; starting a new one", role=role)
        session = None
    title = base.session_title(session, str(workdir))
    CONSOLE.emit(f"=== {info['label']} turn | chat: "
                 f"{base.chat_label(title or fallback_label)} ===", role=role)
    role_log(role, f"\n\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} | "
                   f"{info['label']} turn | chat: {title or fallback_label} =====\n")

    model = base.REVIEW_MODEL if role == "reviewer" else MODEL
    brief_path = None
    if len(prompt) > 20000 and os.name == "nt":
        # Windows caps a command line at ~32 KB; deliver oversized prompts as
        # an attached brief instead of an argv argument (WinError 206).
        brief_dir = Path(tempfile.gettempdir()) / "opencode-prompts"
        brief_dir.mkdir(parents=True, exist_ok=True)
        brief_path = brief_dir / f"brief-{uuid.uuid4().hex}.md"
        brief_path.write_text(prompt, encoding="utf-8")
        command = [str(base.OPENCODE), "run", "--model", model, "--format", "json",
                   "--auto", "--agent", info["agent"]]
        if session:
            command += ["--session", session]
        command += ["--file", str(brief_path),
                    "Read the attached brief and carry it out exactly; it holds the "
                    "full context, diff, checklist and required output format."]
    else:
        command = [str(base.OPENCODE), "run", "--model", model, "--format", "json",
                   "--auto", "--agent", info["agent"]]
        if session:
            command += ["--session", session]
        command.append(prompt)
    env = dict(os.environ,
               OPENCODE_CONFIG=str(HARNESS_DIR / "opencode-loop.jsonc"),
               PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    CONSOLE.emit(f"prompt {len(prompt)} chars; attached_brief="
                 f"{brief_path is not None}", role=role)

    def attempt():
        stream = {"session": session, "text": "", "parts": []}

        def handle_line(raw_line):
            line = raw_line.rstrip("\n")
            if not line.strip():
                return
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                role_log(role, line + "\n")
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
                    role_log(role, delta)
            elif etype == "tool":
                part = event.get("part", {})
                state = part.get("state") or {}
                name = part.get("name") or part.get("tool") or "tool"
                status = state.get("status", "unknown")
                role_log(role, f"\n[tool] {name} ({status})\n")
                CONSOLE.emit(f"tool {name} ({status})", role=role)

        result = runner.run(command, cwd=str(workdir), env=env,
                            line_callback=handle_line, timeout=TURN_TIMEOUT)
        if result.returncode:
            raise RuntimeError(
                f"OpenCode exited with code {result.returncode}: {result.stdout[-4000:]}")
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
                if STOP_EVENT.is_set():
                    raise
                if number == 3:
                    raise
                CONSOLE.emit(f"turn failed (attempt {number}/3): {exc}; retrying in "
                             f"{RETRY_WAIT}s", role=role)
                role_log(role, "\n[traceback]\n" + traceback.format_exc() + "\n")
                time.sleep(RETRY_WAIT)
    finally:
        if brief_path is not None:
            try:
                brief_path.unlink()
            except OSError:
                pass
    if not title:
        base.session_title(session, str(workdir), refresh=True)
    return seen_session, summary


def role_turn(state, workdir, role, prompt, session, fallback_label, runner):
    """Run one turn in the role's existing chat (rotation is opt-in)."""
    set_turn(role, True)
    try:
        seen, summary = _role_turn(workdir, role, prompt, session, fallback_label, runner)
    finally:
        set_turn(role, False)
    try:
        with STATE_LOCK:
            if seen and seen != state["sessions"].get(role):
                # Follow the conversation the agent actually used instead of
                # silently starting a fresh chat on the next turn.
                CONSOLE.emit(f"note: {role} chat is {seen}; adopting it to keep continuity",
                             role=role)
                state["sessions"][role] = seen
                save_state(state)
            turns = state.setdefault("role_turns", {})
            turns[role] = turns.get(role, 0) + 1
            if ROTATE_AFTER and turns[role] >= ROTATE_AFTER:
                state["sessions"][role] = "ses_" + uuid.uuid4().hex
                turns[role] = 0
                save_state(state)
                CONSOLE.emit(
                    f"{role} chat replaced after {ROTATE_AFTER} turns (requested by "
                    "LOOP_ROTATE_AFTER)", role=role)
    except Exception:
        pass
    return seen, summary


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def scout_prompt(state, issues_text, in_flight, snapshot, hunt_number, required,
                 area_name, area_description, mandatory=False):
    prompt = multi.scout_prompt(
        state["task"], issues_text, state.get("repo") or "",
        set(state.get("verified") or []), state.get("mode", "defects"),
        hunt_number, required, area_name, area_description,
        state.get("clean_streak", 0), mandatory,
    )
    return prompt + (
        "\n\nCONCURRENT PIPELINE NOTE:\n"
        f"You are auditing a READ-ONLY snapshot of the last verified integration commit "
        f"({snapshot[:12]}). The Fixer works on other branches; its unverified fixes are NOT "
        "in this snapshot. Do not refile any open issue. Issues already fixed but still awaiting "
        "verification: " + issue_list_text(in_flight) + ".\n"
        f"Your worktree is {SCOUT_WT}. Never write to it, never run git commands that mutate it, "
        "and never commit.\n"
    )


def fixer_prompt(state, issues_text, in_flight, instruction, feedback):
    prompt = multi.fixer_prompt(
        state["task"], state.get("scout_report", ""), issues_text, feedback, instruction,
    )
    return prompt + (
        "\n\nCONCURRENT PIPELINE NOTE:\n"
        f"You are working in {MAIN_PROJECT} on branch {BRANCH_FIXER}. The controller snapshots "
        "your working tree as a batch commit after this turn. Do NOT commit, amend, rebase, "
        "switch branches, or change git HEAD; just leave the finished changes in the working tree.\n"
        "Already fixed in your branch but awaiting verification (do not redo): "
        + issue_list_text(in_flight) + ".\n"
        "If an issue is already fixed in your checkout (for example it was fixed in an "
        "earlier batch), add a regression test that proves the fixed behavior and claim the "
        "issue with FIXED: #n; never claim an issue without leaving a real change behind.\n"
        "Keep .env, db.sqlite3, tmp/, scratch/, .agents/ untracked. End with exactly: "
        "FIXED: #<num>, #<num> (or FIXED: none).\n"
    )


def review_prompt(state, integration, tip, claimed, diff_text, check_output, changed):
    claimed_text = issue_list_text(claimed)
    scope = "\n".join(changed[:60]) if changed else "(no changed paths)"
    return (
        "You are the adversarial Reviewer and Tester for a concurrent fix pipeline. "
        "You are strictly READ-ONLY: never edit, create, or delete files, never commit, never "
        "change git state. The controller already ran the guarded check on this exact frozen "
        "commit; it will fast-forward the integration branch and close only the issues you "
        "accept.\n\n"
        "CORE TASK (abridged):\n" + base.task_digest(state["task"]) + "\n\n"
        f"FROZEN COMMIT UNDER REVIEW: {tip}\n"
        f"INTEGRATION BASE: {integration}\n\n"
        "ISSUES CLAIMED BY THIS BATCH: " + claimed_text + "\n\n"
        "FIXER REPORT:\n" + (state.get("fixer_report") or "(none)") + "\n\n"
        "CHANGED FILES:\n" + scope + "\n\n"
        "DIFF (integration..commit):\n" + diff_text + "\n\n"
        "GUARDED CHECK OUTPUT (controller, on this frozen commit):\n"
        + check_output + "\n\n"
        "DISABLED-TEST ADDITIONS IN THIS DIFF: " + str(disabled_test_additions(diff_text))
        + " (a new skip/xfail/expectedFailure is an automatic rejection unless the issue "
        "genuinely requires it)\n\n"
        "REVIEW CHECKLIST:\n"
        "1. Root cause: does the diff fix the cause, not just the symptom?\n"
        "2. Regression test: is there a test that would fail before and pass after?\n"
        "3. Invariants: V10.1 signal, SMA200 + 1.25% buffer, 20-day vol ladder, session-N close -> "
        "session-N+1 open, cash-only $0 margin debt intact?\n"
        "4. Shortcuts: over-mocking, weakened assertions, fake prices/cash, swallowed exceptions, "
        "hidden production behavior, or a test that proves nothing?\n"
        "5. Labels: are the claimed issues' severity/type labels accurate?\n"
        "6. Scope: focused diff, no temp artifacts, secrets, or unrelated churn?\n"
        "7. Regressions: did this change break another path?\n"
        "8. Evidence: do the claimed commands actually support the claims?\n"
        "9. Test integrity: was any test deleted, renamed away, skipped, or weakened? The "
        "controller enforces a floor on the number of tests run; a batch that lowers it is "
        "rejected. Every accepted issue needs a regression test that fails before the fix and "
        "passes after it.\n\n"
        "You may read files and run targeted read-only checks in this worktree, but do not rerun "
        "the full guarded suite (the controller already did).\n\n"
        "Reply using exactly one of these forms. The first line decides:\n"
        "DONE\n"
        "  Only when every claimed issue is genuinely fixed, the check passes, and the diff is clean.\n"
        "ACCEPT: #1 (test: <dotted test label or file>), #2 (test: ...)\n"
        "REJECT: #19, #20\n"
        "  <one short paragraph with the exact remaining work for the rejected issues>\n"
        "  Use this whenever the commit is safe to merge and at least one issue is fully verified. "
        "List in ACCEPT only issues you checked end-to-end in this frozen commit, and name the "
        "regression test that proves each one; every claimed issue you do not list stays open. "
        "Every claimed issue must appear in exactly one of ACCEPT or REJECT; never silently omit "
        "one. The accepted work is merged immediately, so verified fixes are never held hostage by "
        "one hard issue.\n"
        "REJECT: #19\n"
        "  <one short paragraph with the exact remaining work>\n"
        "  Use only when nothing in this commit can be kept.\n"
        "BLOCKED: <specific blocker>\n"
        "  Only if a permission or data problem prevents completion."
    )


# ---------------------------------------------------------------------------
# Shared queries
# ---------------------------------------------------------------------------

def open_unverified(state):
    numbers, _, error = fetch_issues_cached(state)
    if numbers is None:
        return True  # fail safe: assume work remains while GitHub is unreachable
    return bool(numbers - set(state.get("verified") or []))


def pipeline_idle(state):
    integration = integration_sha()
    tip = fixer_tip()
    return (integration == tip
            and not state.get("pending_feedback")
            and not (state.get("pending_close") or []))


def run_done(state):
    return bool(
        state.get("defect_streak_done")
        and state.get("improvement_streak_done")
        and roles_idle()
        and pipeline_idle(state)
        and not open_unverified(state)
    )


def abort(state, reason):
    with STATE_LOCK:
        state["stop_reason"] = reason
        state["done"] = False
        save_state(state)
    CONSOLE.emit(f"STOPPING: {reason}", role="supervisor")
    try:
        write_blocker_log(state)
    except Exception as exc:
        CONSOLE.emit(f"could not write blocker log: {exc}", role="supervisor")
    STOP_EVENT.set()


def mark_done(state):
    with STATE_LOCK:
        state["done"] = True
        state["stop_reason"] = "20 clean defect hunts, 20 clean improvement hunts, backlog verified"
        save_state(state)
    CONSOLE.emit("RUN COMPLETE: both clean streaks are done and every issue is verified.",
                 role="supervisor")
    STOP_EVENT.set()


# ---------------------------------------------------------------------------
# Scout
# ---------------------------------------------------------------------------

def scout_hunt(state, runner, required, start_hunts, iterations):
    if iterations is not None and state.get("hunts", 0) - start_hunts >= iterations:
        CONSOLE.emit("hunt limit reached; Scout is stopping", role="scout")
        return False

    snapshot = integration_sha()
    update_worktree(SCOUT_WT, snapshot)
    numbers, issues, error = multi.fetch_issues(MAIN_PROJECT, state.get("repo"))
    if numbers is None:
        with STATE_LOCK:
            state["gh_failures"] = state.get("gh_failures", 0) + 1
            failures = state["gh_failures"]
            save_state(state)
        CONSOLE.emit(f"GitHub unavailable ({failures}/3): {error}", role="scout")
        if failures >= 3:
            abort(state, f"GitHub issue tracking unavailable: {error}")
            return False
        STOP_EVENT.wait(60)
        return True
    with STATE_LOCK:
        state["gh_failures"] = 0
        save_state(state)

    verified = set(state.get("verified") or [])
    in_flight = issues_in_range(snapshot, fixer_tip())
    issues_text = issue_lines(issues, verified | in_flight)
    mode = state.get("mode", "defects")
    hunt_number = state.get("hunts", 0) + 1
    area_name, area_description = multi.HUNT_AREAS[
        state.get("hunt_index", 0) % len(multi.HUNT_AREAS)]

    CONSOLE.emit(f"--- Hunt {hunt_number} | mode {mode} | clean streak "
                 f"{state.get('clean_streak', 0)}/{required} | area: {area_name} ---",
                 role="scout")
    last_improvement = state.get("last_improvement_hunt", 0)
    mandatory = (hunt_number - last_improvement) >= 2
    prompt = scout_prompt(state, issues_text, in_flight, snapshot, hunt_number,
                          required, area_name, area_description, mandatory)
    before_paths = multi.tracked_changes(SCOUT_WT)
    before_head = multi.head_commit(SCOUT_WT)
    _, summary = role_turn(state, SCOUT_WT, "scout", prompt, state["sessions"]["scout"],
                           "Bug Scout", runner)
    violation = multi.readonly_violation(SCOUT_WT, before_paths, before_head)
    if violation:
        abort(state, f"Scout {violation}")
        return False

    after_numbers, after_issues, after_error = multi.fetch_issues(MAIN_PROJECT, state.get("repo"))
    labels_by_number = {}
    if after_numbers is None:
        with STATE_LOCK:
            state["gh_failures"] = state.get("gh_failures", 0) + 1
            failures = state["gh_failures"]
            save_state(state)
        CONSOLE.emit(f"GitHub unavailable after hunt ({failures}/3): {after_error}",
                     role="scout")
        new = set()
    else:
        new = after_numbers - numbers
        labels_by_number = {int(issue["number"]): multi.issue_labels(issue)
                            for issue in after_issues}
        with STATE_LOCK:
            state["gh_failures"] = 0

    def issue_kind(number):
        labels = labels_by_number.get(number, set())
        if labels & {"bug", "failure", "security"}:
            return "defect"
        if labels & {"feature", "enhancement", "performance", "ux",
                     "tech-debt", "test", "docs"}:
            return "improvement"
        return "defect"

    mode_now = state.get("mode", "defects")
    if mode_now == "defects":
        resets = {number for number in new if issue_kind(number) == "defect"}
    else:
        resets = {number for number in new if issue_kind(number) != "defect"}

    with STATE_LOCK:
        state["scout_report"] = summary
        state["hunts"] = hunt_number
        state["hunt_index"] = state.get("hunt_index", 0) + 1
        if any(issue_kind(number) == "improvement" for number in new):
            state["last_improvement_hunt"] = hunt_number
        if resets:
            state["clean_streak"] = 0
        else:
            state["clean_streak"] = state.get("clean_streak", 0) + 1
        switched = False
        if state["clean_streak"] >= required:
            if state.get("mode") == "defects":
                state["mode"] = "improvements"
                state["clean_streak"] = 0
                state["hunt_index"] = 0
                state["defect_streak_done"] = True
                switched = True
            else:
                state["improvement_streak_done"] = True
        save_state(state)
        clean = state["clean_streak"]
        mode_now = state["mode"]

    if resets:
        CONSOLE.emit(f"hunt {hunt_number} filed {issue_list_text(new)}; {mode_now} streak reset "
                     f"(relevant: {issue_list_text(resets)})", role="scout")
    elif new:
        CONSOLE.emit(f"hunt {hunt_number} filed {issue_list_text(new)} (no {mode_now} issues); "
                     f"streak {clean}/{required}", role="scout")
    else:
        CONSOLE.emit(f"hunt {hunt_number} clean; streak {clean}/{required}",
                     role="scout")
    if switched:
        CONSOLE.emit(f"{required} clean defect hunts complete. Switching to whole-app "
                     "improvement hunting.", role="scout")
    return True


def scout_worker(state, runner, required, start_hunts, iterations):
    failures = 0
    while not STOP_EVENT.is_set():
        try:
            if run_done(state):
                return
            if (state.get("improvement_streak_done")
                    and open_unverified(state)):
                # The bar is met; let the Fixer/Reviewer drain before hunting
                # more, but keep checking so new defects still get found.
                STOP_EVENT.wait(90)
                continue
            if not scout_hunt(state, runner, required, start_hunts, iterations):
                return
            failures = 0
        except Exception as exc:
            if STOP_EVENT.is_set():
                return
            failures += 1
            CONSOLE.emit(f"hunt error ({failures}/3): {exc}", role="scout")
            if failures >= 3:
                abort(state, f"Scout failed three times: {exc}")
                return
            STOP_EVENT.wait(30)


# ---------------------------------------------------------------------------
# Fixer
# ---------------------------------------------------------------------------

def fixer_worker(state, runner):
    failures = 0
    while not STOP_EVENT.is_set():
        try:
            if run_done(state):
                return
            numbers, issues, error = fetch_issues_cached(state)
            if numbers is None:
                STOP_EVENT.wait(60)
                continue
            verified = set(state.get("verified") or [])
            actionable = numbers - verified
            feedback = state.get("pending_feedback")
            feedback_token = feedback.get("token") if feedback else None
            if not actionable and not feedback:
                STOP_EVENT.wait(30)
                continue

            integration = integration_sha()
            tip = fixer_tip()
            in_flight = issues_in_range(integration, tip)

            if feedback:
                # Rejected work: include the in-flight issues so the Fixer can
                # repair them, and put the reviewer's instruction first.
                issues_text = issue_lines(issues, verified)
                instruction = feedback.get("verdict") or ""
                if feedback.get("issues"):
                    instruction += ("\nRe-fix these issues: "
                                    + issue_list_text(feedback["issues"]))
                feedback_text = feedback.get("check") or ""
            else:
                issues_text = issue_lines(issues, verified | in_flight)
                instruction = ""
                feedback_text = ""

            if issues_text.startswith("(no actionable"):
                STOP_EVENT.wait(30)
                continue

            CONSOLE.emit(f"--- Fixer turn | actionable: "
                         f"{issue_list_text((actionable - in_flight) or actionable)} ---",
                         role="fixer")
            prompt = fixer_prompt(state, issues_text, in_flight, instruction, feedback_text)
            _, summary = role_turn(state, MAIN_PROJECT, "fixer", prompt,
                                   state["sessions"]["fixer"], "Fixer", runner)
            claimed = multi.claimed_issues(summary)
            if feedback and feedback.get("issues"):
                claimed |= set(feedback["issues"])
            sha, staged = commit_batch(state, claimed)
            if sha:
                with STATE_LOCK:
                    state["fixer_report"] = summary
                    state["claimed"] = sorted(claimed)
                    state["fixer_tip"] = sha
                    if (state.get("pending_feedback") or {}).get("token") == feedback_token:
                        state["pending_feedback"] = None
                    state["no_progress"] = 0
                    state["round"] = state.get("round", 1) + 1
                    batch = state["batch_number"]
                    save_state(state)
                CONSOLE.emit(f"batch {batch} committed {sha[:12]} "
                             f"({len(staged)} files); claimed {issue_list_text(claimed)}",
                             role="fixer")
                push_branches(state, BRANCH_FIXER)
            else:
                with STATE_LOCK:
                    state["no_progress"] = state.get("no_progress", 0) + 1
                    empty = state["no_progress"]
                    state["pending_feedback"] = {
                        "token": uuid.uuid4().hex,
                        "sha": tip,
                        "issues": sorted(claimed) or sorted(in_flight),
                        "check": "",
                        "verdict": "No working-tree changes were detected. Either the issues are "
                                   "not fixed in this snapshot, or they are already fixed and you "
                                   "left no proof. Make a real, test-backed change; if the reported "
                                   "behavior is already correct, add a regression test that proves "
                                   "it; do not claim a fix you did not write.",
                    }
                    save_state(state)
                CONSOLE.emit(f"no working-tree changes ({empty}/{MAX_EMPTY_BATCHES})",
                             role="fixer")
                if empty >= MAX_EMPTY_BATCHES:
                    abort(state, "Fixer produced no working-tree changes three times.")
                    return
            failures = 0
        except Exception as exc:
            if STOP_EVENT.is_set():
                return
            failures += 1
            CONSOLE.emit(f"fixer error ({failures}/3): {exc}", role="fixer")
            if failures >= 3:
                abort(state, f"Fixer failed three times: {exc}")
                return
            STOP_EVENT.wait(30)


# ---------------------------------------------------------------------------
# Reviewer
# ---------------------------------------------------------------------------

def merge_batch(state, integration, tip, claimed, test_count=None):
    git(MAIN_PROJECT, "update-ref", f"refs/heads/{BRANCH_INTEGRATION}", tip, integration)
    with STATE_LOCK:
        state["verified"] = sorted(set(state.get("verified") or []) | claimed)
        state["last_reviewed"] = tip
        state["integration"] = tip
        state["pending_feedback"] = None
        state["rejections"] = 0
        state["pending_close"] = sorted(set(state.get("pending_close") or []) | claimed)
        if test_count:
            state["test_floor"] = max(int(state.get("test_floor") or 0), int(test_count))
            state["last_test_count"] = int(test_count)
        save_state(state)
    CONSOLE.emit(f"merged {tip[:12]} into {BRANCH_INTEGRATION}; verified "
                 f"{issue_list_text(claimed)}", role="reviewer")
    retry_pending_close(state)
    push_branches(state, BRANCH_INTEGRATION, BRANCH_FIXER)


def reviewer_worker(state, runner):
    failures = 0
    while not STOP_EVENT.is_set():
        try:
            if run_done(state):
                return
            integration = integration_sha()
            tip = fixer_tip()
            if tip == integration or tip == state.get("last_reviewed"):
                STOP_EVENT.wait(20)
                continue

            update_worktree(REVIEW_WT, tip)
            CONSOLE.emit(f"--- Reviewing frozen commit {tip[:12]} "
                         f"(base {integration[:12]}) ---", role="reviewer")
            status, check_output, test_count = reviewer_check(
                REVIEW_WT, state.get("test_floor") or 0)
            current_tip = fixer_tip()
            if current_tip != tip:
                CONSOLE.emit(f"{tip[:12]} was superseded by {current_tip[:12]} while the gate "
                             "ran; keeping this verified tip and queueing the newer commits "
                             "for the next review", role="reviewer")
            claimed = issues_in_range(integration, tip)
            with STATE_LOCK:
                state["last_check"] = status
                state["last_check_summary"] = check_output[:4000]
                state["last_test_count"] = test_count
                state["last_check_at"] = time.time()
                state["integration"] = integration
                state["fixer_tip"] = tip
                save_state(state)

            if status != 0:
                feedback = base.failure_summary(status, check_output)
                with STATE_LOCK:
                    state["last_reviewed"] = tip
                    state["pending_feedback"] = {
                        "token": uuid.uuid4().hex,
                        "sha": tip,
                        "issues": sorted(claimed),
                        "check": feedback,
                        "verdict": "",
                    }
                    state["rejections"] = state.get("rejections", 0) + 1
                    rejections = state["rejections"]
                    save_state(state)
                CONSOLE.emit(f"gate FAILED at {tip[:12]}; sent back to Fixer", role="reviewer")
                if rejections >= MAX_REJECTIONS:
                    abort(state, f"Reviewer rejected {rejections} batches in a row.")
                    return
                continue

            changed = changed_paths_between(integration, tip)
            prompt = review_prompt(state, integration, tip, claimed,
                                   diff_between(integration, tip), check_output, changed)
            before_paths = multi.tracked_changes(REVIEW_WT)
            before_head = multi.head_commit(REVIEW_WT)
            _, verdict = role_turn(state, REVIEW_WT, "reviewer", prompt,
                                   state["sessions"]["reviewer"],
                                   f"Review {tip[:12]}", runner)
            violation = multi.readonly_violation(REVIEW_WT, before_paths, before_head)
            if violation:
                abort(state, f"Reviewer {violation}")
                return
            with STATE_LOCK:
                state["last_review"] = verdict
                save_state(state)

            if verdict.startswith("BLOCKED:"):
                abort(state, verdict)
                return

            first_line = (verdict.strip().splitlines()[0].strip().rstrip(".").upper()
                          if verdict.strip() else "")
            accepted, instruction = set(), verdict
            if first_line != "DONE":
                parsed = parse_partial_verdict(verdict, claimed)
                if parsed:
                    accepted, instruction = parsed
            if first_line == "DONE":
                merge_batch(state, integration, tip, claimed, test_count)
            elif accepted:
                # Incremental acceptance: merge the verified issues now and
                # send only the rest back, so one hard defect cannot block the
                # whole batch.
                rejected = set(claimed) - accepted
                merge_batch(state, integration, tip, accepted, test_count)
                with STATE_LOCK:
                    state["pending_feedback"] = {
                        "token": uuid.uuid4().hex,
                        "sha": tip,
                        "issues": sorted(rejected),
                        "check": "",
                        "verdict": instruction,
                    }
                    state["rejections"] = 0
                    save_state(state)
                CONSOLE.emit(f"accepted {issue_list_text(accepted)} from {tip[:12]}; "
                             f"still open {issue_list_text(rejected)}", role="reviewer")
            else:
                with STATE_LOCK:
                    state["last_reviewed"] = tip
                    state["pending_feedback"] = {
                        "token": uuid.uuid4().hex,
                        "sha": tip,
                        "issues": sorted(claimed),
                        "check": "",
                        "verdict": instruction,
                    }
                    state["rejections"] = state.get("rejections", 0) + 1
                    rejections = state["rejections"]
                    save_state(state)
                CONSOLE.emit(f"Reviewer rejected {tip[:12]}; sent back to Fixer",
                             role="reviewer")
                if rejections >= MAX_REJECTIONS:
                    abort(state, f"Reviewer rejected {rejections} batches in a row.")
                    return
            failures = 0
        except Exception as exc:
            if STOP_EVENT.is_set():
                return
            failures += 1
            CONSOLE.emit(f"reviewer error ({failures}/3): {exc}", role="reviewer")
            if failures >= 3:
                abort(state, f"Reviewer failed three times: {exc}")
                return
            STOP_EVENT.wait(30)


# ---------------------------------------------------------------------------
# Supervisor + setup
# ---------------------------------------------------------------------------

def ensure_sessions(state):
    sessions = state.setdefault("sessions", {})
    for role in multi.ROLE_INFO:
        if not sessions.get(role):
            sessions[role] = "ses_" + uuid.uuid4().hex
    save_state(state)


def session_directory(session):
    result = subprocess.run(
        [str(base.OPENCODE), "api", "GET", f"/api/session/{session}"],
        cwd=str(MAIN_PROJECT), stdin=subprocess.DEVNULL, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        return None
    try:
        return ((json.loads(result.stdout).get("data") or {})
                .get("location") or {}).get("directory")
    except ValueError:
        return None


def ensure_setup(state):
    if not branch_exists(BRANCH_FIXER) or not branch_exists(BRANCH_INTEGRATION):
        raise RuntimeError(
            f"Missing {BRANCH_FIXER}/{BRANCH_INTEGRATION}. Create the baseline first "
            "(see the concurrent setup notes).")
    if current_branch(MAIN_PROJECT) != BRANCH_FIXER:
        dirty = git(MAIN_PROJECT, "status", "--porcelain", check=False).stdout.strip()
        if dirty:
            raise RuntimeError(
                f"The main checkout is on {current_branch(MAIN_PROJECT)} with uncommitted "
                f"changes; switch it to {BRANCH_FIXER} or commit/stash the changes.")
        git(MAIN_PROJECT, "checkout", BRANCH_FIXER)
    ensure_worktree(SCOUT_WT, integration_sha())
    ensure_worktree(REVIEW_WT, integration_sha())
    ensure_sessions(state)

    expected = {"scout": SCOUT_WT, "reviewer": REVIEW_WT}
    for role, path in expected.items():
        session = state["sessions"].get(role)
        directory = session_directory(session)
        if directory and Path(directory).resolve() != path.resolve():
            raise RuntimeError(
                f"The {role} chat {session} lives in {directory}, but it must run in {path}. "
                "Move it with the OpenCode app (session menu -> move) or recreate the session.")
    if not (MAIN_PROJECT / ".env").is_file():
        CONSOLE.emit("warning: .env is missing in the main checkout", role="supervisor")


def print_banner(state, required, iterations):
    CONSOLE.emit("")
    CONSOLE.emit(f"Project: {MAIN_PROJECT}")
    CONSOLE.emit(f"Fixer branch: {BRANCH_FIXER} | Integration: {BRANCH_INTEGRATION}")
    CONSOLE.emit(f"Scout worktree: {SCOUT_WT}")
    CONSOLE.emit(f"Review worktree: {REVIEW_WT}")
    CONSOLE.emit(f"Model: {MODEL}")
    CONSOLE.emit(f"Check: guarded {CHECK}")
    CONSOLE.emit(f"Repo: {state.get('repo') or '(none)'}")
    CONSOLE.emit(f"Mode: {state.get('mode')} | hunts {state.get('hunts')} | "
                 f"clean streak {state.get('clean_streak')}/{required} | "
                 f"batch {state.get('batch_number')}")
    CONSOLE.emit(f"Hunt limit this launch: {iterations if iterations is not None else 'none'}")
    CONSOLE.emit("Roles run concurrently: Scout (read-only audit), Fixer (fix + commit), "
                 "Reviewer (test + verify).")
    CONSOLE.emit("")


def run(state, required, iterations):
    STOP_EVENT.clear()
    ensure_setup(state)
    with STATE_LOCK:
        state["required_streak"] = required
        save_state(state)
    start_hunts = state.get("hunts", 0)
    print_banner(state, required, iterations)

    scout_runner = JobRunner("scout")
    fixer_runner = JobRunner("fixer")
    reviewer_runner = JobRunner("reviewer")
    RUNNERS.extend([scout_runner, fixer_runner, reviewer_runner])

    threads = [
        threading.Thread(target=scout_worker, name="scout",
                         args=(state, scout_runner, required, start_hunts, iterations)),
        threading.Thread(target=fixer_worker, name="fixer",
                         args=(state, fixer_runner)),
        threading.Thread(target=reviewer_worker, name="reviewer",
                         args=(state, reviewer_runner)),
    ]
    for thread in threads:
        thread.daemon = True
        thread.start()

    try:
        while any(thread.is_alive() for thread in threads):
            if STOP_EVENT.wait(5):
                break
            if run_done(state):
                mark_done(state)
                break
            retry_pending_close(state)
            retry_pending_push(state)
    except KeyboardInterrupt:
        CONSOLE.emit("stopped by user", role="supervisor")
        STOP_EVENT.set()
    finally:
        STOP_EVENT.set()
        for runner in (scout_runner, fixer_runner, reviewer_runner):
            runner.kill()
        for thread in threads:
            thread.join(timeout=30)
        with STATE_LOCK:
            state["integration"] = integration_sha()
            state["fixer_tip"] = fixer_tip()
            save_state(state)
    return 0 if state.get("done") else 1


def main():
    global MAIN_PROJECT, WORKTREE_ROOT, SCOUT_WT, REVIEW_WT
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=str(MAIN_PROJECT))
    parser.add_argument("--iterations", type=int, default=None,
                        help="Maximum Scout hunts in this launch; default unlimited")
    parser.add_argument("--clean-streak", type=int, default=CLEAN_STREAK_DEFAULT)
    parser.add_argument("--task-file", type=str, default=None)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--repo", type=str, default=None)
    parser.add_argument("--self-test", action="store_true",
                        help="Print setup facts and exit without starting the chats")
    args = parser.parse_args()

    MAIN_PROJECT = Path(args.project).resolve()
    WORKTREE_ROOT = MAIN_PROJECT.parent / (MAIN_PROJECT.name + ".loop")
    SCOUT_WT = WORKTREE_ROOT / "scout"
    REVIEW_WT = WORKTREE_ROOT / "review"
    if args.clean_streak < 1:
        parser.error("--clean-streak must be positive")
    if not (MAIN_PROJECT / "manage.py").is_file():
        parser.error(f"Django project not found: {MAIN_PROJECT}")
    if not base.OPENCODE.is_file():
        parser.error(f"OpenCode CLI not found: {base.OPENCODE}")
    if not acquire_single_instance():
        CONSOLE.emit("A controller is already running for this project; "
                     "this launch will not start a second copy.", role="supervisor")
        return 3

    state = load_state()
    if args.task_file:
        state["task"] = base.load_task_from_file(args.task_file)
    if not state.get("task"):
        parser.error("A task is required (pass --task-file)")
    if args.repo:
        state["repo"] = args.repo
    if not state.get("repo"):
        state["repo"] = multi.gh_repo(MAIN_PROJECT)
    state.setdefault("sessions", {})
    ensure_sessions(state)

    if args.self_test:
        ensure_setup(state)
        integration = integration_sha()
        tip = fixer_tip()
        CONSOLE.emit(f"integration: {integration}")
        CONSOLE.emit(f"fixer tip:   {tip}")
        CONSOLE.emit(f"in-flight:   {issue_list_text(issues_in_range(integration, tip))}")
        for role, session in state["sessions"].items():
            CONSOLE.emit(f"{role:9} {session}  {session_directory(session)}")
        return 0

    if not state.get("labels_ready"):
        multi.ensure_labels(MAIN_PROJECT, state.get("repo"))
        state["labels_ready"] = True
        save_state(state)

    try:
        return run(state, args.clean_streak, args.iterations)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        CONSOLE.emit(f"Stopped: {exc}", role="supervisor")
        return 2


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--job-child":
        sys.exit(job_child(int(sys.argv[2]), sys.argv[3:]))
    sys.exit(main())
