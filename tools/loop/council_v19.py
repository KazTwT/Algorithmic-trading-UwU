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
MIN_CAGR = float(os.environ.get("COUNCIL_MIN_CAGR", "0.0"))
MAX_RETRIES = max(0, int(os.environ.get("COUNCIL_MAX_RETRIES", "2")))
TURN_TIMEOUT = int(os.environ.get("COUNCIL_TURN_TIMEOUT", "1200"))
BUILDER_TIMEOUT = int(os.environ.get("COUNCIL_BUILDER_TIMEOUT", "1800"))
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
- BANNED PRIMARY ENGINES: price trend/time-series momentum, cross-sectional
  momentum, low-vol or volatility-contraction sector spreads, beta-neutral
  equity long/short, VIX/volatility-risk-premium timing, carry, short-term
  reversal, calendar seasonality, risk parity, and leveraged-ETF trend
  wrapping. These may be controls, hedges, or small overlays, but they may NOT
  be the primary return engine. If most of the proposed return comes from one
  of them, it is a relabel and must be rejected.
- NEW-MECHANISM REQUIREMENT: name a specific market behavior or data-generating
  process that previous V19 candidates did not use, explain why it should
  persist after costs, and identify which two banned families the idea is
  closest to and why it is genuinely different. The Strategist must declare the
  primary engine family in the final JSON.
- FROM-SCRATCH ENGINE RULE: do not shop for a named strategy, factor, or public
  model. Start from an observed market behavior and construct the state machine
  yourself: entry, exit, sizing, risk, and execution, all as exact code rules.
  V6 is an engineering reference only (broad book, inverse-vol sizing,
  asymmetric exits, pyramiding). Its signal is not a template. If the idea
  cannot be written as deterministic code and run against the committed data,
  it is not a proposal.
- STOCK DATA: `origin/loop/v11-stocks:data/yahoo_stocks` holds 69 individual
  large-cap CSVs (current survivors). Use them for exploratory stock-level
  tests because V6 traded single names, but label every result
  survivorship-biased and non-promotable until a point-in-time membership file
  exists. Do not claim an investable edge from that snapshot.
- ETF DAILY PATH CLOSED: every new Stage A proposal must use the 69-stock
  snapshot (or a larger stock universe), not the 17-ETF daily tree. The
  ETF-only daily families have been exhausted and falsified. Stage A may find a
  high-return stock engine; Stage B must then solve the <=30% drawdown and
  point-in-time validation gates.
- FREE DATA BUNDLE: `/tmp/v19_stocks` holds the 69 stock CSVs,
  `/tmp/v19_sp1500` holds the current S&P 500 + 400 + 600 Yahoo snapshot,
  `/tmp/v19_extra` holds a broad free ETF/leverage/VIX set, and
  `/tmp/v19_macro` holds free FRED yields, credit spreads, VIX and macro series.
  Alpaca IEX minute bars are available through `ALPACA_API_KEY`,
  `ALPACA_SECRET_KEY` and `ALPACA_BASE_URL`. Use these directly. They are all
  free; do not download paid data. The stock lists are survivorship-biased and
  non-promotable until a point-in-time membership file exists.
- AS-FILED FUNDAMENTALS (point-in-time): if `SEC_FUNDAMENTALS_DIR` is set, the
  SEC Financial Statement Data Sets panel is already restored there. Read
  `panel.csv.gz` (columns: adsh, cik, name, sic, form, period, fy, fp, filed,
  accepted, prevrpt, tag, ddate, qtrs, uom, value) and `manifest.json`. It
  contains `PaymentsForRepurchaseOfCommonStock`,
  `EntityCommonStockSharesOutstanding`, operating income, revenue, CFO, capex,
  debt, cash, equity and interest tags for 2011-2024, each with the filing's
  `accepted` timestamp and `qtrs` (0=instant, 1=quarter, 4=annual). Use
  `accepted` for the point-in-time as-of join and never a later restatement.
  FSDS covers us-gaap facts; `EntityCommonStockSharesOutstanding` (a dei cover
  tag) is mostly absent, so prefer `CommonStockSharesOutstanding` for share
  counts and treat the dei tag as optional. If the directory is absent, say so
  and run the non-fundamental part; do not fabricate fundamentals.
