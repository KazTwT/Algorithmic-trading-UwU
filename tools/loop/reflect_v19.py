#!/usr/bin/env python3
"""Stop-and-think stage for the V19 council.

The seven research lanes each see only their own last result, so left alone they
keep mutating whatever they were doing last. This script does the opposite: it
reads every lane's latest measured result, lays them side by side, and asks one
question - which mechanism has the highest probability of clearing the after-tax
bar at a drawdown the operator can actually survive?

Output is `council/reflection.json`:

    {
      "verdict": "...",
      "focus_lane": "...",
      "focus_mechanism": "...",
      "decisive_test": "...",
      "falsifier": "...",
      "ranked": [{"lane": ..., "mechanism": ..., "cagr": ..., "drawdown": ...,
                  "required_cagr": ..., "gap": ..., "why": ...}],
      "frozen": [{"lane": ..., "reason": ...}],
      "operator_note": "..."
    }

It is written to main and checked out into every lane branch, so the next council
cycle reads it before proposing anything.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

LANES = ("concentrated", "event", "statarb", "macro", "intraday", "tax", "meta")
MODEL = os.environ.get(
    "COUNCIL_MODEL", "tokenrouter/deepseek/deepseek-v4.1-flash-1017-free"
)
TIMEOUT = int(os.environ.get("REFLECT_TIMEOUT", "2400"))
MAX_RETRIES = max(0, int(os.environ.get("COUNCIL_MAX_RETRIES", "2")))

PROMPT = """You are the V19 strategy council stopping to think, not to build.

Seven independent research lanes have each produced a measured result. None of
them clears the after-tax bar on its own. Before another burst of attempts, your
job is to be the adult in the room: read all the evidence, rank it honestly, and
decide where the next unit of effort has the best chance.

Do NOT propose a menu of variations. Do NOT flatter weak results. Do NOT pick
the most polished writing. The only question that matters: which mechanism, if
it survived a frozen out-of-sample test, is most likely to produce the highest
after-tax CAGR at <=30% drawdown without hidden leverage or a banned-family
relabel? The 40% tuition bar is no longer a veto: rank by achievable return, and
name the one lane most likely to beat the best result measured so far.

Rules:
- In-sample results are leads, not evidence. A 44% in-sample CAGR with a -60%
  drawdown is a hypothesis to de-lever and re-test, never a pass.
- A number that is positive only because of a cost bug, long beta, or one
  regime is dead. Say so plainly.
- Prefer one decisive experiment over seven mediocre ones.
- If the honest answer is that a lane should stop, say stop and give the reason.
- An additive edge (tax-loss harvesting is the only one) is never frozen for
  lack of a host. Freeze only its standalone claim; keep the lane alive with the
  harvest-on vs harvest-off ablation on its own book, judged on the increment.
  A standalone after-tax CAGR without that control is not evidence of tax alpha.
- Never conclude "best possible", "good enough" or "stop the search". A lane may
  be frozen only with a specific measured falsifier (beta, relabel, cost
  artifact, failed frozen holdout). If the best after-tax CAGR has not moved for
  two cycles, the next cycle must change the causal mechanism, not settle.
- Judge a gate or overlay on its NET: premium over the best single leg minus the
  CAGR cost of the drawdown control needed to reach <=30%. A 5pp premium and a
  5pp de-risking cost cancel; do not name such a lane the focus as if the
  premium were free.
- The operator is a real person with a real $100k and a real tuition bill. Write
  for him: plain language, no jargon padding.

Answer in ONE JSON object, nothing else, exactly this shape:
{
  "verdict": "two or three sentences: the honest state of the search",
  "focus_lane": "one of concentrated|event|statarb|macro|intraday|tax|meta",
  "focus_mechanism": "the one mechanism with the best chance, in words",
  "decisive_test": "the exact run that would settle it: data, window, costs, fills",
  "falsifier": "the number or condition that kills it",
  "ranked": [
    {"lane":"...","mechanism":"...","cagr":0.0,"drawdown":0.0,
     "required_cagr":0.0,"gap":0.0,"why":"one sentence"}
  ],
  "frozen": [{"lane":"...","reason":"..."}],
  "operator_note": "one short paragraph in plain language for the operator"
}
Order `ranked` best-chance first. Include every lane that has a measured result.
`gap` is required_cagr minus measured cagr as a decimal fraction.
"""


def sh(*args: str) -> str:
    result = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return result.stdout.strip()


def collect_evidence() -> tuple[list[dict], list[str]]:
    """Read every lane's latest.json straight out of its branch."""
    evidence: list[dict] = []
    missing: list[str] = []
    sh("git", "fetch", "-q", "origin", "+refs/heads/loop/*:refs/remotes/origin/loop/*")
    for lane in LANES:
        ref = f"origin/loop/v19-{lane}:council/latest.json"
        raw = sh("git", "show", ref)
        if not raw:
            missing.append(lane)
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            missing.append(lane)
            continue
        evidence.append({"lane": lane, **payload})
    return evidence, missing


