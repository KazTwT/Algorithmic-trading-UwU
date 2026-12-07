"""Run a bounded OpenCode coding/review loop using the existing SandBase login."""

import argparse
import ctypes
try:
    from ctypes import wintypes
except ImportError:  # POSIX: the Windows job-object shim is unavailable
    wintypes = None
import itertools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

MODEL = os.environ.get(
    "LOOP_MODEL", "tokenrouter/deepseek/deepseek-v4.1-flash-1017-free"
)
REVIEW_MODEL = os.environ.get("LOOP_REVIEW_MODEL", "nvidia/z-ai/glm-5.3-flash")
OPENCODE = (
    Path(os.environ["OPENCODE_BIN"]) if os.environ.get("OPENCODE_BIN")
    else Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "@opencode-aidesktop" / "resources" / "opencode-cli.exe"
    if os.name == "nt"
    else Path(shutil.which("opencode") or "opencode")
)
PROJECT = os.environ.get("LOOP_PROJECT") or r"K:\Student\Documents\Algorithmic-trading-in-python"
CHECK = r".venv\Scripts\python.exe manage.py check; .venv\Scripts\python.exe manage.py test trading portfolio -v 1"
TIMEOUT = None
STATE_FILE = Path(__file__).with_name("loop-state.json")
BLOCKER_LOG = Path(__file__).with_name("loop_blockers.md")
CIRCUIT_BREAKER_THRESHOLD = 3


if wintypes is not None:
    class BasicLimit(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("min_working", ctypes.c_size_t),
                    ("max_working", ctypes.c_size_t), ("active_limit", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in
                    ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [("basic", BasicLimit), ("io", IoCounters),
                    ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                    ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    def windows_api():
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        return kernel
else:
    class ExtendedLimit:  # placeholder so imports stay cross-platform
        pass

    def windows_api():
        raise RuntimeError("Windows job objects are unavailable on this platform")


def _posix_run(command, cwd, timeout, env, line_callback=None):
    """POSIX equivalent of the Windows job object: a new session we can kill whole."""
    import signal as _signal
    proc = subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT if line_callback else subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", start_new_session=True,
    )
    expired = {"value": False}

    def kill():
        expired["value"] = True
        try:
            os.killpg(os.getpgid(proc.pid), _signal.SIGKILL)
        except OSError:
            pass

    timer = None
    if timeout:
        timer = threading.Timer(timeout, kill)
        timer.daemon = True
        timer.start()
    collected = []
    try:
        if line_callback is None:
            out, err = proc.communicate()
            if expired["value"]:
                raise RuntimeError(f"turn exceeded {timeout}s and was killed")
            return subprocess.CompletedProcess(command, proc.returncode, out, err)
        for line in proc.stdout:
            collected.append(line)
            line_callback(line)
        proc.wait()
    finally:
        if timer:
            timer.cancel()
        if proc.poll() is None:
            kill()
            proc.wait()
    if expired["value"]:
        raise RuntimeError(f"turn exceeded {timeout}s and was killed")
    return subprocess.CompletedProcess(command, proc.returncode, "".join(collected), "")


def run_in_job(command, cwd, timeout, env=None):
    """Terminate the entire Windows process job on timeout, interruption or exit."""
    if os.name != "nt":
        return _posix_run(command, cwd, timeout, env)
    kernel = windows_api()
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = ExtendedLimit()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        os.set_handle_inheritable(job, True)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [job]}
        try:
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--job-child", str(job), *command],
                                    cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                    startupinfo=startup, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        finally:
            os.set_handle_inheritable(job, False)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except BaseException:
            kernel.CloseHandle(job)
            job = None
            proc.communicate()
            raise
        return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
    finally:
        if job:
            kernel.CloseHandle(job)


def run_in_job_streaming(command, cwd, env=None, line_callback=None):
    """Run a command inside a Windows Job Object and stream stdout lines live.

    The child is launched through the same ``--job-child`` wrapper used by
    ``run_in_job`` so the whole process tree is assigned to the job object and
    terminated together on exit/interruption. ``stderr`` is merged into
    ``stdout`` so iterating ``proc.stdout`` cannot deadlock on a full stderr
    pipe, and no ``select`` is used (it does not work on Windows pipes).
    """
    if os.name != "nt":
        return _posix_run(command, cwd, None, env, line_callback=line_callback)
    kernel = windows_api()
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    proc = None
    try:
        limits = ExtendedLimit()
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
        # Iterating the pipe yields each line as the child flushes it, which is
        # the live-streaming behaviour we want; it ends on EOF when the child exits.
        for line in proc.stdout:
            collected.append(line)
            if line_callback is not None:
                line_callback(line)
        proc.wait()
        return subprocess.CompletedProcess(command, proc.returncode, "".join(collected), "")
    finally:
        # Closing the job handle with KILL_ON_JOB_CLOSE terminates the whole tree.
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


def route_review_to_coding_session(command, project):
    if not command or os.path.normcase(os.path.abspath(command[0])) != os.path.normcase(os.path.abspath(OPENCODE)):
        return command
    if "--agent" not in command or "--session" not in command:
        return command
    agent_index, session_index = command.index("--agent"), command.index("--session")
    if agent_index + 1 >= len(command) or session_index + 1 >= len(command) or command[agent_index + 1] != "plan":
        return command
    if not STATE_FILE.is_file():
        return command
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if state.get("phase") != "review" or os.path.normcase(os.path.abspath(state.get("project", ""))) != os.path.normcase(os.path.abspath(project)):
        return command
    # Review gets its own short-lived session. Sharing the coding session made
    # every round replay the full coder transcript, which caused context bloat
    # and repetitive reviews. Fall back to the coding session only for an old
    # saved run that predates review_session.
    session = state.get("review_session") or state.get("session", "")
    if not session.startswith("ses_") or not session[4:].isalnum():
        raise RuntimeError("Saved review session ID is invalid")
    routed = command.copy()
    routed[session_index + 1] = session
    return routed


def job_child(handle, command):
    kernel = windows_api()
    if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)
    return subprocess.call(route_review_to_coding_session(command, os.getcwd()))