- CONCENTRATED-STOCK LANE: single-stock concentration is explicitly allowed in
  Stage A research. The operator held LLY for roughly a year and reports about
  20% return; LLY is in the S&P 500 snapshot. Treat that as a clue to design a
  repeatable selection-and-hold rule, not as evidence. Never select stocks
  because you already know they won. Test 1–5 name concentration, holding
  periods, add/trim rules and drawdown controls against diversified controls.
- UNIVERSE RULE: the 69-name snapshot is too small for a cross-sectional test.
  39/69 coverage cannot distinguish signal from data-availability selection.
  Measure the cross-section on the FREE FUNDAMENTALS INTERSECTION: tickers that
  have both a price series and the as-filed annual panel (target >=700 names).
  Report coverage and use a survivorship-matched benchmark. A 69-name result is
  diagnostic only; never let a 69-name coverage shortfall consume a cycle.
- THREE-WAY REPORT: any gate, overlay or control claim must report all three
  numbers together: (1) the premium versus the best single-leg control, (2) the
  CAGR cost of the drawdown control used to reach <=30%, and (3) net =
  premium - cost. A premium reported without its drawdown-control cost is not
  admissible evidence, because a 5pp gate premium and a 5pp Stage-B cost cancel.
- ITERATION RULE: each lane owns ONE named candidate lineage that persists
  across cycles on that lane's branch. Improve it; do not restart from zero.
  The lineage is the council's own prior invention. Never replace it with, or
  migrate it toward, a named public strategy, factor, model or book; improving
  your own code is the goal, adopting someone else's is still banned.
  At the start of a cycle, load `council/latest.json` (the lane's own previous
  result) and restate: the lineage name, the best measured net out-of-sample
  CAGR and max drawdown so far, and the single largest reason it is below
  target. Then make EXACTLY ONE change - entry, exit, sizing, universe, hedge,
  cost model or regime filter - and re-run the SAME measurement on the SAME
  window and costs. Keep the change only if it improves net OOS CAGR without
  materially worsening drawdown; otherwise revert it and say why.
  Start a new lineage only when the current one has been rejected after three
  consecutive improvement attempts, or when a genuinely different mechanism is
  proven necessary. Even then, record the old lineage and the reason it died.
- STOP-AND-THINK RULE: a cycle that begins by proposing a new variant is a
  failed cycle. First write, in plain prose: (1) what the last measured result
  actually proved, (2) which specific hypothesis now has the highest prior
  probability of clearing the after-tax bar at <=30% DD, (3) what single number
  would falsify it. Only then propose. Repeating variations of a mechanism that
  has already failed twice is forbidden; if the last two attempts failed, the
  lane must either state a genuinely new causal mechanism or retire. A lane
  named as the focus in `council/reflection.json` spends its whole cycle on that
  one decisive experiment, not on a menu.
- ANTI-OVERFIT RAIL: an improvement that appears only in-sample, only at one
  exact threshold, or only after dropping a bad regime is a regression, not
  progress. Every kept change must also be shown on the out-of-sample segment.
  Do not tune to the holdout. More iterations must raise evidence quality, not
  reduce it; if a lineage only improves by becoming more fragile, kill it.
- ROTATION RULE: within a cycle, component families must still be genuinely
  independent, and a lineage may not be re-created under a new name. Across
  lineages, avoid duplicating the same engine family. A rename is still an
  automatic rejection.
- OVERLAY RULE: an additive edge (tax-loss harvesting) can be born inside a book
  that fails the absolute bar. Do not abandon it for lack of a qualifying host:
  its keep criterion is the increment, not the level. Measure the identical
  holdings with harvesting disabled and enabled over the same window, costs and
  fills. Keep the overlay only if the incremental after-tax CAGR is >= 3.0pp,
  drawdown is no worse by more than 2pp, wash-sale accounting is correct, and it
  survives a 2x cost stress. Report both numbers every time; a standalone
  after-tax CAGR with no harvest-off control is not evidence of tax alpha.
