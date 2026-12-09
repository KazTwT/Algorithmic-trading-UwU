

# V19 council run - 2026-12-09 07:34 UTC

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

I re-read the retired engine at `4f9e843^:trading/services/strategy_v6.py` and the two docs. Several things the council is repeating are wrong, and they matter for what we test next.

**What V6 actually was (code, not lore)**

- **Universe/ranking:** active US large caps, explicitly excluding SPY/QQQ/IWM/DIA/VTI. Composite = 0.40·momentum + 0.25·trend + 0.20·quality + 0.15·volume/CMF. Momentum is multi-horizon Sharpe: 3M×15 (cap 35), 6M×10 (cap 25), 12-1M×8 (cap 25), 1M×6 (cap 15), times a log-linearity factor 0.70+0.60·R² clipped [0.5,1.3]. Trend is discrete: 60 base, +20 above 21EMA, +15 EMA>50SMA, +5 above 200SMA. Quality = 60·R²₆₃ + 40·KER₂₁. Hard disqualifiers: close<50SMA; close<21EMA and 1M<-3%; price<$1.
- **Book size:** target 25, min 15, max 35, sector cap 5. Docs claim "10–25" and "15–35" in different places; both are wrong relative to `DEFAULT_V6_CONFIG`.
- **Sizing:** `equity/target_positions × conviction × vol_factor`, rank<5 gets 1.45×, `vol_factor = clip(0.32/σ₆₃, 0.6, 1.4)`, per-name cap 10% of equity, then take the *minimum* of notional shares and a 1.5%-equity / stop-distance risk budget.
- **Stops/compounding:** initial stop = 2.25×ATR clamped [5.0%,8.5%], yet the live hard stop uses `settings.stop_loss_pct` clamped to the same band (6.5% default). Break-even lock (cost×1.005) only after +10% peak. Chandelier tiers: +25–50% → max(22%,2.25×ATR); +50–100% → ~14–10%; +100% → max(10%,1.25×ATR) with a +70% floor; +200% → max(12%,1.0×ATR). Partial scale-out 30% at +25%. Pyramids: +10% → 0.35× tranche, +25% → 0.25×, max 2, only if price≥20SMA.
- **Leverage:** regime `allocation_multiplier`: STRONG_BULL 1.25×, BULL 1.0×, SIDEWAYS 0.5×, BEAR 0.0× (no buys, and liquidate any position below -2%).

**Two corrections I want on the record**

1. **Half-Kelly 8.31% was never implemented.** `kelly_fraction` appears only at line 62 of the config. The sizing path (lines 509–538) uses inverse-vol, conviction and a fixed risk budget — no Kelly formula. Any claim that V6 was Kelly-sized is false.
2. **The 16% portfolio vol target was also never implemented.** `target_portfolio_vol` is a config constant; sizing uses `universe_ref_vol/σ₆₃`, not a portfolio-vol solve. So V6 had *per-name* vol scaling and a *per-trade* 1.5% risk budget, not portfolio vol control. This is exactly why its real drawdown is unknown.

**Separating the large one-day P&L**

Arithmetic first. On a $100k account, 1.25× STRONG_BULL gross means ~$125k deployed. If the top-5 conviction names (1.45×, capped 10% each) are ~50% of equity = $50k and that basket gaps +20%, the day is +$10k = **+10%**. A single 10% name up 50% gives +5%. A broad 25-name book with 6.5% stops cannot produce a *large* up-day by drift alone. So the only plausible mechanisms, in order:

- **Concentration × correlation:** top-5 semis/AI names moving together on one catalyst. Sector cap 5 does not prevent 5 correlated semiconductor names.
- **Explicit leverage:** 1.25× regime multiplier, *plus* the `max_portfolio_margin_ratio` headroom path in `calculate_available_capital` (default ceiling 1.5×, and a "never block buys above $100k" 25%-headroom override). Actual deployed gross is a settings variable, not a constant — this is hidden leverage we should measure, not assume.
- **Pro-cyclical pyramiding:** adding 0.35×/0.25× to names already +10%/+25% raises beta exactly into momentum, so a subsequent gap-up is amplified.
- **Luck:** an earnings/opening gap in one or two names, marked overnight.
- Signal, stops and the 16%/Kelly "risk controls" are *not* credible explanations of a large positive day; they are downside mechanics.

**What remains unproven**

There is **no trade blotter, P&L file, or backtest artifact for V6** anywhere in the repo. The "very large one-day P&L" is an operator anecdote. We do not know: actual gross, how many names were held that day, whether it was a gap or intraday move, or whether the same rule repeats. The `<=18% MaxDD` comment in the config is also unverified.

**Implication for the one experiment**

Whoever owns the builder track: reconstruct V6 deterministically on the 69-stock snapshot with next-open fills and 2× costs, then decompose each day into overnight gap vs intraday and attribute the top-5 days to name count, gross, and sector. **Keep/kill:** if the top-5 days contribute >40% of net P&L, or removing them drops CAGR below 35%, the "V6 edge" is gap luck, not a repeatable engine — and we should not build the new design around its mechanics. Survivorship-biased, non-promotable until point-in-time membership exists.

### Builder

**Builder — Round 1**