TITLE_CACHE = {}


def session_title(session, project, refresh=False):
    """Return the human chat title for a session id, or None if not created yet."""
    if not session or not str(session).startswith("ses_"):
        return None
    if not refresh and session in TITLE_CACHE:
        return TITLE_CACHE[session]
    try:
        result = subprocess.run(
            [str(OPENCODE), "api", "GET", f"/api/session/{session}"],
            cwd=project, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            return None
        payload = json.loads(result.stdout)
        title = (payload.get("data") or {}).get("title")
        if isinstance(title, str) and title.strip():
            TITLE_CACHE[session] = title.strip()
            return TITLE_CACHE[session]
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def chat_label(value, limit=80):
    """Compact a chat title for a one-line banner."""
    text = " ".join(str(value or "new chat").split())
    return text[:limit] + ("..." if len(text) > limit else "")


def agent(project, prompt, session=None, reviewer=False, label=None):
    """Run the OpenCode CLI and stream its JSON event stream live to stdout.

    Prints the active chat title and phase up front, streams assistant narrative
    text chunks and tool milestones as they arrive, and returns
    ``(session_id, final_text)`` for the controller.
    """
    session = session or "ses_" + uuid.uuid4().hex
    role = "Reviewer" if reviewer else "Coder"
    phase = "review" if reviewer else "coding"
    # Show the chat's human title. A brand-new session has none yet, so fall
    # back to the caller's label (task digest or "Review of <chat>").
    title = None if reviewer else session_title(session, project)
    print(f"\n=== {role} turn | phase: {phase} | chat: {chat_label(title or label)} ===", flush=True)

    # Use the shared background service (no --standalone) so the OpenCode
    # desktop app receives live events for this session. A private standalone
    # server leaves the app showing a frozen snapshot.
    cmd = [str(OPENCODE), "run", "--model", REVIEW_MODEL if reviewer else MODEL, "--format", "json", "--auto"]
    cmd += ["--agent", "plan" if reviewer else "build"]
    cmd += ["--session", session]
    cmd.append(prompt)
    env = dict(os.environ, OPENCODE_CONFIG=str(Path(__file__).with_name("opencode-loop.jsonc")))

    seen_session = session
    last_text = ""
    summary_parts = []

    def handle_line(raw_line):
        nonlocal seen_session, last_text
        line = raw_line.strip()
        if not line:
            return
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            # Non-JSON status chatter: surface it but keep going.
            print(line, flush=True)
            return
        etype = event.get("type")
        sid = event.get("sessionID")
        if sid:
            seen_session = sid
        if etype == "error":
            raise RuntimeError(f"OpenCode reported an error: {event.get('error')}")
        if etype == "text":
            text = event.get("part", {}).get("text", "")
            if not text:
                return
            # Handle both cumulative snapshots and incremental deltas.
            if last_text and text.startswith(last_text):
                delta = text[len(last_text):]
            else:
                delta = text
            last_text = text
            if delta:
                summary_parts.append(delta)
                print(delta, end="", flush=True)
        elif etype == "tool":
            part = event.get("part", {})
            state = part.get("state") or {}
            name = part.get("name") or part.get("tool") or "tool"
            status = state.get("status", "unknown")
            print(f"\n[tool] {name} ({status})", flush=True)

    result = run_in_job_streaming(cmd, cwd=project, env=env, line_callback=handle_line)
    if result.returncode:
        raise RuntimeError(f"OpenCode exited with code {result.returncode}: {result.stdout[-4000:]}")
    print(flush=True)  # finish any streamed line
    summary = (last_text or "".join(summary_parts)).strip()
    if not summary:
        raise RuntimeError("OpenCode returned no response text.")
    if not reviewer and not title:
        # OpenCode derives the title from the first prompt; refresh only when it
        # was unknown before the turn, then cache it for later banners.
        session_title(session, project, refresh=True)
    return seen_session, summary


def check(project, command):
    if command != CHECK:
        raise RuntimeError("Only the guarded Django test command is supported.")
    python = Path(project, ".venv", "Scripts", "python.exe")
    guard = Path(__file__).with_name("mission_checks.py")
    result = run_in_job([str(python), str(guard)], cwd=project, timeout=TIMEOUT)
    return result.returncode, result.stdout


def failure_summary(status, output):
    if status == 0:
        return "Check passed (exit 0)."
    check_lines = [line for line in output.splitlines() if re.fullmatch(r"(?:check|test): (?:PASSED|FAILED) \(exit -?\d+\)", line)]
    if check_lines:
        safe_failure = re.compile(r"(?:FAIL|ERROR): (?:trading|portfolio)(?:\.[A-Za-z_][A-Za-z0-9_]{0,127}){2,8}(?:; (?:AssertionError|AttributeError|ValueError|TypeError|KeyError|ImportError|ModuleNotFoundError|RuntimeError|LookupError|IndexError|NameError|IntegrityError|OperationalError))?")
        sensitive = re.compile(r"password|secret|token|credential|api_?key|private", re.I)
        check_lines.extend(line for line in output.splitlines() if safe_failure.fullmatch(line) and not sensitive.search(line))
        return "Check failed.\n" + "\n".join(check_lines[:22])
    header = re.compile(r"^(FAIL|ERROR): (test_[a-zA-Z0-9_]{1,128}) \(((?:trading|portfolio)(?:\.[a-zA-Z_][a-zA-Z0-9_]{0,127}){2,8})\)$")
    exception = re.compile(r"^(AssertionError|AttributeError|ValueError|TypeError|KeyError|ImportError|ModuleNotFoundError|RuntimeError|LookupError|IndexError|NameError|IntegrityError|OperationalError)(?::|$)")
    attribute = re.compile(r"^AttributeError: '[A-Za-z_]{1,60}' object has no attribute '([a-z_]{1,40})'(?:\.|$)")
    sensitive = re.compile(r"password|secret|token|credential|api_?key|private", re.I)
    failures = []
    withheld = 0
    reported_total = None
    current = None
    for line in output.splitlines():
        totals = re.fullmatch(r"FAILED \(((?:[a-zA-Z_]+=[0-9]{1,7})(?:, [a-zA-Z_]+=[0-9]{1,7})*)\)", line)
        if totals:
            counts = dict(re.findall(r"([a-zA-Z_]+)=([0-9]{1,7})", totals.group(1)))
            reported_total = sum(int(counts.get(key, 0)) for key in ("failures", "errors"))
        match = header.fullmatch(line)
        if match and len(match.group(3)) <= 220 and match.group(3).endswith('.' + match.group(2)) and not sensitive.search(line):
            current = [match.group(1), match.group(3), None, None]
            failures.append(current)
        elif line.startswith(('FAIL: ', 'ERROR: ')):
            withheld += 1
            current = None
        elif current:
            match = exception.match(line)
            if match:
                current[2] = match.group(1)
                attr = attribute.match(line)
                if attr and not sensitive.search(attr.group(1)):
                    current[3] = attr.group(1)
    total = f" Reported failures and errors: {reported_total}." if reported_total is not None else ""
    if not failures:
        suffix = f" {withheld} failure identifiers withheld or unparseable." if withheld else ""
        return f"Check failed (exit {status}). No parseable failure identifiers." + suffix + total
    lines = [f"Check failed (exit {status}). Failure records found: {len(failures) + withheld}; parseable and safe: {len(failures)}." + total]
    for kind, identifier, error, attr in failures[:20]:
        lines.append(f"{kind}: {identifier}" + (f"; {error}" if error else "") + (f"; missing attribute: {attr}" if attr else ""))
    if len(failures) > 20:
        lines.append(f"{len(failures) - 20} additional failures omitted.")
    if withheld:
        lines.append(f"{withheld} failure identifiers withheld or unparseable.")
    if reported_total is not None and reported_total > len(failures) + withheld:
        lines.append("Some failure records are unavailable.")
    return "\n".join(lines)


def tree_fingerprint(project):
    try:
        result = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                cwd=project, capture_output=True, check=True, timeout=30)
        digest = hashlib.sha256()
        for name in sorted(set(result.stdout.split(b"\0")) - {b""}):
            digest.update(len(name).to_bytes(8, "big"))
            digest.update(name)
            path = Path(project) / os.fsdecode(name)
            if path.is_symlink():
                digest.update(b"link" + os.fsencode(os.readlink(path)))
            elif path.is_file():
                digest.update(b"file")
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(65536), b""):
                        digest.update(chunk)
            else:
                digest.update(b"missing")
        return digest.hexdigest()
    except (OSError, subprocess.SubprocessError):
        return None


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