- CEILING RULE: "this is the best possible" is never a valid verdict, and no lane
  may retire on it. A lane may be retired only for a specific measured falsifier:
  the edge is beta, a relabel of a banned family, a cost artifact, or a failed
  frozen holdout. A 37% control and a 45% in-sample result already exist in this
  dataset, so a ~20% plateau is evidence of an unfinished search, not a ceiling.
  Only the operator can decide to stop the search.
- PLATEAU RULE: if the best measured after-tax CAGR is unchanged for two cycles,
  the next cycle must either change the causal mechanism or print the exact
  falsifier that blocks a higher number. Repeating a variation that already
  failed twice is forbidden; recommending a stop "because nothing else came up"
  is forbidden.
- STALE PRECONDITION RULE: a control or benchmark number that was computed on
  restated or proxy data is not a precondition for a run on the as-filed panel.
  Recompute the control on the current data and report its provenance (source,
  filing dates, coverage); never block a cycle waiting to reproduce a number
  from a superseded dataset. A reproduction demand older than two cycles is void.
- 23/5 REQUIREMENT: the market now trades 23 hours, 5 days. The bot does not
  need to sleep. Treat overnight/close-to-open and session-spanning holds as a
  first-class research source. Decompose P&L into overnight and intraday legs,
  charge +10 to +25 bps extra spread on overnight legs, and state that there is
  no continuous 23/5 history. Test overnight-only, flatten-at-open, and
  session-spanning variants. A 23/5 result is a structural hypothesis until it
  survives costs and out-of-sample data.
- FINAL SCORING TARGET: the operator's original plan ($100k in 2027, $100k/yr
  withdrawals 2030-2034) needs roughly a 40% after-tax CAGR. That plan is now a
  reference, not a veto: the operator has explicitly relaxed it. Optimise for the
  BEST ACHIEVABLE after-tax result instead of rejecting everything below 40%.
  The operative bar is the lane's own high-water mark (`council/best.json`): keep
  a change only if it beats the best measured after-tax CAGR without pushing the
  drawdown past 30%, and report the funding number as context.
- TWO PATHS, NO FORCED RESERVE: model both cases. Path A assumes the portfolio
  pays tuition: $100k withdrawals Sep 2030-Jun 2034 and report ruin/sequence
  risk. Path B assumes tuition is covered by other cash flow: no withdrawals,
  the portfolio compounds toward a house and a longer horizon. Do not force a
  tuition reserve bucket; report both terminal values and drawdowns so the
  operator can choose. A reserve is optional, never the default.
- TWO-STAGE SEARCH: Stage A must prove a high-CAGR return engine first.
  Target 40-50% net; a Stage A engine may run as high as 60% drawdown while
  being researched. Do not reject a Stage A engine merely because its DD is
  above 30%. Stage B then adds sizing, hedges, stops and regime controls to
  bring drawdown to <=30% while preserving a CAGR at or above the required CAGR, and must show the
  return/DD frontier before and after each control. Only Stage B can promote.
- NO TEST-GAMING: freeze every rule before the final holdout. Do not tune to
  the holdout, do not select the best of a parameter grid on the test window,
  do not drop bad years, and do not count in-sample or gross returns. Every
  candidate must survive a 12+ month holdout, 2x costs, a one-session signal
  delay, and 20 paper sessions before any real-money claim. If it only works at
  exact thresholds or after removing one bad regime, it is overfit and killed.
- PRIMARY OBJECTIVE: maximize net out-of-sample CAGR using free data, judged
  after tax. The hard floor is the `required_cagr` computed by
  `tools/v19_score.py` (currently about 0.40-0.45 depending on turnover);
  anything above it is welcome. Never claim PASS below it, and never lower it.
