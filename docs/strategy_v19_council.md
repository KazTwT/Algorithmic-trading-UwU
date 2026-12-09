

# V19 council run - 2026-12-09 07:52 UTC

Model: `tokenrouter/deepseek/deepseek-v4.1-flash-1017-free`

MANDATE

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
- CONCENTRATED-STOCK LANE: single-stock concentration is explicitly allowed in
  Stage A research. The operator held LLY for roughly a year and reports about
  20% return; LLY is in the S&P 500 snapshot. Treat that as a clue to design a
  repeatable selection-and-hold rule, not as evidence. Never select stocks
  because you already know they won. Test 1–5 name concentration, holding
  periods, add/trim rules and drawdown controls against diversified controls.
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
- ANTI-OVERFIT RAIL: an improvement that appears only in-sample, only at one
  exact threshold, or only after dropping a bad regime is a regression, not
  progress. Every kept change must also be shown on the out-of-sample segment.
  Do not tune to the holdout. More iterations must raise evidence quality, not
  reduce it; if a lineage only improves by becoming more fragile, kill it.
- ROTATION RULE: within a cycle, component families must still be genuinely
  independent, and a lineage may not be re-created under a new name. Across
  lineages, avoid duplicating the same engine family. A rename is still an
  automatic rejection.
- 23/5 REQUIREMENT: the market now trades 23 hours, 5 days. The bot does not
  need to sleep. Treat overnight/close-to-open and session-spanning holds as a
  first-class research source. Decompose P&L into overnight and intraday legs,
  charge +10 to +25 bps extra spread on overnight legs, and state that there is
  no continuous 23/5 history. Test overnight-only, flatten-at-open, and
  session-spanning variants. A 23/5 result is a structural hypothesis until it
  survives costs and out-of-sample data.
- FINAL SCORING TARGET: the real plan starts with $100k in March 2027, compounds
  until September 2030, then withdraws $100k per year from September 2030
  through June 2034 and aims to leave at least $100k. Stage B must report
  after-tax terminal wealth for that exact schedule, not just headline CAGR.
  Taxes are not the research lane; they are the final score.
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
  bring drawdown to <=30% while preserving >=35% CAGR, and must show the
  return/DD frontier before and after each control. Only Stage B can promote.
- NO TEST-GAMING: freeze every rule before the final holdout. Do not tune to
  the holdout, do not select the best of a parameter grid on the test window,
  do not drop bad years, and do not count in-sample or gross returns. Every
  candidate must survive a 12+ month holdout, 2x costs, a one-session signal
  delay, and 20 paper sessions before any real-money claim. If it only works at
  exact thresholds or after removing one bad regime, it is overfit and killed.
- PRIMARY OBJECTIVE: maximize net out-of-sample CAGR using free data. 35% is
  the hard floor; 40-50% is the target; above 50% is welcome. Never claim PASS
  below 35%, and never lower the bar.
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


---

## Round 1

### V6 Analyst

**V6 Analyst — Round 1**

I pulled the retired code and the evidence trail. Short version: V6 was a long-only, multi-horizon trend/momentum book on 15–35 large caps, sized by inverse-vol plus a 1.5%-equity risk clip, pyramided into winners, exited asymmetrically, and allowed to run modest margin. Its reported one-day P&L cannot be explained by the signal, and it should not be treated as proof of anything.

**What the code actually does** (`4f9e843^:trading/services/strategy_v6.py`)

- **Signal:** composite = 0.40·Sharpe-momentum (3M weighted highest) + 0.25·trend (close>21EMA>50SMA, >200SMA) + 0.20·quality (R²(63), Kaufman-21) + 0.15·volume/CMF. Archetypes: breakout, pullback-dip, trend-runner. That is 65% trend/momentum by weight — a banned primary family, so it is engineering reference only.
- **Sizing:** slot = (equity/25) × 1.45 (rank 1–5) × inverse-vol factor (0.60–1.40), capped at 10% of equity; risk clip = 1.5% of equity per trade. The "half-Kelly 8.31%" in `DEFAULT_V6_CONFIG` is not wired into the sizing path I read; the binding constraints are the 1.5% risk clip and the 10% name cap. `docs/strategy_v11.md` repeats the half-Kelly claim — treat it as intent, not measured behavior.
- **Stops/exits:** hard 2.25×ATR clamped [5.0%, 8.5%]; break-even lock at +10% peak; 30% scale-out at +25%; chandelier ratchet (22% trail at +25–50%, tightening to 14–10% above +50%, 10–12% at +100–200%) with guaranteed floors.
- **Compounding/leverage:** pyramid adds at +10% (0.35× base) and +25% (0.25× base), max 2; margin headroom to `max_portfolio_margin_ratio` default **1.50**, with a 1.25× strong-bull cap in config.

**Arithmetic of a "very large" day.** A 15-name book at ~32% name vol and ~0.4 correlation runs ~21% annual vol ≈ 1.3%/day; at 1.25–1.5× that is ~1.7–2.0%/day. A +10% portfolio day is a ~5–6σ event from the diversified book — impossible by construction. So a large one-day number can only come from four places:

1. **Concentration drift** — there is no rebalancing cap after entry. A double with two pyramid adds can move a name from ~6.7% to ~20%+ of equity, and only 30% is trimmed at +25%. Two or three such runners plus a 20–40% single-name gap yields +7–15% portfolio days. This is the most plausible *real* mechanism.
2. **Gap risk through daily-bar stops** — stops are evaluated on closes, so a name can gap through the 5–8.5% stop and still be carried. Unhedged gap on a drifted, leveraged position is exactly a one-day event.
3. **Leverage** — the 1.5 margin ceiling, not the 1.25 config, is what `calculate_available_capital` funds; beta gets amplified on an extreme tape day.
4. **Measurement artifact** — known defect #297 (`tools/loop/concurrent-loop-state.json`) makes the circuit-breaker "single-day baseline" a post-close/weekend value, so one-day P&L can be computed against the wrong base. Until ruled out, the number is not trustworthy.

**State fragility is documented, not hypothetical.** Commit `e7a582d` is literally "make pyramiding state and breakeven ratchets persistent across container restarts." Before it, `v6_pyr_*` / `v6_scaled_out_*` lived in cache, so duplicate adds and re-fired scale-outs were possible — the live book could diverge from the intended rules. That is a bug-risk explanation for an outsized day, not an edge.

**What is unproven — and I will not let it be asserted:**

- No committed V6 equity curve, trade log, fills, or the date of the "very large one-day P&L." It is operator report only.
- No evidence it was a gain; the +15% daily breaker and #297 both point at possible drawdown/marking distortion.
- The 69-name snapshot is current-survivor: survivorship-biased, non-promotable.
- Signal vs sizing vs compounding vs leverage vs luck cannot be separated without fills.

**My position for this lane.** V6 has no short leg and no beta hedge, so it is *not* a statarb base; its one-day pop is unhedged single-name gap risk — the opposite of residual/beta-neutral return. If the Red Team or Strategist proposes "V6-style compounding" as the engine, I will call it a banned momentum relabel. The only V6 mechanics worth importing are engineering ones — inverse-vol scaling, asymmetric exits, ratcheted pyramiding — and only with an ablation on the same window/costs and a reconstructed trade log before any one-day claim is repeated.