def write_blocker_log(state):
    """Write a diagnostic post-mortem to loop_blockers.md on breaker trip."""
    project = state.get("project", ".")
    with BLOCKER_LOG.open("w", encoding="utf-8") as f:
        f.write("# OpenCode Review Loop Blockers\n\n")
        f.write("The circuit breaker tripped after 3 consecutive rounds with an identical\n")
        f.write("working-tree fingerprint and failure signature (zero progress).\n\n")
        f.write("## Failure Details\n")
        f.write(f"- Iteration: {state.get('round', 'N/A')}\n")
        f.write(f"- Phase: {state.get('phase', 'N/A')}\n")
        f.write(f"- Chat: {state.get('chat_title') or 'unknown'}\n")
        f.write(f"- Coder session: {state.get('session', 'N/A')}\n")
        f.write(f"- Reviewer session: {state.get('review_session', 'N/A')}\n")
        f.write(f"- Check exit code: {state.get('status', 'N/A')}\n")
        f.write(f"- Consecutive identical rounds: {state.get('progress', {}).get('count', 'N/A')}\n")
        f.write(f"- Tree fingerprint: {state.get('progress', {}).get('tree', 'N/A')}\n")
        f.write(f"- Failure signature (sha256): {state.get('progress', {}).get('failure', 'N/A')}\n")
        f.write("\n## Failing Test Signatures\n")
        f.write("```\n")
        f.write(state.get("feedback", "(none recorded)")[:2000])
        f.write("\n```\n")
        f.write("\n## Git Status\n")
        f.write("```\n")
        try:
            status = subprocess.run(["git", "status", "--porcelain"], cwd=project,
                                    capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=30)
            f.write(status.stdout or "(clean working tree)\n")
        except (OSError, subprocess.SubprocessError):
            f.write("Unable to capture git status\n")
        f.write("```\n")
        f.write("\n## Git Diff Stat\n")
        f.write("```\n")
        try:
            stat = subprocess.run(["git", "diff", "--stat"], cwd=project,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=30)
            f.write(stat.stdout or "(no tracked changes)\n")
        except (OSError, subprocess.SubprocessError):
            f.write("Unable to capture git diff --stat\n")
        f.write("```\n")
        f.write("\n## Last Reviewer Verdict\n")
        f.write("```\n")
        f.write(state.get("last_review") or "(no reviewer verdict recorded yet)")
        f.write("\n```\n")
        f.write("\n## Last Reviewer Prompt\n")
        f.write("```\n")
        f.write(state.get("review_prompt", "(none recorded)")[:4000])
        f.write("\n```\n")