- RISK BUDGET: research may explore higher drawdown, but this is being prepared
  for a real $100k account. Nothing may be called a solution or promoted unless
  measured max drawdown is <= 30%, the worst month is >= -12%, the worst day is
  >= -6%, recovery from the deepest drawdown is <= 18 months, and the 2020 and
  2022 stress paths are shown. A candidate above 30% DD is a diagnostic only.
  The operator will panic at an unexplained 50% collapse; do not hand him one.
  Leverage is allowed only if explicit, financed, measured and stress-tested.
  Hidden leverage, stale marks, or unreported beta are automatic rejection.
- Free data only: Yahoo daily bars, committed CSV snapshots, ETF wrappers, VIX
  indices. No crypto, paid data, options-chain data, subscriptions, live orders,
  or credentials.
- Paper only. Do not edit V10.1, broker, execution, live risk, or settings code.
- Every claim must name its data, window, costs, fill rule, point-in-time
  handling, and reproducibility command. In-sample, gross, biased, stale, or
  unfinished results are not promotion evidence.
- Keep-only-if-better: compare against the honest baseline on the same dates,
  capital, costs, and next-open fills. State the gap to the required CAGR explicitly.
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


LANES = {
    "concentrated": (
        "Concentrated stock compounding: 1-5 names, long holding periods, "
        "repeatable selection rules, add/trim and crash controls. Use LLY as a "
        "clue, never as a stock pick based on known future returns."
    ),
    "event": (
        "Event and flow: volume/price shocks, liquidity provision, post-event "
        "drift, auction pressure, or forced-selling behavior. Do not relabel "
        "plain reversal or momentum."
    ),
    "statarb": (
        "Statistical arbitrage: beta-neutral or factor-residual stock/sector "
        "spreads, relative value, dispersion, and hedging. Measure residual beta "
        "in stress and report both legs."
    ),
    "macro": (
        "Macro and leverage: FRED yields/credit, VIX term structure, regimes, "
        "ETF wrappers and explicit leverage. Measure beta, financing and "
        "drawdown, not just headline return."
    ),
    "intraday": (
        "23/5 intraday: Alpaca IEX minute bars, auction/open/close behavior, "
        "session-spanning versus flat-at-open, and realistic overnight/auction "
        "costs. No hidden daily-bar assumptions."
    ),
    "tax": (
        "Tax-aware compounding: minimize short-term realized gains, prefer "
        "long-term holds, low turnover and tax-loss harvesting, and compare "
        "pre-tax vs after-tax terminal wealth for the exact school schedule. "
        "Do not sacrifice the return/DD gate entirely for tax; report both."
    ),
    "meta": (
        "Meta-portfolio: read the latest results and code from the other lane "
        "branches (concentrated, event, statarb, macro, intraday, tax). Combine "
        "the strongest genuinely independent sleeves with risk parity or vol "
        "targeting, explicit leverage and a measured beta/DD budget. Do not "
        "invent another standalone sleeve; the job is portfolio construction."
    ),
}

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
        "Continue this lane's current candidate lineage rather than starting a "
        "new one. Read `council/latest.json` first. If no lineage exists, "
        "generate at least three genuinely different mechanisms, kill the two "
        "weakest yourself, and build one. If a lineage exists, take its lowest "
        "measured metric and fix exactly that: one change, one hypothesis, "
        "re-measured on the same window and costs. Its primary "
        "return engine must NOT be a banned family or a repackaged combination "
        "of trend, cross-sectional momentum, low-vol spreads, beta-neutral "
        "equity long/short, VIX/vol timing, carry, reversal, seasonality, risk "
        "parity, or leveraged-ETF trend. Start from a data-generating behavior "
        "previous rounds did not use. Build the exact state machine as code, not "
        "a concept menu. Include a 23/5 overnight or session-spanning arm, not "
        "only a regular-hours arm. Put the engine in "
        "`trading/services/strategy_v19_<name>.py` and a deterministic runner "
        "in `tools/v19_<name>.py`, then run it on the committed 17-ETF snapshot "
        "if the data is sufficient; report the result or the exact data blocker. "
        "Specify "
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
        "breaks it. Attack the 23/5 premise specifically: overnight liquidity, "
        "gap risk, auction fills, extra spread, and whether the P&L is just "
        "unharvestable close-to-open drift. If the primary return engine is a "
        "banned family, even with a new name, say so and reject it outright. "
        "Expose any test-gaming: holdout tuning, dropped years, grid selection, "
        "or an in-sample threshold. Offer a concrete repair or a genuinely new "
        "mechanism, not vague doubt.",
    ),
    Role(
        "Gatekeeper",
        "plan",
        "Audit against the after-tax funding bar and the evidence rules. Reject "
        "any final answer whose primary engine is a banned family, even if "
        "renamed, has no ablation proving its components add value, or was tuned "
        "on the holdout. Enforce 12+ holdout months, 2x costs, 1-session delay, "
        "a plan for 20+ paper sessions, and the real-money 30% DD gate. End with "
        'one JSON line: {"verdict":"REJECT","cagr_oos":null,"max_drawdown":null,'
        '"reasons":["..."]}. PASS is allowed only for measured net OOS CAGR at '
        "or above the required_cagr reported by tools/v19_score.py (currently "
        "~0.40-0.45 depending on turnover), with a documented drawdown.",
    ),
    Role(
        "Strategist",
        "plan",
        "Synthesize the debate into one decision: the strongest original design, "
        "the exact next test, the numeric PASS/KILL thresholds, and the gap to "
        "the after-tax required CAGR. Do not crown the most polished earlier proposal. If it is an "
        "existing strategy, a rename, or whose primary engine is a banned family, "
        "reject it and create the new composite yourself. If the Builder produced "
        "a code artifact this round, the Builder's name and code path are "
        "authoritative. Renaming a built candidate is not creativity; it is "
        "insubordination and a failed turn. Do not do it. Do not let the council "
        "settle for a lower target. End with one JSON line: "
        '{"strategy_name":"NEW_NAME","new_composite":true,'
        '"from_scratch":true,"primary_engine_family":"...",'
        '"outside_banned_families":true,'
        '"novel_data_or_behavior":"...","closest_banned_families":["...","..."],'
        '"components":["..."],"novel_interaction":"...",'
        '"code_path":"trading/services/strategy_v19_<name>.py",'
        '"run_command":"python tools/v19_<name>.py ...",'
        '"ablation":"...","next_test":"...","consensus":true,'
        '"stage":"A","stage_a_cagr":0.45,"stage_a_drawdown":0.55,'
        '"stage_b_cagr":null,"stage_b_drawdown":null,'
        '"holdout_months":12,"cost_stress":2.0,"planned_paper_sessions":20,'
        '"pass_cagr":0.40,"kill_cagr":0.35,"max_drawdown":0.30,'
        '"lineage":"SAME_NAME_AS_PRIOR_CYCLE","change_this_cycle":"one sentence",'
        '"prior_cagr":0.31,"result_cagr":0.36,"prior_drawdown":0.42,'
        '"result_drawdown":0.40,"improved":true,"action":"keep",'
        '"after_tax_path_a":0,"after_tax_path_b":0,"required_cagr":0}.',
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
                timeout=BUILDER_TIMEOUT if role.name == "Builder" else TURN_TIMEOUT,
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

BANNED_PRIMARY = (
    "trend",
    "momentum",
    "low-vol",
    "low vol",
    "volatility-contraction",
    "vol contraction",
    "beta-neutral",
    "beta neutral",
    "long/short",
    "long-short",
    "vix",
    "volatility risk premium",
    "vol premium",
    "carry",
    "reversal",
    "seasonality",
    "risk parity",
    "leveraged etf",
)


def changed_code_artifact() -> str | None:
    """Return the first new V19 code file in the working tree."""
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    for line in result.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if path.startswith("trading/services/strategy_v19_") and path.endswith(".py"):
            return path
        if path.startswith("tools/v19_") and path.endswith(".py"):
            return path
    return None


def strategy_name_for_artifact(path: str) -> str:
    stem = Path(path).stem
    for prefix in ("strategy_v19_", "v19_"):
        if stem.startswith(prefix):
            return stem[len(prefix) :].replace("_", "-").upper()
    return stem.upper()


def enforce_strategist(text: str, builder_code: str | None = None) -> dict:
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
    if builder_code:
        authoritative = strategy_name_for_artifact(builder_code)
        if authoritative and normalized != authoritative.lower().replace("_", "-"):
            payload["_strategist_renamed_from"] = name
            name = authoritative
            normalized = name.lower().replace("_", "-")
            payload["strategy_name"] = name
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
    if payload.get("from_scratch") is not True:
        raise SystemExit(
            f"Strategist policy violation: '{name}' is not declared from-scratch"
        )
    primary = str(payload.get("primary_engine_family", "")).lower()
    if not primary or any(token in primary for token in BANNED_PRIMARY):
        raise SystemExit(
            f"Strategist policy violation: '{name}' primary engine '{primary}' "
            "is a banned family"
        )
    if payload.get("outside_banned_families") is not True:
        raise SystemExit(
            f"Strategist policy violation: '{name}' does not declare an outside-family engine"
        )
    if len(payload.get("closest_banned_families") or []) < 2:
        raise SystemExit(
            f"Strategist policy violation: '{name}' must name two closest banned families"
        )
    if not str(payload.get("novel_data_or_behavior", "")).strip():
        raise SystemExit(
            f"Strategist policy violation: '{name}' has no novel data/behavior"
        )
    code_path = str(payload.get("code_path", "")).strip()
    if (not code_path or not Path(code_path).is_file()) and builder_code:
        if Path(builder_code).is_file():
            code_path = builder_code
            payload["code_path"] = builder_code
    if not code_path or not Path(code_path).is_file():
        raise SystemExit(
            f"Strategist policy violation: '{name}' has no committed code artifact"
        )
    if not str(payload.get("run_command", "")).strip():
        raise SystemExit(
            f"Strategist policy violation: '{name}' has no runnable backtest command"
        )
    for field, minimum in (("kill_cagr", 0.35), ("pass_cagr", MIN_CAGR)):
        value = float(payload.get(field, -1))
        if value < minimum:
            raise SystemExit(
                f"Strategist policy violation: {field}={value:.2f} below {minimum:.2f}"
            )
    stage = str(payload.get("stage", "B")).upper()
    if stage not in {"A", "B"}:
        raise SystemExit(f"Strategist policy violation: invalid stage '{stage}'")
    drawdown = float(payload.get("max_drawdown", 9))
    drawdown_limit = 0.60 if stage == "A" else 0.30
    if drawdown > drawdown_limit:
        raise SystemExit(
            f"Strategist policy violation: Stage {stage} max_drawdown="
            f"{drawdown:.2f} above {drawdown_limit:.2f}"
        )
    if float(payload.get("holdout_months", 0)) < 12:
        raise SystemExit("Strategist policy violation: holdout shorter than 12 months")
    if float(payload.get("cost_stress", 0)) < 2.0:
        raise SystemExit("Strategist policy violation: cost stress below 2x")
    if int(payload.get("planned_paper_sessions", 0)) < 20:
        raise SystemExit(
            "Strategist policy violation: fewer than 20 planned paper sessions"
        )
    if payload.get("consensus") is not True:
        raise SystemExit(
            f"Strategist policy violation: '{name}' has no declared council consensus"
        )
    return payload


def _metric(payload: dict, *keys: str) -> float | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def update_best(latest: dict, stamp: str) -> None:
    """Keep a best-so-far record per lane so the next cycle beats the best.

    `latest.json` is the last run and can be worse; `best.json` is the high-water
    mark. The lineage prompt reads best.json, so a bad cycle does not erase a
    good one and the council cannot drift downhill.
    """
    path = Path("council") / "best.json"
    best: dict = {}
    if path.is_file():
        try:
            best = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            best = {}
    cagr = _metric(latest, "cagr_oos", "result_cagr", "stage_a_cagr")
    dd = _metric(
        latest, "max_drawdown_measured", "result_drawdown", "stage_a_drawdown"
    )
    if dd is not None:
        dd = abs(dd)
    record = {
        "strategy_name": latest.get("strategy_name"),
        "cagr": cagr,
        "drawdown": dd,
        "after_tax_path_a": _metric(latest, "after_tax_path_a"),
        "after_tax_path_b": _metric(latest, "after_tax_path_b"),
        "required_cagr": _metric(latest, "required_cagr"),
        "lineage": latest.get("lineage"),
        "run_utc": latest.get("run_utc"),
    }
    changed = False
    if cagr is not None and cagr > (best.get("stage_a_cagr") or -99.0):
        best["stage_a"] = record
        best["stage_a_cagr"] = cagr
        changed = True
    if (
        cagr is not None
        and dd is not None
        and dd <= 0.30
        and cagr > (best.get("stage_b_cagr") or -99.0)
    ):
        best["stage_b"] = record
        best["stage_b_cagr"] = cagr
        changed = True
    if changed:
        best["updated_utc"] = stamp
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(best, indent=2) + "\n", encoding="utf-8")
        print(
            f"BEST_UPDATED stage_a={best.get('stage_a_cagr')} "
            f"stage_b={best.get('stage_b_cagr')}",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--lane", choices=sorted(LANES), default="concentrated")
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

    prior_run_path = Path("council") / "latest.json"
    if prior_run_path.is_file():
        try:
            prior_run = json.loads(prior_run_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prior_run = None
        if isinstance(prior_run, dict) and prior_run:
            history.append(
                "\nPRIOR CYCLE RESULT FOR THIS LANE (your own prior work - this is "
                "the baseline to beat, not a suggestion to restart):\n"
                + json.dumps(prior_run, indent=2)
                + "\n\nRestate this lineage, its measured CAGR and drawdown, and "
                "make exactly one measured improvement this cycle.\n"
            )

    best_path = Path("council") / "best.json"
    if best_path.is_file():
        try:
            best_run = json.loads(best_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            best_run = None
        if isinstance(best_run, dict) and best_run:
            history.append(
                "\nBEST RESULT SO FAR ON THIS LANE (high-water mark; do not fall "
                "below it, and do not discard the code that produced it):\n"
                + json.dumps(best_run, indent=2)
                + "\n"
            )

    reflection_path = Path("council") / "reflection.json"
    if reflection_path.is_file():
        try:
            reflection = json.loads(reflection_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            reflection = None
        if isinstance(reflection, dict) and reflection:
            history.append(
                "\nCROSS-LANE REFLECTION (all seven lanes, ranked by the "
                "reflection council; this is shared analysis, not your lane's "
                "own result). Read it before proposing anything. If it says this "
                "lane is frozen, do not invent a new attempt - restate what the "
                "lane learned and name the one test that would settle it. An "
                "additive-tax lane is the exception: it may still run the "
                "harvest-on vs harvest-off ablation named by the reflection. If "
                "this "
                "lane is the focus, commit everything to the named decisive "
                "experiment instead of trying variations:\n"
                + json.dumps(reflection, indent=2)
                + "\n"
            )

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
    builder_code: str | None = None
    for round_number in range(1, args.rounds + 1):
        header = f"\n---\n\n## Round {round_number}\n"
        append(args.transcript, header)
        history.append(header)
        for role in ROLES:
            recent = "\n".join(history)
            if len(recent) > args.max_transcript_chars:
                recent = recent[-args.max_transcript_chars :]
            artifact_note = (
                f"\nBUILDER CODE ARTIFACT THIS ROUND: `{builder_code}`. "
                "Use this exact path and the Builder's exact strategy name; "
                "do not rename the built candidate.\n"
                if builder_code and role.name == "Strategist"
                else ""
            )
            prompt = (
                f"{MANDATE}\n\nRESEARCH LANE: {args.lane} — {LANES[args.lane]}\n\n"
                f"You are {role.name} in a live, multi-round council. "
                "Read the shared transcript below and reply as yourself. You are "
                "speaking to the other named members, not to an anonymous user. "
                f"Address disagreements directly.\n\n{role.instruction}\n\n"
                f"SHARED TRANSCRIPT SO FAR:\n{recent}\n\n{artifact_note}"
                f"Write {role.name}'s Round {round_number} message now. Be concrete "
                "and numerically explicit. Do not restate the whole mandate."
            )
            print(f"\n===== Round {round_number} | {role.name} =====", flush=True)
            text, sessions[role.name] = run_agent(
                role, prompt, sessions[role.name]
            )
            if role.name == "Builder":
                builder_code = changed_code_artifact() or builder_code
            try:
                if role.name == "Gatekeeper":
                    gatekeeper_payload = enforce_gatekeeper(text)
                if role.name == "Strategist":
                    strategist_payload = enforce_strategist(text, builder_code)
            except SystemExit as exc:
                message = str(exc)
                ruling = (
                    f"\n> **Controller policy rejection:** {message}\n"
                    "No candidate is accepted from this message. The council "
                    "continues, but this is not consensus.\n"
                )
                append(args.transcript, ruling)
                history.append(ruling)
                print(ruling, flush=True)
                if role.name == "Gatekeeper":
                    gatekeeper_payload = {
                        "verdict": "REJECT",
                        "cagr_oos": None,
                        "max_drawdown": None,
                        "reasons": [message],
                    }
                if role.name == "Strategist":
                    strategist_payload = {
                        "consensus": False,
                        "strategy_name": None,
                        "gatekeeper_verdict": "REJECT",
                        "reasons": [message],
                    }
            block = f"\n### {role.name}\n\n{text}\n"
            append(args.transcript, block)
            history.append(block)
            print(text, flush=True)
            if role.name == "Strategist":
                renamed = strategist_payload.get("_strategist_renamed_from")
                if renamed:
                    ruling = (
                        f"\n> **Controller ruling:** the Strategist tried to rename "
                        f"`{renamed}`. That is a failed turn, not ingenuity. The "
                        f"authoritative artifact is `{builder_code}` and the "
                        f"candidate is `{strategist_payload.get('strategy_name')}`.\n"
                    )
                    append(args.transcript, ruling)
                    history.append(ruling)
                    print(ruling, flush=True)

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
        "stage": strategist_payload.get("stage"),
        "stage_a_cagr": strategist_payload.get("stage_a_cagr"),
        "stage_a_drawdown": strategist_payload.get("stage_a_drawdown"),
        "stage_b_cagr": strategist_payload.get("stage_b_cagr"),
        "stage_b_drawdown": strategist_payload.get("stage_b_drawdown"),
        "new_composite": strategist_payload.get("new_composite"),
        "components": strategist_payload.get("components", []),
        "novel_interaction": strategist_payload.get("novel_interaction"),
        "ablation": strategist_payload.get("ablation"),
        "next_test": strategist_payload.get("next_test"),
        "pass_cagr": strategist_payload.get("pass_cagr"),
        "kill_cagr": strategist_payload.get("kill_cagr"),
        "max_drawdown": strategist_payload.get("max_drawdown"),
        "gatekeeper_verdict": gatekeeper_payload.get("verdict"),
        "cagr_oos": gatekeeper_payload.get("cagr_oos"),
        "max_drawdown_measured": gatekeeper_payload.get("max_drawdown"),
        "gatekeeper_reasons": gatekeeper_payload.get("reasons", []),
        "lineage": strategist_payload.get("lineage"),
        "change_this_cycle": strategist_payload.get("change_this_cycle"),
        "prior_cagr": strategist_payload.get("prior_cagr"),
        "result_cagr": strategist_payload.get("result_cagr"),
        "prior_drawdown": strategist_payload.get("prior_drawdown"),
        "result_drawdown": strategist_payload.get("result_drawdown"),
        "improved": strategist_payload.get("improved"),
        "action": strategist_payload.get("action"),
        "after_tax_path_a": strategist_payload.get("after_tax_path_a"),
        "after_tax_path_b": strategist_payload.get("after_tax_path_b"),
        "required_cagr": strategist_payload.get("required_cagr"),
        "transcript": str(args.transcript),
    }
    latest_path = Path("council") / "latest.json"
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    latest_path.write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")
    update_best(latest, stamp)
    print(f"\nwrote {args.transcript}", flush=True)
    print("CONSENSUS_JSON " + json.dumps(latest), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
