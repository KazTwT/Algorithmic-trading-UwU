"""Generic specialist chat loop for one improvement track.

Each track gets its own worktree and branch off a chosen base, a brief file,
a hard turn timeout, and a gate before DONE.  The controller commits and
pushes after every turn; the track never merges itself.

Usage:
  py opencode_specialist_loop.py --name exec-econ --base loop/overnight \
      --brief track-exec-econ.md --spec docs/23-5-execution-economics.md
"""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time

import opencode_concurrent_loop as c
import opencode_review_loop as base

HARNESS = Path(__file__).resolve().parent
MAIN = Path(base.PROJECT)
MODEL = base.MODEL
TURN_TIMEOUT = int(os.environ.get("LOOP_TURN_TIMEOUT", str(60 * 60)))
STALL_SECONDS = int(os.environ.get("LOOP_STALL_SECONDS", "900"))
MAX_TURN_RETRIES = max(0, int(os.environ.get("LOOP_MAX_RETRIES", "2")))
RETRY_WAIT_SECONDS = int(os.environ.get("LOOP_RETRY_WAIT", "20"))
MAX_TURNS = 8

NAME = ""
WT = MAIN
BRANCH = ""
STATE = HARNESS / "specialist-state.json"
LOG = HARNESS / "OpenCode specialist output.txt"
SPEC = ""
BRIEF = HARNESS / "track-brief.md"
HANDLE = None


def emit(text):
    for line in str(text).splitlines() or [""]:
        try:
            print(line, flush=True)
        except Exception:
            pass
        if HANDLE:
            HANDLE.write(line + "\n")
            HANDLE.flush()


def save(state):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, STATE)


def load():
    if STATE.is_file():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {}


def ensure_worktree(base_ref):
    if WT.is_dir() and c.git(WT, "rev-parse", "--is-inside-work-tree", check=False).returncode == 0:
        c.prepare_worktree(WT)
        return
    if not c.branch_exists(BRANCH):
        c.git(MAIN, "branch", BRANCH, c.rev(base_ref) or base_ref)
    WT.parent.mkdir(parents=True, exist_ok=True)
    c.git(MAIN, "worktree", "add", str(WT), BRANCH)
    c.prepare_worktree(WT)


def commit_turn(state, number):
    c.git(WT, "add", "-A")
    staged = c.git(WT, "diff", "--cached", "--name-only", check=False).stdout.strip()
    if not staged:
        return None
    c.git(WT, "-c", "user.name=KazTwT", "-c", "user.email=323336409+KazTwT@users.noreply.github.com",
          "commit", "-m", f"{NAME}: turn {number}")
    sha = c.rev("HEAD")
    c.git(MAIN, "push", "origin", f"refs/heads/{BRANCH}:refs/heads/{BRANCH}", check=False)
    state["sha"] = sha
    state["turn"] = number
    save(state)
    emit(f"committed {sha[:12]} ({len(staged.splitlines())} files)")
    return sha


def brief(state, gate_note=""):
    text = BRIEF.read_text(encoding="utf-8") if BRIEF.is_file() else "(missing brief)"
    return (
        text
        + "\n\nWORKING RULES:\n"
        f"- Work only inside {WT} on branch {BRANCH}. Never touch the main checkout, other "
        "worktrees, other branches, or the harness folder. Never push.\n"
        "- Do NOT commit; this controller commits after every turn.\n"
        "- Use shell HTTP (Invoke-WebRequest or curl) for web research; the browser tool is "
        "disabled in this run and will hang.\n"
        "- Keep V10.1 intact: RTH-close signals, SMA200 + 1.25% buffer, 20-day vol ladder, "
        "session-N close -> N+1 open, cash-only $0 margin.\n"
        "- Do not weaken or delete an existing test.\n"
        f"- Write the required artifact at `{SPEC}`.\n\n"
        "DEFINITION OF DONE: the guarded gate passes (check, makemigrations --check, and the "
        "full trading portfolio suite), the artifact exists and is complete, and you reply "
        "with a line containing exactly DONE. Until then, keep working.\n"
        + (("\nLAST GATE OUTPUT:\n" + gate_note[-3000:]) if gate_note else "")
    )


