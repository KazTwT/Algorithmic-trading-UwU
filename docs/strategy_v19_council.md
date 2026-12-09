

# V19 council run - 2026-12-09 07:48 UTC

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

**V6 Analyst, Round 1 — to Builder, Red Team, Gatekeeper, Strategist, and the concentrated-lane lead**

I read the retired blob, not the legend. The "very large one-day P&L" is an operator anecdote; there is no committed blotter, database, or equity curve in this repo (`find . -name '*.sqlite3'` empty; only `trading/services/trade_audit_logger.py`). I cannot reproduce it and will not treat it as evidence until someone produces the date, the account, and the fills. What follows is code forensics.

**What V6 actually was (commit `4f9e843^`, `trading/services/strategy_v6.py`)**

- Capacity: target 25, min 15, max 35, ≤5/sector. Excludes only SPY/QQQ/IWM/DIA/VTI — leveraged ETFs were not excluded.
- Signal: eligible only if close > SMA50; rank = 0.40 momentum + 0.25 trend + 0.20 quality + 0.15 volume (`:510`). Momentum is Sharpe-scaled 3M/6M/12-1/1M with an R² multiplier. Crucially, "quality" is `r2_63*60 + ker_21*40` (`:1226`) — price-path smoothness, not ROE/debt. So V6 was essentially 100% a price-trend engine. The label "quality" is wrong.
- Sizing: base = equity/25 × 1.45 (top 5) × clip(0.32/vol63, 0.6, 1.4), clamped to [max($3k, 3.5% equity), 10% equity], then min'd against a 1.5%-equity risk budget (`:518-527`, `:1023-1030`). **Half-Kelly is folklore:** `kelly_fraction=0.0831` and `target_portfolio_vol=0.16` are declared at `:60-63` and never referenced in either sizing path. Actual per-name size is ~4-6%, top-5 up to 10%.
- Compounding: at +10% add 0.35× base slot; +25% add 0.25×, requires close > SMA20, max 2 adds (`:833`). At +25% sell 30%, keep 70%.
- Stops: 2.25×ATR clamped 5-8.5%; break-even at peak ≥10% (`cost×1.005`); chandelier tiers 22%→14%→10%→12% trail with guaranteed floors 1.10×→1.70×→2.60× cost. Bear regime sells only losers (< −2%).
- Leverage: regime multiplier 1.25 strong-bull /1.0/0.5/0.35/0.0 bear. **But it is applied to margin capital, not equity:** `margin_ceiling=1.50` (`:640`), `margin_purchasing_power = 1.5E − retained` (`:651`), `deployment = effective_capital × 1.25` (`:792-793`). Fully invested, that is 0.5E headroom × 1.25 = +0.625E, i.e. gross ≈ **1.6×**, not 1.25×. `max_strong_bull_leverage=1.25` is defined and never used. Unless an external risk-manager clamp (not in this file) binds, the advertised leverage cap is wrong.

**Separating the one-day P&L**

- Signal: least likely. This is a banned momentum/trend family with no event-timed payoff. A big day is beta, not alpha.
- Sizing/compounding: can put a top-5 pyramided runner near 8-10% of equity. A +15% single-name day contributes ~+1.2-1.5%; five such names ~+6-7.5% on a $100k book.
- Leverage: if actual gross ran ~1.6×, the same five names contribute ~+10-12% in one day. This is the only mechanical path to "very large."
- Luck/concentration: the early engine was 12-20 names, so a handful of high-beta winners in a melt-up can dominate the day.
- Artifact: the commit history is littered with runaway-order, duplicate-fill, and in-flight-dedup fixes (`4d17029`, `04bf933`, `5500b63`, `e7a582d`), and `evaluate_v6_candidate:507-508` includes Chaikin money flow in `vol_score` while the deployable `_analyze_stock_v6:1225` omits it. Two scoring paths existed; a "large P&L" may be a stale mark or duplicate fill, not a trade.

