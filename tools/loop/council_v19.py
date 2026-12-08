#!/usr/bin/env python3
"""Run a shared-transcript strategy council through the OpenCode CLI.

Each role sees every earlier message and replies by name. The council must
invent its own strategy; V6 is a reference case, not a book to copy.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MODEL = os.environ.get(
    "COUNCIL_MODEL", "tokenrouter/deepseek/deepseek-v4.1-flash-1017-free"
)
MIN_CAGR = float(os.environ.get("COUNCIL_MIN_CAGR", "0.35"))
MAX_RETRIES = max(0, int(os.environ.get("COUNCIL_MAX_RETRIES", "2")))
TURN_TIMEOUT = int(os.environ.get("COUNCIL_TURN_TIMEOUT", "1200"))
RETRY_WAIT = int(os.environ.get("COUNCIL_RETRY_WAIT", "15"))

MANDATE = f"""
COUNCIL MANDATE
- Invent a new strategy. Do not select, relabel, or assemble a predetermined
  book. You may combine independent economic edges only if you can explain why
  each should persist after costs.
- ORIGINALITY RULE: V10.1, V11, V16, V17, V18, CTC, VTC, the plain TQQQ/SMA200
  control, or any named public strategy may be used only as a control or a
  reference. None may be the final answer, even with different weights. The
  final design must be a new composite created in this council, and it must
  include an ablation showing that each of its components adds return or
  drawdown protection after costs. A rename is an automatic rejection.
- Target 35-50% net out-of-sample CAGR with low drawdown. 35% is the hard floor.
  Never claim PASS below 35%, and never lower the bar. 40-50% with low drawdown
  is the preferred outcome.
- Free data only: Yahoo daily bars, committed CSV snapshots, ETF wrappers, VIX
  indices. No crypto, paid data, options-chain data, subscriptions, live orders,
  or credentials.
- Paper only. Do not edit V10.1, broker, execution, live risk, or settings code.
- Every claim must name its data, window, costs, fill rule, point-in-time
  handling, and reproducibility command. In-sample, gross, biased, stale, or
  unfinished results are not promotion evidence.
- Keep-only-if-better: compare against the honest baseline on the same dates,
  capital, costs, and next-open fills. State the gap to 35% explicitly.
- V6 REFERENCE: the operator reports that the retired V6 engine made a very
  large one-day P&L. Use that as the motivating clue, not as proof. Read the
  retired code at `4f9e843^:trading/services/strategy_v6.py`, plus
  `docs/strategy_v11.md` and `tools/loop/track-v11-perpetual.md`. Extract the
  mechanics that could explain the result: 12-35 positions, 15-25 target,
  momentum/trend/quality ranking, 16% vol target, half-Kelly 8.31%, pyramiding
  at +10%/+25%, wide ATR/clamped stops, chandelier/breakeven ratchets, 1.25x
  only in a strong bull. Verify any historical claim before repeating it.
- The council must produce ONE decisive next experiment, not a menu, with a
  numeric keep/kill threshold.
- FAST DESIGN ROUND: do not download data or run long backtests during a council
  turn. Read existing evidence, argue, and produce the design. Keep each message
  under 900 words so the next cycle can start quickly. Implementation belongs in
  the separate builder track after the council names one experiment.