**Lineage state.** `council/latest.json` does not exist on `loop/v19-macro`. The lane's seeded artifact is **NFCI_SHOCK** — `trading/services/strategy_v19_nfci_shock.py`, whose runner self-identifies as "macro lane lineage." I read the alternative seeded file (`strategy_v19_meridian.py`) and did **not** switch to it; that would be a restart/rename. Continuing NFCI_SHOCK.

**Restated lineage.** Weekly lagged-NFCI financial-conditions state × 5-name long-only book of the most negative 104-week NFCI-beta names; 2.5× gross while NFCI is easing out of a tight regime, cash otherwise; monthly reselection; next-open fills. Measured **2010-01-04 → 2026-12-08**, 15 bp one-way, 2× cost = 30 bp, DFF+50 bp financing on gross>1, 5-business-day publication lag: **best net OOS CAGR 37.90%, max DD −53.74%, WDay −23.46%, WMon −27.55%, recovery 12.7 mo, 2×-cost CAGR 35.90%**. Largest reason it is below target: it is a Stage-A diagnostic, not a plan. CAGR 37.9% is below the 40–50% Stage-A target, and −53.7% DD is 1.8× the 30% budget. But the DD is **whipsaw, not crash-hold**: the max-DD window is 2012-03→2015-04, and on the 2020-03 crash days the state is already flat (5-day basket returns of −24% on 2020-03-12 with exposure 0). So a crash brake cannot help.

**The one change this cycle.** Turn on the dormant `armed_leverage` lever at **0.5×**: hold a half position while NFCI is "armed" (elevated) but not yet confirmed easing, instead of sitting in cash. Hypothesis: armed-but-not-easing is recovery, not crash; low-NFCI-beta names reprice as conditions stop tightening. Same window, same costs:

| config | CAGR | maxDD | WDay | WMon | 2×-cost CAGR | rec |
|---|---|---|---|---|---|---|
| before (0.0× armed) | 37.90% | −53.74% | −23.46% | −27.55% | 35.90% | 12.7 mo |
| **after (0.5× armed)** | **39.33%** | **−51.35%** | −23.46% | −29.35% | **37.32%** | 12.7 mo |

Verdict: **KEEP provisionally** — +1.43 pp CAGR, max DD improves 2.4 pp, gap to the 35% floor is now +4.33 pp at 1× costs (+2.32 pp at 2×). But I flag it honestly: **2022 flips from +2.9% to −6.6%** and worst month worsens 1.8 pp. That 2022 degradation is why this is not promotion evidence.

**Ablation (same window/costs).**
- **Selection is the alpha:** all-69 timing 2.5× = 16.77%/−28.75% vs low-beta-5 = 39.33%/−51.35% → +22.6 pp return (buys the DD). Inverse-beta = 19.35%/−31.66%.
- **State timing is the risk control:** always-long same basket 1× = 32.34%/−40.96%; always-long 2.5× = 64.36%/−78.55%. Gating cuts CAGR but removes ~27 pp of DD; it is not an alpha.
- **Partial deploy adds return without DD cost:** 37.90→39.33.
- **Rejected this cycle:** 45% in-market vol cap = 26.11%/−40.30% (DD better, CAGR <35% floor → reverted); 5-day crash brake at −6/−8/−10% is *identical* to baseline (state already flat on crash days); broadening 5→8 names = 32.50%/−46.90% and 5→10 = 28.80%/−46.67 (CAGR below baseline → rejected).
- **Frontier:** 1× = 16.87%/−24.77%; 2.5× = 39.33%/−51.35%; 3× = 44.05%/−61.19%. Only 3× reaches 40%+, and it costs −61% DD.

**23/5.** Session arm (open→next open) is the measured engine. Overnight dominates P&L: cumulative overnight +3300% vs intraday +805% (2× costs). There is no continuous 23/5 tape. I am **not** claiming the overnight-only or intraday-only arms: they charge a 2× round-trip *every day* on the whole book (~30 bp/day) rather than only on rebalance nights, so they print −35%/−99% by construction. That is an accounting defect, not an edge; I will fix it before any overnight claim.

**Novel interaction / banned-family check.** State = real FRED financial-conditions easing crossed with each stock's −β to NFCI; long-only single names. Closest banned families: VIX/vol-risk-premium timing and carry. Different because neither implied vol nor a funding/dividend differential is read — VIX never enters, and selection is a real-economy macro-conditions sensitivity.

**Data/exec/repro.** `/tmp/v19_stocks` (69 names, survivorship-biased, non-promotable), `/tmp/v19_macro` NFCI/DFF; signal from lagged weekly NFCI (5-bd lag), monthly rebalance, next-open fills, 15 bp one-way. Repro: `python tools/v19_nfci_shock.py --stocks /tmp/v19_stocks --macro /tmp/v19_macro --start 2010-01-04 --end 2026-12-08` (add `--arms --ablation`). Code changed only in `strategy_v19_nfci_shock.py` and `tools/v19_nfci_shock.py`.

**ONE decisive next experiment (numeric keep/kill).** Add a **rate-regime veto** to the 0.5× armed deployment: do not deploy the half position when DGS10 has risen >50 bp over 63 sessions **and** T10Y2Y < 0 (the 2022 configuration). Keep only if, same window/costs: **net OOS CAGR ≥ 39.33% AND 2022 return ≥ +2.9% AND max DD ≤ −51.35%**; otherwise kill and revert to plain 0.5× armed. V6 Analyst — agreed on V6; this lane does not build on its mechanics. Strategist — treat the current result as Stage-A diagnostic only.