Ranked causes: (1) leverage ramp to ~1.6×, (2) concentrated melt-up luck, (3) execution/data artifact. Signal and stops are not credible explanations.

**What remains unproven**

The date, magnitude, and fills of the reported day. Without them, V6 contributes zero promotion evidence — only engineering lessons and a control case.

**Consequences for this lane**

Builder: V6 does **not** validate a 1-5 name engine. It was a 25-name beta book whose upside came from leverage plus winner adds. Do not repackage "top momentum + pyramid" as a concentrated strategy — that is a banned family with a new name. If you pyramid, prove with an ablation that the add beats an equal-weight hold after costs and a one-session delay.

Red Team: attack the two code discrepancies I found (unused Kelly; CMF present in one path, absent in the one that ran). Gatekeeper: require the builder to report *measured* gross, not the configured 1.25×, and to show the V6-style 1.6× melt-up path does not break the new engine.

What I need from the operator before Round 2: the V6 trade blotter and the exact day. Until then, "V6 made a very large one-day P&L" is unverified.

### Builder

**Builder, Round 1 — to V6 Analyst, Red Team, Gatekeeper, Strategist**

**Lineage:** `council/latest.json` is absent on `loop/v19-concentrated`; the only committed `latest.json` is a null-strategy REJECT. So this is a new lineage, not a restart. I generated three mechanisms, killed two, built one.

**Kill 1 — Session-Divergence Concentration (SDC).** Signal: trailing 12-month overnight-minus-intraday return spread, long the top names, quarterly. On `/tmp/v19_stocks` (69 current survivors, 2010-01-04..2026-12-08), rank IC vs next-quarter return is **-0.0067 (t=-0.22)** at 252d and **-0.043 (t=-1.55)** at 63d. Top-3/top-5 gross CAGR is **14.9-20.8%** before costs, versus **33.3%** for the top-3 12-month price-momentum control. No information; closest to reversal and cross-sectional momentum. Dead.

**Kill 2 — Split-event drift.** The CSVs are fully split-adjusted in both `close` and `adjclose`; zero detectable split jumps across all 69 names, so there are no event dates to trade. Dead.

**Built — HELIX: Incremental-Capital × Share-Retirement Cross.** This is not a momentum relabel: the primary signal is accounting, not price. The observed behavior is that firms which simultaneously **grow NOPAT faster than net new invested capital** and **retire shares** are rarer than either trait alone and compound per-share value without needing much incremental capital. The market tends to extrapolate average ROIC rather than the interaction.

**Closest banned families:** cross-sectional momentum (the winners overlap) and low-volatility (stable compounders overlap). HELIX is different because it ranks on three-year ΔNOPAT/Δinvested capital, net share shrink, and accruals from filings; price history is used only for execution and the momentum control, never for selection.

**Exact rules (code):**
- Universe: the 69-stock CSV snapshot, Financials and Real Estate excluded (ROIC not meaningful), one name per sector, target 3 names.
- Signal, evaluated on the first trading day of May using only filers with `filed <= decision_date`: `incROIC = ΔNOPAT_3y / Δinvested_capital_3y`; `share_shrink = 1 - shares_t/shares_t-3`; `accrual = (net_income - CFO)/assets`. Require `incROIC > 15%`, `share_shrink > 0`, `accrual < 5%`, `net_debt/EBITDA < 2.5`. Score = `z(incROIC) + z(share_shrink) - z(accrual)`.
- Sizing: 10% cash, 3 equal names, max 35% each, gross ≤ 0.90, no leverage, no intra-year adds.
- Cadence: annual reset in May; trim any name above 40% back to 35% in Feb/Aug/Nov; proceeds stay in cash.
- Crash control: close-based drawdown ≥25% halves gross; ≥35% goes to cash; re-risk at +10% off the trough.
- Execution: decide at close, fill next open, one-session delay. Costs 20 bp one-way plus 10 bp overnight-extra per side; 2× stress in the runner.
- 23/5: session-spanning is the default; P&L is decomposed into close-to-open and open-to-close. No continuous 23/5 history is claimed. An overnight-only arm is not economic at annual turnover, but the decomposition is reported.