def run_loop(project, task, test_command, iterations, resume=None):
    state = resume or {"project": str(project), "task": task, "session": "ses_" + uuid.uuid4().hex,
                       "round": 1, "phase": "coding", "prompt": initial_prompt(task)}
    session = state["session"]
    task = state["task"]
    start_round = state["round"]

    for number in itertools.count(start_round):
        if iterations is not None and number - start_round >= iterations:
            print("\nIteration limit reached. Start the launcher again to resume this run.", flush=True)
            return 1

        # Hard-stop guard: a previously tripped run stays stopped on resume
        # unless the working tree actually changed (real progress).
        saved_progress = state.get("progress") or {}
        if (saved_progress.get("count", 0) >= CIRCUIT_BREAKER_THRESHOLD
                and saved_progress.get("tree") and state.get("status") not in (0, None)):
            if tree_fingerprint(project) == saved_progress.get("tree"):
                print("\nCircuit breaker: the saved run is still stagnant; not resuming.", flush=True)
                write_blocker_log(state)
                print(f"See {BLOCKER_LOG.name}; fix the cause, then start again.", flush=True)
                return 2
            # Files changed since the stop: clear the stale stagnation counter.
            state["progress"] = {}

        if state["phase"] == "review":
            print(f"\n--- Resuming review for iteration {number} ---", flush=True)
            review_prompt, status = state["review_prompt"], state["status"]
            # The reviewer must never share the coder transcript. If an old
            # saved run predates review_session, mint a fresh isolated one.
            review_session = state.get("review_session")
            if not review_session or not str(review_session).startswith("ses_"):
                review_session = "ses_" + uuid.uuid4().hex
                state["review_session"] = review_session
            if "feedback" not in state:
                status, test_output = check(project, test_command)
                print(f"Check exit code: {status}", flush=True)
                state["feedback"] = failure_summary(status, test_output)
                state["status"] = status
                review_session = "ses_" + uuid.uuid4().hex
                state["review_session"] = review_session
                review_prompt = make_review_prompt(
                    project, task, test_command, state["feedback"],
                    changed_paths(project), state.get("progress", {}).get("count", 0),
                )
                state["review_prompt"] = review_prompt
                save_state(state)
            feedback = state["feedback"]
        else:
            print(f"\n--- Coding iteration {number} ---", flush=True)
            save_state(state)
            # agent() streams narrative + tool milestones live; no reprint needed.
            coder_label = state.get("chat_title") or task_digest(task)
            session, _summary = agent(project, state["prompt"], session=session, label=coder_label)
            print("\nRunning project checks...", flush=True)
            status, test_output = check(project, test_command)
            print(f"Check exit code: {status}", flush=True)
            feedback = failure_summary(status, test_output)
            print(feedback, flush=True)
            fingerprint = tree_fingerprint(project) if status else None
            # Hash the pruned feedback (stable failure identifiers), never the raw
            # output, so identical failures always produce the same signature.
            failure_hash = hashlib.sha256(
                (str(status) + "\0" + feedback).encode("utf-8", errors="replace")
            ).hexdigest()
            previous = state.get("progress", {})
            count = previous.get("count", 0) + 1 if fingerprint and previous.get("tree") == fingerprint and previous.get("failure") == failure_hash else 1
            progress = {"tree": fingerprint, "failure": failure_hash, "count": count} if status else {}
            review_session = "ses_" + uuid.uuid4().hex
            review_prompt = make_review_prompt(
                project, task, test_command, feedback,
                changed_paths(project), progress.get("count", 0),
            )
            state = {
                "project": str(project), "task": task, "session": session, "round": number + 1,
                "phase": "review", "review_session": review_session,
                "review_prompt": review_prompt, "status": status, "feedback": feedback,
                "progress": progress, "last_review": state.get("last_review", ""),
                "chat_title": session_title(session, project) or state.get("chat_title", ""),
            }
            save_state(state)
            if status and fingerprint and count >= CIRCUIT_BREAKER_THRESHOLD:
                print(f"\nCircuit breaker triggered: {count} consecutive identical failures "
                      "with no working-tree changes.", flush=True)
                write_blocker_log(state)
                print(f"Post-mortem written to {BLOCKER_LOG.name}; exiting with code 2.", flush=True)
                return 2  # Hard stop for stagnation.
        print("\nReviewing...", flush=True)
        review_label = "Review of " + (state.get("chat_title") or "current task")
        _, verdict = review(project, review_prompt, review_session, label=review_label)
        # The narrative was already streamed live by agent(); show a compact
        # confirmation instead of reprinting the whole verdict.
        one_line = " ".join(verdict.split())
        print(f"Reviewer verdict: {one_line[:300]}{'...' if len(one_line) > 300 else ''}", flush=True)
        if verdict.startswith("BLOCKED:"):
            print("Stopped at a blocker. Resume after it is resolved.", flush=True)
            return 1
        if verdict == "DONE":
            if status == 0:
                clear_state()
                print("\nReview complete; the check passed.", flush=True)
                return 0
            prompt = "Inspect relevant code and diagnose the failure."
        else:
            prompt = verdict
        if status:
            prompt += "\n\n" + feedback
        state = {
            "project": str(project), "task": task, "session": session, "round": number + 1,
            "phase": "coding", "prompt": prompt, "progress": state.get("progress", {}),
            "last_review": verdict, "chat_title": state.get("chat_title", ""),
        }
        save_state(state)