def render(evidence: list[dict], missing: list[str]) -> str:
    lines = [PROMPT, "\n=== MEASURED EVIDENCE PER LANE ===\n"]
    for item in sorted(evidence, key=lambda e: e.get("run_utc") or ""):
        reasons = item.get("gatekeeper_reasons") or []
        lines.append(
            f"\n--- lane: {item['lane']} | run {item.get('run_utc')} ---\n"
            f"consensus={item.get('consensus')} verdict={item.get('gatekeeper_verdict')} "
            f"stage={item.get('stage')}\n"
            f"strategy={item.get('strategy_name')} lineage={item.get('lineage')}\n"
            f"cagr_oos={item.get('cagr_oos')} max_drawdown={item.get('max_drawdown_measured')} "
            f"stage_a_cagr={item.get('stage_a_cagr')} stage_a_dd={item.get('stage_a_drawdown')}\n"
            f"after_tax_path_a={item.get('after_tax_path_a')} "
            f"after_tax_path_b={item.get('after_tax_path_b')} "
            f"required_cagr={item.get('required_cagr')}\n"
            f"improved={item.get('improved')} action={item.get('action')}\n"
            f"change_this_cycle={item.get('change_this_cycle')}\n"
            f"next_test={item.get('next_test')}\n"
        )
        for reason in reasons:
            lines.append(f"  gatekeeper: {reason}\n")
    if missing:
        lines.append(f"\nLanes with no committed result: {', '.join(missing)}\n")
    lines.append(
        "\nThe operator has flagged the macro lane's +44.93% in-sample CAGR as the "
        "most interesting number so far, while the gatekeeper rejected it for a "
        "-60% drawdown and no frozen holdout. Judge whether a de-levered version "
        "of that mechanism deserves to be the focus, or whether something else "
        "has a better prior.\n"
    )
    return "".join(lines)


def ask(prompt: str) -> str:
    command = [
        "opencode",
        "run",
        "--model",
        MODEL,
        "--agent",
        "plan",
        "--format",
        "json",
        "--auto",
        prompt,
    ]
    last_error = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT,
            )
            if result.returncode:
                raise RuntimeError(
                    f"opencode exited {result.returncode}: "
                    f"{(result.stdout or result.stderr or '')[-2000:]}"
                )
            text = ""
            for raw in result.stdout.splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "error":
                    raise RuntimeError(str(event.get("error")))
                if event.get("type") == "text":
                    chunk = (event.get("part") or {}).get("text", "")
                    if chunk:
                        text = chunk
            if text.strip():
                return text.strip()
            raise RuntimeError("OpenCode returned no response text")
        except Exception as exc:  # noqa: BLE001 - retry all provider failures
            last_error = str(exc)
            if attempt >= MAX_RETRIES:
                break
            print(
                f"reflection: attempt {attempt + 1}/{MAX_RETRIES + 1} failed: "
                f"{last_error[:300]}; retrying",
                flush=True,
            )
    raise SystemExit(f"reflection failed: {last_error}")


def extract_json(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reflection output")
    return json.loads(text[start : end + 1])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path("council/reflection.json")
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="write the rendered prompt to council/reflection_prompt.txt and exit",
    )
    args = parser.parse_args()

    evidence, missing = collect_evidence()
    if not evidence:
        raise SystemExit("no lane results found; nothing to reflect on")

    prompt = render(evidence, missing)
    if args.dry_run:
        out = Path("council") / "reflection_prompt.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(prompt, encoding="utf-8")
        print(f"wrote {out} ({len(prompt)} chars, {len(evidence)} lanes)")
        return 0

    text = ask(prompt)
    try:
        reflection = extract_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"reflection output was not valid JSON: {exc}")

    reflection["generated_utc"] = datetime.now(tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    reflection["model"] = MODEL
    reflection["lanes_with_results"] = len(evidence)
    reflection["lanes_missing"] = missing

    # A focus lane that is also frozen cannot act on its own decisive test.
    # Drop the focus from `frozen`, and never leave the whole council frozen.
    focus = reflection.get("focus_lane")
    frozen = [
        entry
        for entry in (reflection.get("frozen") or [])
        if entry.get("lane") != focus
    ]
    reflection["frozen"] = [
        entry
        for entry in (reflection.get("frozen") or [])
        if entry.get("lane") != focus
    ]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(reflection, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(reflection, indent=2), flush=True)
    print(f"\nwrote {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