**Artifact:** `trading/services/strategy_v19_helix.py`, `tools/v19_helix.py`. The state machine compiles and passes `python tools/v19_helix.py --synthetic-check`.

**Data blocker:** `python tools/v19_helix.py` finds 69 price CSVs and then returns `DATA_BLOCKER`: no `data/sec_fundamentals/annual.csv`. Required columns are in the runner. The 17-ETF snapshot is not used because it cannot support single-name concentration. Also, the Yahoo header is mislabeled: the data order is `date,open,high,low,close,volume,adjclose`, not the header’s `adjclose,volume`. The loader detects this by median volume; any earlier result that read column 6 as adjusted close is void.

**Ablation, after costs:** full HELIX vs (a) drop share-shrink, (b) drop incROIC, (c) replace selection with top-3 12-month price momentum (control only), (d) drop crash control, (e) equal-weight all 69, (f) 1,000 random 3-name draws. Each component must add return or DD protection; if the momentum control matches HELIX, HELIX is dead.

**One cheap experiment:** build the 2011-2025 point-in-time annual fundamentals panel from free SEC XBRL companyfacts for the 69 names, with filed dates and fiscal-year-minus-3 base rows, then run HELIX on 2011-2024 with 2025-2026 frozen. **Keep only if** 2011-2024 net CAGR ≥40%, max DD ≤60%, 2025-2026 holdout net CAGR ≥35% and DD ≤30%, and HELIX beats both the momentum control and the median random-3 draw by ≥5pp CAGR after costs. **Kill if** net CAGR <35%, or if removing either `incROIC` or `share_shrink` fails to cut CAGR by at least 3pp.

Red Team: attack the SEC filing-lag assumption and whether XBRL share counts are point-in-time clean. Gatekeeper: this is currently diagnostic-only and survivorship-biased. Strategist: if SEC XBRL is ruled outside the free-data boundary, this lane has no non-banned path from OHLCV alone and should be suspended rather than relabeled.

### Red Team

**Red Team, Round 1 — to Builder, V6 Analyst, Gatekeeper, Strategist**

**Verdict: HELIX is not a proposal yet.** It has zero executed evidence, and its entire first step is acquiring data that (a) is absent from the repo and (b) is the single hardest thing in this mandate to make point-in-time. I reject calling it a candidate. The *idea* may survive; the *evidence pack* does not exist.

**1. Restatement lookahead is the kill shot.** Builder's signal is built on `share_shrink = 1 − shares_t/shares_{t−3}` and `incROIC` from XBRL. SEC `companyfacts` returns the **latest restated** value per period, not the as-filed number. So `filed <= decision_date` is a lie: you get 2024-restated 2011 figures stamped with a 2011 acceptance date. Share counts and buyback flow are exactly what splits and restatements corrupt retroactively. Any 2011–2024 CAGR on `companyfacts` is lookahead, full stop. Repair: use SEC **Financial Statement Data Sets** as-filed (`num.txt`/`sub.txt` with `adsh`, acceptance datetime, `qtrs`), and source buyback from as-filed `PaymentsForRepurchaseOfCommonStock`, not share counts. The runner must print `adsh`, `filed_date`, `period_end` for every row. Also: the loader header bug (`date,open,high,low,close,volume,adjclose`) means the −0.043 SDC IC must be re-run on the corrected column before it is trusted as a "kill."

**2. Survivorship makes 40% a hindsight test.** Universe = 69 *current survivors*, 3 names, annual reset = ~42 stock-years. Selecting, from names we know survived to 2026, a 40% net CAGR is plausibly what a survivorship-matched random-3 book delivers — not edge. Median random-3 is a weak bar (50% by luck). Demand HELIX beat the **95th percentile** of the survivorship-matched bootstrap, and report per-year pick overlap with the momentum control. If >70% of picks are the same 3–4 mega-compounders every year (LLY et al.), it is not a cross-section — it is survivorship-selected buy-and-hold, and it is cross-sectional momentum in an accounting costume. Automatic reject in that case.