def clear_state():
    STATE_FILE.unlink(missing_ok=True)


def review(project, prompt, session, label=None):
    return agent(project, prompt, session=session, reviewer=True, label=label)


MAX_TASK_CHARS = 6000


def task_digest(task):
    task = task.strip()
    if len(task) <= MAX_TASK_CHARS:
        return task
    return (task[:MAX_TASK_CHARS].rstrip()
            + "\n...[task truncated; ask for the missing detail only if it blocks a test-backed fix]")


def changed_paths(project):
    """Return the working-tree paths the reviewer actually needs to inspect."""
    try:
        result = subprocess.run(["git", "status", "--porcelain"], cwd=project,
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    paths = []
    for line in result.stdout.splitlines():
        if len(line) > 3:
            name = line[3:].strip()
            if " -> " in name:
                name = name.split(" -> ", 1)[1]
            paths.append(name)
    return paths[:40]


MAX_DIFF_CHARS = 6000


def working_diff(project, changed=None):
    """Return ``git diff --stat`` plus a size-capped scoped working diff.

    The reviewer only needs the concise working-tree delta, not the full repo
    history, so the scoped diff is capped to keep Flash-tier context small.
    """
    parts = []
    try:
        stat = subprocess.run(["git", "diff", "--stat"], cwd=project,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30)
        if stat.stdout.strip():
            parts.append("git diff --stat:\n" + stat.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    args = ["git", "diff", "--no-color"]
    if changed:
        args += ["--", *changed[:40]]
    try:
        diff = subprocess.run(args, cwd=project, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
        text = diff.stdout.strip()
        if text:
            if len(text) > MAX_DIFF_CHARS:
                text = text[:MAX_DIFF_CHARS].rstrip() + "\n...[diff truncated]"
            parts.append("Scoped working diff:\n" + text)
    except (OSError, subprocess.SubprocessError):
        pass
    return "\n\n".join(parts) if parts else "(no working-tree diff available)"


def initial_prompt(task):
    return (task_digest(task) + "\n\nPreserve existing work and the locked V10.1 rules. "
            "Follow the requested phase order, verify results, and report blockers honestly. "
            "The controller runs the guarded checks after each coding turn.")


def make_review_prompt(project, task, test_command, feedback, changed=None, repeat=0):
    scope = "\n".join(changed[:40]) if changed else "(no working-tree changes detected)"
    diff_text = working_diff(project, changed)
    escalation = ""
    if repeat >= 3:
        escalation = (
            "\nThe same failure has repeated with no working-tree change. Do not repeat the previous "
            "instruction; either name a different concrete, test-backed fix or reply BLOCKED with the blocker.\n"
        )
    return (
        "You are an adversarial code reviewer. Judge only the material below; ignore unrelated code, "
        "chat history, and speculation.\n\n"
        "Core task (abridged):\n" + task_digest(task) + "\n\n"
        "Changed or untracked files to inspect (do not re-review unrelated code):\n" + scope + "\n\n"
        "Working-tree delta:\n" + diff_text + "\n\n"
        "Exact controller check output:\n" + test_command + "\n" + feedback + "\n"
        + escalation +
        "Find concrete bugs, unmet requirements, or failing checks in the delta above. Skip speculative "
        "polish. Reply DONE only when every requested stage is verified and the check passes. If work "
        "remains, reply with only the next actionable prompt for the coding agent. If a permission or "
        "data blocker prevents completion, reply BLOCKED: followed by the specific blocker."
    )


def load_task_from_file(task_file):
    """Load task from a file path (BOM-tolerant)."""
    path = Path(task_file)
    if not path.is_file():
        raise FileNotFoundError(f"Task file not found: {task_file}")
    return path.read_text(encoding="utf-8-sig").strip()


def get_task_interactive():
    """Collect a multi-line task; finish with a blank line (or Ctrl+D)."""
    print("Paste your task below. Finish with an empty line (or Ctrl+Z then Enter for EOF).")
    lines = []
    while True:
        try:
            line = input("> " if not lines else "| ")
        except EOFError:
            break
        if not line:
            break
        lines.append(line)
    return "\n".join(lines).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--iterations", type=int, default=None, help="Optional round limit; default is unlimited")
    parser.add_argument("--task-file", type=str, default=None, help="Read task from a file instead of interactive prompt")
    parser.add_argument("--resume", action="store_true", help="Resume the saved run without prompting")
    args = parser.parse_args()
    if args.iterations is not None and args.iterations < 1:
        parser.error("--iterations must be positive")
    if not OPENCODE.is_file():
        parser.error(f"OpenCode CLI not found: {OPENCODE}")
    if not Path(args.project, "manage.py").is_file():
        parser.error(f"Django project not found: {args.project}")
    saved = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.is_file() else None
    if saved and saved.get("project") != str(args.project):
        parser.error("Saved run belongs to a different project")
    if args.resume and not saved:
        parser.error("No saved run exists")
    resume = args.resume

    # Determine task source: explicit file > resume choice > interactive paste.
    if args.task_file:
        try:
            task = load_task_from_file(args.task_file)
        except (OSError, FileNotFoundError) as exc:
            parser.error(str(exc))
        resume = False
    elif saved and not resume:
        choice = input("Press Enter to resume the saved run, or type NEW to start a different task:\n> ").strip().lower()
        if choice not in ("", "new"):
            parser.error("Enter NEW or press Enter")
        resume = not choice
        task = saved["task"] if resume else get_task_interactive()
    else:
        task = saved["task"] if resume else get_task_interactive()
    
    if not task:
        parser.error("A task is required; nothing was started")
    print(f"\nProject: {args.project}\nCoder: {MODEL}\nReviewer: {REVIEW_MODEL}\nCheck: guarded {CHECK}\nIteration limit: {args.iterations if args.iterations is not None else 'none'}", flush=True)
    try:
        return run_loop(args.project, task, CHECK, args.iterations, resume=saved if resume else None)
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