"""


@dataclass(frozen=True)
class Role:
    name: str
    agent: str
    instruction: str


ROLES = (
    Role(
        "V6 Analyst",
        "plan",
        "Reconstruct what V6 actually did and what could explain a large one-day "
        "P&L. Separate signal, sizing, compounding, stops, leverage and luck. "
        "Name the exact evidence you found and what remains unproven.",
    ),
    Role(
        "Builder",
        "build",
        "Generate at least three genuinely different mechanisms, kill the two "
        "weakest yourself, then propose one original composite. It must not be "
        "CTC, VTC, V10.1, V11, V16, V17, V18, or a renamed family. Specify "
        "universe, signals, sizing, rebalance cadence, risk overlay, "
        "gross/financing limits, costs, execution, the exact novel interaction, "
        "the ablation that proves each component adds value, and the one cheap "
        "experiment to run first. Do not copy V6. "
        "If you implement code, keep it inside `trading/services/strategy_v19*`, "
        "`tools/*v19*`, `docs/strategy_v19*`, or matching tests; never edit V10.1, "
        "broker, execution, live risk, or settings code.",
    ),
    Role(
        "Red Team",
        "plan",
        "Attack the proposal. Find hidden beta, duplicated factors, survivorship, "
        "lookahead, cost drag, drawdown fragility, and the exact market path that "
        "breaks it. If it is an existing strategy or a renamed family, say so and "
        "reject it outright. Offer a concrete repair or a genuinely new mechanism, "
        "not vague doubt.",
    ),
    Role(
        "Gatekeeper",
        "plan",
        "Audit against the 35% floor and the evidence rules. Reject any final "
        "answer that is a renamed existing book or has no ablation proving its "
        "components add value. End with one JSON line: "
        '{"verdict":"REJECT","cagr_oos":null,"max_drawdown":null,'
        '"reasons":["..."]}. PASS is allowed only for measured net OOS CAGR '
        ">= 0.35 with a documented drawdown.",
    ),
    Role(
        "Strategist",
        "plan",
        "Synthesize the debate into one decision: the strongest original design, "
        "the exact next test, the numeric PASS/KILL thresholds, and the gap to "
        "40-50%. Do not crown the most polished earlier proposal. If it is an "
        "existing strategy or a rename, reject it and create the new composite "
        "yourself. Do not let the council settle for a lower target. End with one "
        'JSON line: {"strategy_name":"NEW_NAME","new_composite":true,'
        '"components":["..."],"novel_interaction":"...",'
        '"ablation":"...","next_test":"...","consensus":true,'
        '"pass_cagr":0.40,"kill_cagr":0.35,"max_drawdown":0.35}.',
    ),
)


def run_agent(role: Role, prompt: str, session: str | None) -> tuple[str, str]:
    command = [
        "opencode",
        "run",
        "--model",
        MODEL,
        "--agent",
        role.agent,
        "--format",
        "json",
        "--auto",
    ]
    if session:
        command += ["--session", session]
    command.append(prompt)
    last_error = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TURN_TIMEOUT,
            )
            if result.returncode:
                raise RuntimeError(
                    f"OpenCode exited {result.returncode}: "
                    f"{(result.stdout or result.stderr or '')[-3000:]}"
                )
            text = ""
            active_session = session or ""
            for raw in result.stdout.splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if event.get("sessionID"):
                    active_session = str(event["sessionID"])
                if event.get("type") == "error":
                    raise RuntimeError(str(event.get("error")))
                if event.get("type") == "text":
                    chunk = (event.get("part") or {}).get("text", "")
                    if chunk:
                        text = chunk
            if text.strip() and active_session:
                return text.strip(), active_session
            raise RuntimeError("OpenCode returned no response text or session ID")
        except Exception as exc:  # noqa: BLE001 - retry all provider failures
            last_error = str(exc)
            if attempt >= MAX_RETRIES:
                break
            print(
                f"{role.name}: attempt {attempt + 1}/{MAX_RETRIES + 1} failed: "
                f"{last_error[:300]}; retrying in {RETRY_WAIT}s",
                flush=True,
            )
            time.sleep(RETRY_WAIT)
    raise RuntimeError(f"{role.name} failed after {MAX_RETRIES + 1} attempts: {last_error}")


def append(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")


def enforce_gatekeeper(text: str) -> dict:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "verdict" not in payload:
            continue
        cagr = payload.get("cagr_oos")
        if str(payload.get("verdict", "")).upper() == "PASS":
            if cagr is None:
                raise SystemExit("Gatekeeper policy violation: PASS without measured CAGR")
            value = float(cagr)
            if value > 1:
                value /= 100.0
            if value < MIN_CAGR:
                raise SystemExit(
                    f"Gatekeeper policy violation: PASS at {value:.2%} < {MIN_CAGR:.0%}"
                )
        return payload
    raise SystemExit("Gatekeeper policy violation: no machine-readable verdict")


BANNED_FINAL = {
    "v10",
    "v10.1",
    "v11",
    "v16",
    "v17",
    "v18",
    "ctc",
    "vtc",
    "tqqq-sma200",
}


def enforce_strategist(text: str) -> dict:
    payload = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "strategy_name" in candidate:
            payload = candidate
            break
    if payload is None:
        raise SystemExit(
            "Strategist policy violation: no machine-readable new-strategy declaration"
        )
    name = str(payload.get("strategy_name", "")).strip()
    normalized = name.lower().replace("_", "-").replace(" ", "-")
    if not name:
        raise SystemExit("Strategist policy violation: unnamed strategy")
    if normalized in BANNED_FINAL or any(
        normalized.startswith(banned + "-") for banned in BANNED_FINAL
    ):
        raise SystemExit(
            f"Strategist policy violation: '{name}' is a relabeled predetermined strategy"
        )
    if payload.get("new_composite") is not True:
        raise SystemExit(
            f"Strategist policy violation: '{name}' is not declared a new composite"
        )
    for field, minimum in (("kill_cagr", 0.35), ("pass_cagr", 0.40)):
        value = float(payload.get(field, -1))
        if value < minimum:
            raise SystemExit(
                f"Strategist policy violation: {field}={value:.2f} below {minimum:.2f}"
            )
    drawdown = float(payload.get("max_drawdown", 9))
    if drawdown > 0.35:
        raise SystemExit(
            f"Strategist policy violation: max_drawdown={drawdown:.2f} above 0.35"
        )
    if payload.get("consensus") is not True:
        raise SystemExit(
            f"Strategist policy violation: '{name}' has no declared council consensus"
        )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--transcript", type=Path, default=Path("docs/strategy_v19_council.md"))
    parser.add_argument("--max-transcript-chars", type=int, default=60000)
    args = parser.parse_args()
    if args.rounds < 1:
        raise SystemExit("--rounds must be >= 1")

    stamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    append(
        args.transcript,
        f"\n\n# V19 council run - {stamp}\n\nModel: `{MODEL}`\n\nMANDATE\n{MANDATE}\n",
    )

    sessions: dict[str, str | None] = {role.name: None for role in ROLES}
    history: list[str] = []
    if args.transcript.is_file():
        prior = args.transcript.read_text(encoding="utf-8")
        if prior.strip():
            history.append(
                "\nPRIOR COUNCIL TRANSCRIPT (for continuity only; it is not "
                "evidence and its proposals are not automatically adopted):\n"
                + prior[-args.max_transcript_chars :]
            )

    gatekeeper_payload: dict = {}
    strategist_payload: dict = {}
    for round_number in range(1, args.rounds + 1):
        header = f"\n---\n\n## Round {round_number}\n"
        append(args.transcript, header)
        history.append(header)
        for role in ROLES:
            recent = "\n".join(history)
            if len(recent) > args.max_transcript_chars:
                recent = recent[-args.max_transcript_chars :]
            prompt = (
                f"{MANDATE}\n\nYou are {role.name} in a live, multi-round council. "
                "Read the shared transcript below and reply as yourself. You are "
                "speaking to the other named members, not to an anonymous user. "
                f"Address disagreements directly.\n\n{role.instruction}\n\n"
                f"SHARED TRANSCRIPT SO FAR:\n{recent}\n\n"
                f"Write {role.name}'s Round {round_number} message now. Be concrete "
                "and numerically explicit. Do not restate the whole mandate."
            )
            print(f"\n===== Round {round_number} | {role.name} =====", flush=True)
            text, sessions[role.name] = run_agent(
                role, prompt, sessions[role.name]
            )
            if role.name == "Gatekeeper":
                gatekeeper_payload = enforce_gatekeeper(text)
            if role.name == "Strategist":
                strategist_payload = enforce_strategist(text)
            block = f"\n### {role.name}\n\n{text}\n"
            append(args.transcript, block)
            history.append(block)
            print(text, flush=True)

    append(
        args.transcript,
        "\n---\n\n## Run complete\n\n"
        "The council transcript is an artifact, not a promotion. No live trading "
        "or paper eligibility is granted by this run.\n",
    )
    latest = {
        "run_utc": stamp,
        "model": MODEL,
        "consensus": strategist_payload.get("consensus") is True,
        "strategy_name": strategist_payload.get("strategy_name"),
        "new_composite": strategist_payload.get("new_composite"),
        "components": strategist_payload.get("components", []),
        "novel_interaction": strategist_payload.get("novel_interaction"),
        "ablation": strategist_payload.get("ablation"),
        "next_test": strategist_payload.get("next_test"),
        "pass_cagr": strategist_payload.get("pass_cagr"),
        "kill_cagr": strategist_payload.get("kill_cagr"),
        "max_drawdown": strategist_payload.get("max_drawdown"),
        "gatekeeper_verdict": gatekeeper_payload.get("verdict"),
        "gatekeeper_reasons": gatekeeper_payload.get("reasons", []),
        "transcript": str(args.transcript),
    }
    latest_path = Path("council") / "latest.json"
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    latest_path.write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {args.transcript}", flush=True)
    print("CONSENSUS_JSON " + json.dumps(latest), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