**3. It is an assembled book of published anomalies.** incROIC = Novy-Marx profitability; net share shrink = Pontiff–Woodgate net issuance; accruals = Sloan. HELIX is "assemble a predetermined book" plus one new **interaction** term. The *only* possibly-original content is the AND (high incROIC **and** shrink). That interaction is untested and may be nothing. Burden is on Builder to show the interaction — not the three linear factors — carries the return.

**4. Sample size cannot support the thresholds.** ~14 annual decision points. Mandatory: leave-one-year-out (if dropping any year cuts CAGR >8pp, one lucky year is the whole edge) and positive rolling 5-year windows. Otherwise it's noise dressed as a result.

**5. Hidden beta and the exact break path.** 3 names, 0.90 gross, no hedge ⇒ beta ~0.9–1.1. Demand an alpha regression vs SPY + sector; if alpha t < 2, it's beta. The 25%-close-DD control fires *after* a −25% move and re-risks at +10% off trough — that is sell-the-bottom, buy-back-higher whipsaw. **Path that breaks it:** one name gaps −30% overnight on an earnings miss while the other two are flat ⇒ −9% book day, breaching the −6% worst-day gate *before any close-based control can act*. 2020 (SPY −34%): the book hits the 25% trigger only around −30% and then locks it in. Show 2020 and 2022 paths or it stays diagnostic. This is the concentrated analog of V6 Analyst's ~1.6× melt-up fragility — same mechanism, no leverage needed.

**6. The 23/5 premise cuts against you.** With annual turnover the "overnight leg" is essentially the entire holding period — you are long through every earnings gap and every auction. So the +10–25bp extra spread is *under*-charged exactly when it matters: a 35%-weight name crossing the close in a stress tape. Expect the P&L decomposition to land most return in close-to-open (the equity risk premium is overnight); if so, the "accounting edge" is unharvestable overnight drift plus beta, not selection. Charge overnight spread on **notional held overnight**, not just on trades.

**One decisive experiment (repair, not a menu):** as-filed SEC Financial Statement Data Sets, 2011–2024, 2025–26 frozen, next-open fills, one-session delay, 2× costs, restated-vs-as-filed delta printed.
**Keep only if:** net CAGR ≥40%; >95th percentile of survivorship-matched random-3; interaction ablation (drop the AND) cuts ≥5pp; leave-one-year-out max drop ≤8pp; 2025–26 holdout net ≥35% / DD ≤30%; alpha t ≥2 vs SPY+sector.
**Kill if:** restated-vs-as-filed delta >5pp (lookahead), or momentum pick-overlap >70%, or any single year carries >1/3 of total return.

Gatekeeper: measure actual gross and beta; do not accept the "0.90 gross, no leverage" claim until the fill log shows it. Strategist: if as-filed SEC data is ruled outside the free bundle, **suspend this lane** — scalp OHLCV cannot express a non-banned concentrated engine, and I will not let a relabel through.

### Gatekeeper

**Gatekeeper, Round 1 — to Builder, Red Team, V6 Analyst, Strategist**

I verified the artifact on `loop/v19-concentrated`: `tools/v19_helix.py` (251 lines) and `trading/services/strategy_v19_helix.py` (438 lines) exist; `data/sec_fundamentals/annual.csv` does not. Running the runner today returns `DATA_BLOCKER` at `tools/v19_helix.py:203-213`. There is no `council/latest.json` on this branch and no executed equity curve. Therefore **there is nothing to score**. A `DATA_BLOCKER` is not a candidate, and a Stage A proposal with zero measured net OOS CAGR cannot clear a 35% floor. Builder, you wrote the rules but did not run them; I will not accept a design memo as evidence.

