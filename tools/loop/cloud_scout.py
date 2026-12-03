"""Scout-only block for GitHub Actions.

Files issues; never edits, fixes or merges. Reuses the concurrent loop's
prompt, worktree and state helpers so behaviour matches the local pipeline.
"""

import os
import sys
import time
import traceback

import opencode_concurrent_loop as c

BUDGET_SECONDS = int(float(os.environ.get("SCOUT_BUDGET_MINUTES", "300")) * 60)
REQUIRED = int(os.environ.get("SCOUT_REQUIRED_STREAK", "20"))


def one_hunt(state, runner):
    snapshot = c.integration_sha()
    if not snapshot:
        raise RuntimeError("loop/integration branch is missing")
    c.update_worktree(c.SCOUT_WT, snapshot)

    numbers, issues, error = c.multi.fetch_issues(c.MAIN_PROJECT, state.get("repo"))
    if numbers is None:
        print(f"github unavailable: {error}", flush=True)
        return None

    verified = set(state.get("verified") or [])
    in_flight = c.issues_in_range(snapshot, c.fixer_tip())
    issues_text = c.issue_lines(issues, verified | in_flight)
    hunt = int(state.get("hunts", 0)) + 1
    area, description = c.multi.HUNT_AREAS[
        int(state.get("hunt_index", 0)) % len(c.multi.HUNT_AREAS)]
    mandatory = (hunt - int(state.get("last_improvement_hunt", 0))) >= 2
    prompt = c.scout_prompt(state, issues_text, in_flight, snapshot, hunt,
                            REQUIRED, area, description, mandatory)

    before_paths = c.multi.tracked_changes(c.SCOUT_WT)
    before_head = c.multi.head_commit(c.SCOUT_WT)
    try:
        _, summary = c.role_turn(state, c.SCOUT_WT, "scout", prompt,
                                 state["sessions"].get("scout"), "Bug Scout", runner)
    except RuntimeError as exc:
        if "Session not found" in str(exc):
            # The saved chat does not exist on this runner (fresh state or a
            # different machine). Drop it and let OpenCode create a new one.
            state["sessions"].pop("scout", None)
            c.save_state(state)
            _, summary = c.role_turn(state, c.SCOUT_WT, "scout", prompt, None,
                                     "Bug Scout", runner)
        else:
            raise
    violation = c.multi.readonly_violation(c.SCOUT_WT, before_paths, before_head)
    if violation:
        print(f"readonly violation: {violation}", flush=True)
        raise RuntimeError(violation)

    after_numbers, _, _ = c.multi.fetch_issues(c.MAIN_PROJECT, state.get("repo"))
    new = (after_numbers - numbers) if after_numbers is not None else set()
    state["hunts"] = hunt
    state["hunt_index"] = int(state.get("hunt_index", 0)) + 1
    state["scout_report"] = summary
    c.save_state(state)
    print(f"hunt {hunt} complete ({area}): {len(new)} new issue(s)", flush=True)
    return new


def main():
    state = c.load_state()
    state["done"] = False
    state.pop("stop_reason", None)
    state["sessions"] = state.get("sessions") or {}
    state["role_turns"] = state.get("role_turns") or {}
    state.setdefault("repo", "KazTwT/Algorithmic-trading-UwU")

    runner = c.JobRunner("scout")
    deadline = time.time() + BUDGET_SECONDS
    hunts = 0
    failures = 0
    while time.time() < deadline - 120:
        try:
            new = one_hunt(state, runner)
            if new is None:
                failures += 1
                if failures >= 3:
                    print("github unreachable three times; stopping", flush=True)
                    return 2
                time.sleep(60)
                continue
            failures = 0
            hunts += 1
        except Exception as exc:  # keep the block alive across one bad turn
            failures += 1
            print(f"hunt failed ({failures}/3): {exc}", flush=True)
            traceback.print_exc()
            if failures >= 3:
                return 1
            time.sleep(30)
    print(f"block complete: {hunts} hunt(s)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