def _run(command, cwd, env, on_line, timeout):
    spawn = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                 encoding="utf-8", errors="replace")
    if os.name == "nt":
        spawn["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        spawn["start_new_session"] = True
    proc = subprocess.Popen(command, **spawn)
    expired = {"value": False}

    def kill():
        expired["value"] = True
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                pass

    timer = threading.Timer(timeout, kill)
    timer.daemon = True
    timer.start()
    collected = []
    last = {"at": time.monotonic()}
    stall = STALL_SECONDS

    def watchdog():
        while proc.poll() is None:
            time.sleep(5)
            if stall and time.monotonic() - last["at"] > stall:
                expired["reason"] = f"no output for {stall}s"
                kill()
                return

    if stall:
        thread = threading.Thread(target=watchdog, daemon=True)
        thread.start()
    try:
        for line in proc.stdout:
            collected.append(line)
            last["at"] = time.monotonic()
            on_line(line)
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            kill()
    if expired["value"]:
        why = expired.get("reason") or f"turn exceeded {timeout}s"
        raise RuntimeError(f"{why} and was killed")
    return subprocess.CompletedProcess(command, proc.returncode, "".join(collected), "")


def run_turn(session, prompt, number, state):
    command = [str(base.OPENCODE), "run", "--model", MODEL, "--format", "json",
               "--auto", "--agent", "build"]
    if session:
        command += ["--session", session]
    command.append(prompt)
    config_file = os.environ.get("OPENCODE_CONFIG_FILE", "opencode-overnight.jsonc")
    env = dict(os.environ, OPENCODE_CONFIG=str(HARNESS / config_file),
               PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    emit(f"\n===== {NAME} turn {number} | {time.strftime('%Y-%m-%d %H:%M:%S')} =====")
    stream = {"text": "", "session": session}

    def handle(raw):
        line = raw.rstrip("\n")
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        etype = event.get("type")
        if event.get("sessionID"):
            stream["session"] = event["sessionID"]
            if event["sessionID"] != state.get("session"):
                state["session"] = event["sessionID"]
                save(state)
        if etype == "error":
            raise RuntimeError(f"OpenCode error: {event.get('error')}")
        if etype == "tool":
            part = event.get("part", {})
            name = part.get("name") or part.get("tool") or "tool"
            status = (part.get("state") or {}).get("status", "unknown")
            emit(f"[tool] {name} ({status})")
            return
        if etype == "text":
            text = event.get("part", {}).get("text", "")
            if not text:
                return
            previous = stream["text"]
            delta = text[len(previous):] if previous and text.startswith(previous) else text
            stream["text"] = text
            if delta:
                emit(delta)

    result = _run(command, str(WT), env, handle, TURN_TIMEOUT)
    if result.returncode:
        raise RuntimeError(f"OpenCode exited {result.returncode}: {(result.stdout or '')[-2000:]}")
    return (stream["text"] or "").strip(), stream.get("session")


def main():
    global NAME, WT, BRANCH, STATE, LOG, SPEC, BRIEF, HANDLE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--base", default="loop/integration")
    parser.add_argument("--brief", required=True)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--turns", type=int, default=MAX_TURNS)
    args = parser.parse_args()

    NAME = args.name
    WT = MAIN.parent / (MAIN.name + ".loop") / NAME
    BRANCH = f"loop/{NAME}"
    STATE = HARNESS / f"{NAME}-state.json"
    LOG = HARNESS / f"OpenCode {NAME} output.txt"
    SPEC = args.spec
    BRIEF = (HARNESS / args.brief) if not Path(args.brief).is_absolute() else Path(args.brief)
    HANDLE = LOG.open("a", encoding="utf-8", buffering=1)

    state = load()
    state.setdefault("session", None)
    state.setdefault("turn", 0)
    state.setdefault("done", False)
    state.setdefault("started", time.time())
    if state.get("done"):
        emit(f"{NAME} already finished")
        return 0

    ensure_worktree(args.base)
    state["base"] = state.get("base") or c.rev("HEAD")
    save(state)
    emit(f"track:    {NAME}")
    emit(f"worktree: {WT}")
    emit(f"branch:   {BRANCH} @ {c.rev('HEAD')}")

    gate_note = ""
    last_reply = ""
    for number in range(state["turn"] + 1, args.turns + 1):
        fresh = not state.get("session")
        prompt = brief(state, gate_note) if (number == 1 or fresh or not last_reply) else (
            f"Continue the {NAME} work. You are not done until the gate passes, `{SPEC}` is "
            "complete, and you reply with a line containing exactly DONE.\n\n"
            "LAST GATE OUTPUT:\n" + (gate_note[-3000:] or "(none)") +
            "\n\nYOUR PREVIOUS REPLY (tail):\n" + (last_reply[-2000:] or "(none)")
        )
        prompt = c.CHAT_RULE + prompt
        attempts = 0
        while True:
            try:
                last_reply, session = run_turn(state["session"], prompt, number, state)
                if session and session != state.get("session"):
                    state["session"] = session
                    save(state)
                break
            except Exception as exc:
                text = str(exc)
                fatal = ("Payment Required", "spending limit", "statusCode': 402",
                         "401 Unauthorized", "invalid_api_key", "invalid api key")
                if any(marker.lower() in text.lower() for marker in fatal):
                    emit(f"blocked: {text[:300]}")
                    state["blocked"] = text[:500]
                    save(state)
                    return 2
                attempts += 1
                if attempts > MAX_TURN_RETRIES:
                    emit(f"turn failed after {attempts} attempts: {exc}")
                    state["stopped_reason"] = "retry limit"
                    save(state)
                    return 2
                emit(
                    f"turn failed (attempt {attempts}/{MAX_TURN_RETRIES + 1}): {exc}; "
                    f"retrying in {RETRY_WAIT_SECONDS}s"
                )
                time.sleep(RETRY_WAIT_SECONDS)

        commit_turn(state, number)
        status, output, count = c.guarded_check(WT)
        gate_note = output
        emit(f"gate: {'PASSED' if status == 0 else 'FAILED'}" + (f" ({count} tests)" if count else ""))
        artifact = WT / SPEC
        has_artifact = artifact.is_file() and artifact.stat().st_size > 500
        said_done = bool(re.search(r"(?im)^\s*DONE\s*$", last_reply))
        state["last_gate"] = status
        state["last_reply"] = last_reply[-4000:]
        save(state)
        if said_done and status == 0 and has_artifact:
            state["done"] = True
            save(state)
            c.git(MAIN, "push", "origin", f"refs/heads/{BRANCH}:refs/heads/{BRANCH}", check=False)
            emit(f"DONE: {NAME} gate passed and `{SPEC}` is present on {BRANCH}")
            return 0
        if said_done and status != 0:
            emit("agent said DONE but the gate fails; continuing")
        if said_done and not has_artifact:
            emit("agent said DONE but the required artifact is missing; continuing")

    emit(f"{NAME} turn limit reached without a verified DONE")
    state["stopped_reason"] = "turn limit"
    save(state)
    return 1


if __name__ == "__main__":
    sys.exit(main())