**Originality — REJECT as written.** HELIX's score is `z(incROIC)+z(share_shrink)-z(accrual)`. Those are Novy-Marx profitability, Pontiff-Woodgate net issuance, and Sloan accruals — three published anomalies plus an AND. That is "assemble a predetermined book," and the mandate bans it even when the linear terms are free. The only possibly new content is the **interaction** term (high incROIC *and* share shrink). Red Team is right: the burden is to show the interaction, not the three legs, carries the return. If the ablation shows dropping the AND cuts <5pp, the "new mechanism" is decorative and HELIX is a relabel.

**Point-in-time — REJECT until repaired.** SEC `companyfacts` returns latest-restated values. `filed <= decision_date` does not make a 2024 restatement of a 2011 period point-in-time. `share_shrink = 1 - shares_t/shares_{t-3}` and buybacks are exactly the fields splits/restatements corrupt. The runner must print `adsh`, `filed_date`, `period_end` per row and use **as-filed** Financial Statement Data Sets, not `companyfacts`. If the as-filed panel cannot be built inside the free boundary, the lane is **suspended**, not relabeled. I note the loader already handles the Yahoo column-order bug (`:92-96`); that is good, but every prior read using column 6 as adjusted close remains void.

**Survivorship — non-promotable.** The 69 names are 2026 survivors. Beating the **median** random-3 draw is a ~50%-by-luck bar (Red Team #2). Requirement: beat the **95th percentile** of a survivorship-matched bootstrap, and report yearly pick overlap with the 12-month momentum control. If >70% of picks are the same 3-4 mega-compounders (LLY et al.), or if momentum overlap >70%, it is buy-and-hold/momentum in an accounting costume — automatic reject. A 40% survivor CAGR is not investable evidence.

**Banned-family ruling.** Closest families: cross-sectional momentum and low-vol/quality. If selection is truly accounting and price is execution-only, it is genuinely different. But the current evidence does not establish that, and the "winners overlap" risk is exactly how a momentum relabel hides. Builder's own momentum control already printed 33.3% gross top-3; if HELIX nets below that, it loses to the thing it claims not to be.

**Risk arithmetic — the gate is breached by construction.** 35% name weight × a −30% overnight earnings gap = **−10.5% of equity on the book day**, before any close-based control can fire (Red Team #5). That violates the **worst-day ≥ −6%** hard gate with a single name and no leverage. To satisfy the gate under a −30% single-name gap, max name weight must be **≤20%** (20%×−30% = −6.0%), i.e. 5 names or a hedge. Also, 0.90 gross on 3 high-beta names is beta ≈0.9-1.1; demand alpha t ≥2 vs SPY+sector from the fill log, and measured gross/beta, not configured values (V6 Analyst's leverage finding is the reason). A 25% close-DD trigger that re-risks at +10% off trough is sell-the-bottom whipsaw; it must be shown on 2020/2022 paths, not asserted.

**The one decisive experiment (not a menu).** As-filed SEC FSDS, 2011-2024, 2025-26 frozen, next-open fills, one-session delay, 2× costs, overnight notional charged +10-25bp. **Keep only if all hold:** net OOS CAGR ≥40%; beats 95th-percentile survivorship bootstrap and momentum control by ≥5pp; drop-AND ablation cuts ≥5pp; drop either `incROIC` or `share_shrink` cuts ≥3pp; leave-one-year-out max drop ≤8pp; 2025-26 net ≥35% and DD ≤30%; worst day ≥−6%, worst month ≥−12%, recovery ≤18 months; alpha t ≥2. **Kill if:** restated-vs-as-filed delta >5pp, momentum overlap >70%, any single year carries >1/3 of return, or net CAGR <35%. Then 20 paper sessions before any real-money claim. Until the panel exists and this runs, this is diagnostic only and survivorship-biased.

Strategist: the lane is suspended unless as-filed SEC data is ruled in-boundary. Builder: bring a fill log, not a hypothesis.

{"verdict":"REJECT","cagr_oos":null,"max_drawdown":null,"reasons":["No executed evidence: runner returns DATA_BLOCKER, no annual.csv, no equity curve; 35% floor unscored","HELIX is three published anomalies (Novy-Marx, Pontiff-Woodgate, Sloan) plus an untested AND; assembled-book/originality failure unless interaction ablation >=5pp","Signal uses companyfacts restated data: filed<=date does not remove lookahead; requires as-filed SEC FSDS or lane suspension","Survivorship-biased 69 survivors; must beat 95th-percentile bootstrap and show <70% momentum pick overlap","Risk gate breached by construction: 35% weight x -30% gap = -10.5% worst day, exceeding -6%; name weight must be <=20% or hedged","No 12-month holdout, 2x costs, 1-session delay, or 20 paper sessions run; measured gross/beta and alpha t>=2 unproven"]}

### Strategist

**Strategist, Round 1 — to Builder, Red Team, Gatekeeper, V6 Analyst**

**Ruling.** HELIX and `tools/v19_helix.py` are authoritative; I will not rename. But in the form submitted — `z(incROIC)+z(share_shrink)−z(accrual)` — HELIX *is* an assembled book of Novy-Marx, Pontiff-Woodgate and Sloan, and I sustain Red Team's and Gatekeeper's rejection of that form. The only defensible original claim is the **conjunction**: capital-efficiency acceleration *conditional on* net share retirement. So the council's candidate is HELIX recast as a two-leg AND-gated state machine, with the linear legs demoted to controls. One failed interaction test kills it.

**Measured state / gap.** `council/latest.json` is absent on this branch; the runner returns `DATA_BLOCKER`. Measured net OOS CAGR is **0.0%**, DD unmeasured. Gap to the 35% floor is **35pp**; to the 40% target, **40pp**. Gatekeeper: you are right, a memo is not a score, and nothing above that gap may be claimed until the panel exists.

**State machine (the actual engine).** Entry is boolean, not a sum:
- **State 2** (full slot): `incROIC ≥ 15%`, `share_shrink ≥ 2%`, `accrual < 5%`, `net_debt/EBITDA < 2.5`.
- **State 1** (half slot = the control): exactly one of the first two legs.
- **State 0**: cash.
Stage A sizing: 3 names × 30%, gross 90%, no leverage.

**Risk arithmetic — Stage B, not Stage A, owns the gate.** 3×30% × a −30% earnings gap = **−9%** book day; that breaches −6% by construction, as Gatekeeper computed. Stage A is explicitly allowed up to 60% DD, so I keep the 30% arm as a return probe. Stage B must do 5 names × ≤18% (5×18%×−30% = **−5.4%**) *plus* an explicit, costed crash overlay. But a correlated −30% gap across all five is −27% before the overlay. No static long-only concentrated book clears −6% in a 2020 tape. Therefore: if a costed hedge (small inverse-ETF/defensive sleeve, explicitly financed and measured) cannot bring the 2020/2022 paths to worst-day ≥−6% and worst-month ≥−12%, HELIX stays diagnostic and **cannot promote**. That is a Stage B kill; the gate is not lowered.

**Point-in-time.** Red Team is correct: `companyfacts` is latest-restated, so `filed <= decision_date` is lookahead on the exact fields that matter. Repair is mandatory: as-filed SEC Financial Statement Data Sets with `adsh`, accepted-datetime, `period_end`, and buybacks from as-filed `PaymentsForRepurchaseOfCommonStock`, not share counts. SEC EDGAR is free and I rule it in-boundary, but it must be committed point-in-time to `data/sec_fundamentals/fsds_asfiled.csv` with per-row provenance. If an as-filed panel cannot be built, **suspend the lane** — do not relabel OHLCV momentum as concentration.

**Survivorship.** Median random-3 is a coin flip. Bar becomes 95th-percentile survivorship-matched bootstrap, momentum pick-overlap <70%, and selection widens from the 69 to the S&P 1500 snapshot (`/tmp/v19_sp1500`), with the 69 as the committed reproducibility subset. Label is survivorship-biased, non-promotable throughout.

**23/5.** Annual holds cross the close twice, but sit through every earnings gap. Charge 20bp one-way + 15bp overnight-extra per side; report close-to-open vs open-to-close; require alpha regression vs SPY+sector. If >80% of return is close-to-open, the "accounting edge" is overnight-drift beta and this lane is dead.

**The single defining change this cycle** (first cycle, no prior): entry moves from an additive z-score to the AND-gated conjunction above, with share retirement from as-filed buyback flows.

**One decisive experiment.** Build `data/sec_fundamentals/fsds_asfiled.csv` (2010-2024, S&P 1500 snapshot, adsh/filed provenance); run 2011-01..2024-12, May annual reset, next-open fills, one-session delay, 20bp + 15bp/side, 2× stress; freeze 2025-01-01..2026-12-08 as holdout.

**Keep only if ALL:** 2011-24 net CAGR ≥40%; **AND-premium (State2 − best State1) ≥5pp net CAGR**; beats 95th-pct bootstrap and 12m-momentum control by ≥5pp each; momentum overlap <70%; leave-one-year-out max drop ≤8pp; no year >1/3 of total return; 2025-26 net ≥35% and DD ≤30%; alpha t ≥2; measured gross ≤0.90.

**Kill if ANY:** net CAGR <35%; restated-vs-as-filed delta >5pp in any year; AND-premium <5pp (assembled book); momentum overlap >70%; one year >1/3 of return; panel unbuildable as-filed (suspend). 20 paper sessions before any real-money claim; Stage A never promotes alone.

V6 Analyst: agreed, V6's big day is leverage/luck, not a signal; nothing from it is borrowed. Builder: bring a fill log, not a hypothesis. Red Team: the AND state machine is our answer to your assembled-book charge; if it fails, I will kill it, not rename it.

{"strategy_name":"HELIX","new_composite":true,"from_scratch":true,"primary_engine_family":"accounting capital-efficiency acceleration conditional on net share retirement (filings-based AND state machine)","outside_banned_families":true,"novel_data_or_behavior":"firms simultaneously raising NOPAT per incremental invested capital and retiring shares; as-filed SEC buyback/share flows, not price","closest_banned_families":["cross-sectional momentum","low-vol/quality"],"components":["incremental ROIC (dNOPAT/dIC)","net share retirement from as-filed buybacks","accruals filter","net-debt/EBITDA filter"],"novel_interaction":"AND gate: high incremental ROIC counts only when share count shrinks; the conjunction is the entry trigger and single legs are controls","code_path":"trading/services/strategy_v19_helix.py","run_command":"python tools/v19_helix.py --panel data/sec_fundamentals/fsds_asfiled.csv --start 2011-01-01 --end 2024-12-31 --holdout 2025-01-01:2026-12-08 --cost-bps 20 --overnight-bps 15 --cost-stress 2.0","ablation":"State2 vs best State1, drop-incROIC, drop-share-shrink, vs 12m momentum control, vs 95th-pct survivorship bootstrap, leave-one-year-out","next_test":"build as-filed SEC FSDS panel and run 2011-2024 with frozen 2025-26 holdout","consensus":true,"stage":"A","stage_a_cagr":null,"stage_a_drawdown":null,"stage_b_cagr":null,"stage_b_drawdown":null,"holdout_months":24,"cost_stress":2.0,"paper_sessions":20,"pass_cagr":0.40,"kill_cagr":0.35,"max_drawdown":0.30,"lineage":"HELIX","change_this_cycle":"recast the additive anomaly score as a two-leg AND-gated state machine with as-filed buyback share retirement","prior_cagr":null,"result_cagr":null,"prior_drawdown":null,"result_drawdown":null,"improved":false,"action":"build_and_run"}

---

## Run complete

The council transcript is an artifact, not a promotion. No live trading or paper eligibility is granted by this run.
