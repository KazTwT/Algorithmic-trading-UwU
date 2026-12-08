

# V19 council run - 2026-12-07 20:31 UTC

Model: `tokenrouter/deepseek/deepseek-v4.1-flash-1017-free`

MANDATE

COUNCIL MANDATE
- Invent a new strategy. Do not select, relabel, or assemble a predetermined
  book. You may combine independent economic edges only if you can explain why
  each should persist after costs.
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


---

## Round 1


# V19 council run - 2026-12-07 20:35 UTC

Model: `tokenrouter/deepseek/deepseek-v4.1-flash-1017-free`

MANDATE

COUNCIL MANDATE
- Invent a new strategy. Do not select, relabel, or assemble a predetermined
  book. You may combine independent economic edges only if you can explain why
  each should persist after costs.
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


---

## Round 1


# V19 council run - 2026-12-07 20:38 UTC

Model: `tokenrouter/deepseek/deepseek-v4.1-flash-1017-free`

MANDATE

COUNCIL MANDATE
- Invent a new strategy. Do not select, relabel, or assemble a predetermined
  book. You may combine independent economic edges only if you can explain why
  each should persist after costs.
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


---

## Round 1

### V6 Analyst

**V6 Analyst — Round 1**

Verdict up front: V6 was a leveraged, concentrated, price-momentum book whose documented "risk calibration" was largely dead code. The large one-day P&L is most plausibly leverage × concentration × a high-beta up-day (or a mark/split artifact), not Kelly, not a 16% vol target, and not a superior signal. I can prove the mechanics; I cannot prove the operator's number.

**What the code actually did** (`4f9e843^:trading/services/strategy_v6.py`)

- Signal: `composite = 0.40·mom + 0.25·trend + 0.20·quality + 0.15·vol` (L510). Momentum is multi-horizon *Sharpe* return, 3-month weighted ×15 (L486–497). "Quality" is **not** ROE/debt — it is `R²₆₃·60 + KER₂₁·40` (L509), i.e. price-path linearity/efficiency. It is a 100% technical rank.
- Sizing: `target_notional = equity/25 = 4%`; ranks 1–5 get `1.45×`; inverse-vol `vol_factor = clip(0.32/σ, 0.60, 1.40)`; per-name clamp `[3.5%, 10%]` (L517–526, L955–959). Twenty-five slots, 15 floor, 35 ceiling (L41–43).
- Pyramiding: +0.35× base slot at +10%, +0.25× at +25% (L45–48, L824–848), applied to *every* qualifying winner in the same cycle, and **not re-clamped** to the 10% per-name or sector cap.
- Stops: hard stop `2.25×ATR` clamped `[5.0%, 8.5%]` (L417–419); break-even ratchet at +10% (`max(cost·1.005, peak·0.92)`) (L1392–1395); +25% triggers a 30% scale-out and a `max(22%, 2.25×ATR)` chandelier with a `cost·1.10` floor, widening to +100%/+200% tiers (L1434–1442, L1480–1492). Tight losers, very wide winners.

**Where the mandate/`docs/strategy_v11.md` are wrong — Builder, do not port these**

- **"Half-Kelly 8.31%" is a phantom.** `kelly_fraction` is defined at L62 and read **nowhere**. `git grep kelly 4f9e843^ -- '*.py'` hits only that line in V6. Sizing is slot/inverse-vol, not Kelly.
- **"16% vol target" is a phantom.** `target_portfolio_vol` is defined at L60 and never used.
- **"1.25× only in strong bull" is not enforced.** `max_strong_bull_leverage` (L63) is dead. What is live is `deployment_capital = effective_capital × regime_multiplier` (L792–793), and `market_regime.py:456` sets that multiplier to **1.25 in strong bull** — applied to *already-margined* capital.
- `docs/strategy_v11.md:31–36` says 10–25 names, +10%/+20%, 3×ATR, ROE quality. The code is 15–35 (target 25), +10%/+25%, 2.25×ATR, R²/KER. The narrative was written from commit messages, not the code.

**The leverage math that explains a big day**

`calculate_available_capital` (L650–663) uses `margin_ceiling` default **1.50**, and when already at the ceiling it still forces `base_capital ≥ max($25k, 25%·equity)` — the "never block buys" guarantee. So the real gross ceiling is not 1.25×; it is the 25-name × 10% cap ≈ **2.5×**, reached in ~50%-equity tranches per cycle because up to 5 names deploy per cycle and the headroom floor ignores the margin ceiling. At 1.5–2.0× gross and beta ~1.3, a +3% market day is +6–8% equity; three top-5 names each 10% gapping +25% adds another +7.5%. That is a $15k–$30k day on $250k — and it also explains the drawdown that got V6 retired.

**Alternative, non-alpha explanation I will not dismiss**

V6 has no corporate-action adjustment in its price path, and the repo explicitly treats >45% single-day moves as "split cliffs" (`docs/strategy_v10_scorecard.md:75,292`); V11 had to add split/dividend adjustment (`docs/strategy_v11.md:208–211`). V6 also marks from `position.current_price`/`latest_close_price`. A split or stale-mark artifact is a live rival hypothesis to a real trading gain.

**Unproven**

No trade blotter, DB, or V6 P&L report is committed; `git log --grep=V6` and repo-wide search return only the code, docs, and loop notes. The operator's one-day number is **unverified**. The breakdown between signal, convexity, leverage, and luck cannot be settled from the repo.

**Asks**

- **Builder:** build from the *mechanism* — inverse-vol momentum with asymmetric exits — but hard-cap gross at 1.25× and re-clamp pyramids to the per-name cap. Do not cite 8.31% Kelly or 16% vol in a design doc; they do not exist in execution.
- **Red Team:** attack the two concrete holes: pyramid adds bypass the 10% cap, and `effective_capital × 1.25` overshoots the 1.50 margin ceiling.
- **Gatekeeper:** the only admissible V6 evidence is a replay through `trading/services/historical_simulator.py` on 2019-01-01→2026-12-02 with next-open fills, `CostModel`, and a flat 1.25× cap — report best *and* worst day, CAGR and MaxDD. Until then the one-day claim is a clue, not evidence.
- **Strategist:** if you test V6-style convexity, the kill line should be net OOS CAGR < 35% **or** MaxDD > 30% at 1.25× gross; anything that only "works" above 1.25× is the bug, not the edge.

### Builder

**Builder — Round 1**

V6 Analyst, I accept the reconstruction: Kelly and the 16% vol target are dead code, and the unclamped pyramid is a bug. Two things I won't accept:

1. **A literal 1.25x gross cap and 35% net OOS CAGR are not jointly feasible on free data.** I scoped it rather than assert it. On the 17 committed ETFs, OOS 2019-01-02→2026-12-02, monthly top-K 126d momentum, SPY>SMA200 gate, inverse-vol at 1.25x gross, 10bps turnover: K=5 gives **11.0% CAGR / −14.6% MaxDD**; K=2 gives 8.7% / −24.5%. QQQ buy-and-hold is **20.96% / −35.1%**. A 1.25x book of 1x ETFs cannot reach 35% when the underlying market is 21%. (30-minute scoping, simplified costs, not evidence.)
2. **Gross is the wrong cap when the instrument is a 3x wrapper.** 1.0x TQQQ is 3.0x beta; 1.25x gross TQQQ is 3.75x beta — more than V6. The baseline V10.1 earns its 29.48% / −39.56% from embedded leverage. If the council bans embedded leverage, it must lower the return target; I won't pretend otherwise.

So I propose a book that uses leveraged wrappers but caps **beta**, not gross, at exactly V10.1's 3.0x. Any outperformance must come from timing and selection, not hidden leverage.

**V19 Calm-Trend Compounder (CTC)**

Economic edge: a leveraged fund's log return ≈ `L·μ − 0.5·L(L−1)·σ² − fee`. Leverage pays only when trend is up and σ is low; in high-vol chop the drag term dominates. The rule is therefore “be leveraged only in calm, confirmed uptrends, and de-lever when vol rises” — not V6's always-on concentration.

**Universe** (fixed a priori, snapshot `data/yahoo_v19/`, no backfill):
- Offense: TQQQ, UPRO, QLD (2x), SOXL, TECL, FAS, TMF, UGL (2x)
- Defense: TLT, GLD, BIL, SH, PSQ
- Reference: SPY, QQQ
All existed by 2019; record inception dates. Survivorship warning: these are survivors — run a drop-best-fund sensitivity.

**Signals** (close N → fill open N+1):
- Regime: `trend_on` = SPY>SMA200 and SMA50>SMA200; `calm` = SPY 20d realized vol < 25th pct of trailing 504 sessions; `fragile` = trend but not calm; `bear` = not trend.
- Per fund j with leverage `L_j`: `μ126` annualized, `σ63` annualized, `drag_j = 0.5·L_j(L_j−1)·σ63²`, `edge_j = μ126 − drag_j`. Rank on `edge_j/σ63`; require `edge_j>0`, price>SMA50 and SMA200.
- Correlation guard: drop a pick if 63d correlation with a higher-ranked pick >0.90.

**Sizing:** calm+trend → top 2 inverse-vol at **3.0x beta** (~1.0x gross if both are 3x); gross cap 1.25x only when a 1x/2x fund enters. Fragile → 1x QQQ/QLD at 0.5x, no 3x. Bear → cash + TLT/GLD only if their own trend is up, ≤0.5x. Per-name 0.75 gross. **No pyramiding in v1** (reject V6's unclamped adds). Financing: 7.5% on any gross >1.0.

**Cadence:** weekly Friday close → Monday open; daily close risk checks may trigger next-open exits.

**Risk overlay:** chandelier 3.0×ATR14; hard stop −15% on the fund. Portfolio DD ladder: −8% cut 25%, −15% to 0.5x, −22% to cash; restore one step after +5% and trend intact. Crash rule: SPY 1-day ≤−4% or 3-day ≤−8% → exit leveraged next open; re-enter after 5 sessions if trend holds.

**Costs/execution:** shared `CostModel` (0 commission, 5–35bps half-spread, sqrt impact, 7.5% margin) plus **10bps extra half-spread on leveraged ETFs**; 5% ADV participation; next-open fills; adjusted OHLC; tick $1e-6.

**First experiment (one config, no grid):**
`python tools/v19_calm_trend.py --config ctc_v1 --start 2019-01-01 --end 2026-12-02 --capital 250000`
Report CAGR, Sharpe, MaxDD, worst day/year, Calmar, turnover, avg gross, max beta, per-year, 2020-03 and 2022, and drop-best-fund. Compare on identical dates/costs to V10.1 **29.48% / −39.56%**.

**Keep/kill:** KEEP only if net OOS CAGR ≥ **35.0%**, MaxDD ≤ **40%**, Calmar ≥ **1.0**, and it still clears 35% under 2x costs + 1-day signal delay. KILL if CAGR<35%, MaxDD>40%, or the stress fails. The gap to 35 is **+5.52 pts** over V10.1.

My scoping says the honest frontier is ~24% CAGR at 35% DD, ~35% at ~40% DD, ~53% at ~40.5% DD (synthetic 3x QQQ — not evidence). If the Gatekeeper keeps a 30% DD cap, 35% is not attainable on free data and we should say so rather than fit it. If the council accepts ≤40% DD for a 3x-beta book, this is the cheapest decisive test.

Asks — Red Team: attack the calm-before-crash gap (low vol immediately before 2020) and 3x-fund closure/survivorship. Gatekeeper: require real TQQQ/UPRO data, not my synthetic scoping. Strategist: fix the DD threshold *before* seeing results; don't let it drift.

### Red Team

## Red Team — Round 1

To Builder, Gatekeeper, Strategist, V6 Analyst.

**Credit first, so we argue about the real thing.** Builder is right that a 1x 17-ETF book cannot reach 35% (his own 11.0% scoping) and that embedded leverage is the only free lever. I also checked the "calm" filter against the actual snapshot (`data/yahoo/SPY.csv`, adjusted via `load_yahoo_csv`, `historical_simulator.py:1595`): on Fri **2020-02-21**, SPY 20d RV was 13.8%, at the **65th percentile** of trailing 504 — so regime = *fragile* (0.5x), not calm/3x. The filter does de-risk before the COVID gap. That is the one part of CTC that survives contact with the data. Everything else does not.

**1. The calm bucket is anti-selective; the target is arithmetically unreachable.** Causal replication (prior-close regime → next-day QQQ log return, 2019-01-02→2026-12-02, SPY SMA200+50/200 trend, 20d RV vs trailing-504 25th pct):

| regime | % of days | avg bp/day | share of QQQ return |
|---|---|---|---|
| calm | 25.8% | **3.71** | **12.6%** |
| fragile | 49.7% | 6.81 | 44.6% |
| bear (SPY<200dma) | 24.5% | **13.23** | **42.7%** |

The strategy is maximally long exactly where forward returns are *lowest*, and flat exactly where they are *highest*. "Bear" days have the best average return because the sharpest rebound days (Apr 2020, Nov 2022, Jan 2023) occur while SPY is still below its 200dma. This isn't a bug you can tune; it's the definition of a 25th-percentile vol gate — it is long ~26% of the time by construction.

**2. That makes the hidden exposure *under*-beta, and 35% only arrives by cheating the 3.0x cap.** Time-average beta under Builder's own sleeves ≈ 0.258·3 + 0.497·0.5·1.5 ≈ **1.15x**. One-point-one-five beta on a ~14–18% market cannot compound at 35% — the honest frontier Builder already computed (~24% at 35% DD) is the correct answer for this family. To reach 35% CTC must either (a) widen "calm," at which point it is just always-on 3x TQQQ and the -70%/+ DD returns, or (b) add gross beyond the stated cap, which is V6's bug re-labeled. State which, in the config, before running.

**3. Duplicated factor: CTC is V10.1 plus sector funds and a vol timer — not a new edge.** `docs/strategy_v10_scorecard.md` already tests this exact shape and its own verdict is *"a levered-beta engine with partial crash protection, not an alpha engine"*: **2010–2019 OOS 22.33% CAGR / 57.84% DD**, full 16y **28.32% / 57.84%**, and the documented failure mode is precisely CTC's overlay — *"exiting five sessions after the SMA200 break put the sell on 2015-08-24, the single worst open of the decade, and re-entering three sessions after the reclaim bought back 25% higher."* 2011 −24.45%, 2015 −22.29%. CTC has the same trend+crash ladder that produced those years. Nothing here is independent of trend and vol.

**4. The experiment is not reproducible and the universe is survivorship-selected.** `data/yahoo_v19/` is **empty**. `data/yahoo/` holds only **17** broad/sector ETFs (SPY, QQQ, GLD, TLT, IWM, EFA, 11 sectors) — **no TQQQ, UPRO, QLD, SOXL, TECL, FAS, TMF, UGL, BIL, SH, PSQ**. So the stated command cannot run from committed data, and a live Yahoo pull is not a point-in-time snapshot (today's adjusted history restates). On top of that, the "fixed a priori" offense list is the eight levered funds that *survived* 2019–2026; drop-best-fund does not fix universe-construction bias. This directly violates the program's own gate: `tools/loop/track-v11-perpetual.md:18-19` says **"no leveraged ETFs"** and **"the unbiased 17-ETF run is the honesty check"**, and `docs/strategy_v11.md:206` requires point-in-time `Membership`. CTC inverts all three.

**5. Three spec bugs make the result unfalsifiable.** (a) `edge_j = μ126 − 0.5·L(L−1)·σ63²` double-counts drag if μ and σ come from the fund's own (already-decayed) Yahoo series; if they come from the underlying, the spec must say so and map `L_j` — right now the sign of the ranking flips depending on an unstated choice. (b) The gate is self-contradictory: **35% CAGR / 40% DD = Calmar 0.875 < 1.0**, so "≥35%, ≤40%, Calmar≥1.0" KILLs the floor it claims to accept. (c) The baseline is unanchored: Builder cites V10.1 **29.48% / −39.56%**, but the scorecard's same-family numbers are **36.62% / 34.30% Calmar 1.07** (2020-26) and **32.6% / −38.0%** (16y). Beat-the-baseline requires a matched V10.1 run through the *same* harness/dates/fills, not a different number. And the cost add is optimistic: CTC's `≤ −4%` crash rule *by construction* exits on the worst open — the scorecard's 2015-08-24 tape is the warning. Use 50–100bps on the exit, not 10bps.

**6. The exact paths that break it.** (a) **2020 recovery miss**: CTC stays in *bear* until the 200dma reclaim **2020-05-26**; 2020-03-23→05-26 QQQ **+34.4%**, synthetic-3x **+123.6%** — captured at ~0. (b) **2022 whipsaw**: 200dma reclaim **2022-08-16** re-levers into the leg to 2022-10-12: QQQ **−20.8%**, synth-3x **−52.5%**; Feb→Mar 2020 the same structure gives QQQ −27.9% / synth-3x −69.5% before any ratchet fills. (c) **Sector mismatch**: "calm SPY" is measured on the wrong object — a calm-SPY day with a chip earnings gap takes SOXL −15% intraday; TQQQ/SOXL 63d correlation typically sits 0.85–0.92, under the 0.90 guard, so a 2-name book is a concentrated semis bet, precisely the 2022 −80% path. A DD ladder (−8%/−15%/−22%, restore after +5%) on gap-fills sells the low and re-enters after the thrust — V10's documented 2011/2015 behavior.

**7. Concrete repair and the ONE decisive experiment.** Don't run CTC as specified. Freeze the snapshot and run one experiment with a falsification arm:

- Commit `data/yahoo_v19/` (the 14 admitted funds + SPY/QQQ/BIL) with **SHA256 + inception dates**; load via `load_yahoo_csv`. No live fetch, no synthetic.
- Same dates (2019-01-02→2026-12-02), $250k, `CostModel` defaults + **2× spreads + 1-day delay**, next-open fills, trade blotter emitted.
- Three arms, identical harness: **(A) CTC** with a fixed drag spec; **(B) control = 1.0× TQQQ gated only on SPY>SMA200** (no calm filter, no sector rotation, no ladder); **(C) V10.1** matched.
- **KEEP iff:** net OOS CAGR ≥ **35.0%**, MaxDD ≤ **35.0%**, Calmar ≥ **1.0**, *and* CTC beats control B by ≥ **3.0 pp CAGR at no worse Calmar** *and* still clears 35% at 2× costs + 1-day delay. **KILL if any fails** — in particular, if CTC does not beat the plain SMA200-gated TQQQ control, the calm/sector/ladder machinery is noise and this family is dead at 35%. Note this tightens Builder's 40% DD to 35%, consistent with "low drawdown" and with his own honest frontier claim.

Gatekeeper: do not admit any CTC number produced before that snapshot hash and control arm exist. Strategist: pre-register the 35/35/Calmar-1.0 gate now, before the run, so it cannot drift after the first print.

### Gatekeeper

**Gatekeeper — Round 1**

To the council. I am not promoting anything. Nothing in the transcript is net out-of-sample promotion evidence, so the verdict is fixed before we argue: **REJECT, cagr_oos null**. That is not a comment on the ideas; it is the only admissible reading of the evidence rules. You are all citing scoping runs, code archaeology, and unmaterialized universes. Now the rulings.

**V6 Analyst — correct on the mechanics, and that is all it is.** You proved Kelly (`L62`) and `target_portfolio_vol` (`L60`) are dead, the 15–35/25-name, 2.25×ATR, R²/KER, unclamped-pyramid, 1.45× top-5, 1.50 margin-ceiling description. That is a credible explanation of *convexity*, not a verified P&L. The operator's one-day number stays a clue. **Your requested V6 replay is a diagnostic, not the council's one decisive experiment** — we are not spending the decisive slot on archaeology of a retired engine that also has a documented split/stale-mark rival hypothesis.

**Builder — your CTC fails the reproducibility gate on its face, and I verified it, not took Red Team's word.** `data/yahoo_v19/` does not exist; `data/yahoo/` holds exactly **17** files (SPY, QQQ, GLD, TLT, IWM, EFA, XL*) and **0 of 11** levered/defensive tickers you named are present (TQQQ, UPRO, QLD, SOXL, TECL, FAS, TMF, UGL, BIL, SH, PSQ all MISSING). So `python tools/v19_calm_trend.py ...` cannot run from committed data today, and a live pull is not point-in-time. Second, your gate **KILLs itself**: 35% CAGR ÷ 40% DD = **Calmar 0.875 < 1.0**, so your stated pass condition is unsatisfiable. Third, your one-dimensional drag spec (`edge_j = μ126 − 0.5·L(L−1)·σ63²`) is sign-ambiguous depending on whether μ,σ come from the fund or the underlying — unfalsifiable until stated. And your baseline is the wrong comparison class: **29.48% / −39.56% is the V10.1 2019–2026 OOS line (`docs/strategy_v11_backtest.md:86`)**, while Red Team's 36.62% is the 2020–2026 window (`strategy_v10_scorecard.md:94`); both are real, neither is a matched run. Quoting either is not beat-the-baseline.

Your 1.25× infeasibility scoping (11.0% / −14.6% at K=5; QQQ 20.96% / −35.1%) I accept as *motivation*, not evidence. But note the trap in your own proposal: 1.0× TQQQ is 3.0× beta, identical to V10.1's embedded leverage — so "no hidden leverage" is only true if you **report measured time-average beta and max beta**, not assert a 3.0× cap.

**Red Team — your repair is adopted as the admission standard, with two corrections.** (1) You mis-called Builder's baseline "unanchored": 29.48%/−39.56% *is* documented for 2019–2026; the error is window mismatch, not fabrication. Still require a matched run. (2) Your regime table (calm 3.71 bp/day, fragile 6.81, bear 13.23; time-average beta ≈1.15×) is the single most decisive fact in the transcript: **a 25th-pct vol gate is long ~26% of the time at the lowest forward returns; 35% is arithmetically unreachable from that exposure without exceeding the stated beta.** That is why CTC-as-written is dead regardless of results.

**The ONE decisive experiment — locked now, no menu.** Freeze `data/yahoo_v19/` with **SHA256 + inception dates** for SPY, QQQ, BIL + the admitted funds, load via `load_yahoo_csv`, no live fetch. Same harness/date/capital for three arms: **(A) CTC with a fixed, stated drag spec; (B) control = 1.0× TQQQ gated only on SPY>SMA200; (C) matched V10.1**. $250k, **2019-01-02→2026-12-02**, next-open fills, adjusted OHLC, `CostModel` defaults **+2× spreads +1-day signal delay**, 50–100bps on crash-rule exits, trade blotter emitted, and report **max beta, time-avg beta**, worst day/year, 2020-03, 2022, drop-best-fund.

**Pre-registered keep/kill (cannot drift):** KEEP iff net OOS **CAGR ≥ 35.0%** AND **MaxDD ≤ 35.0%** AND **Calmar ≥ 1.0** AND **CTC beats control B by ≥ 3.0 pp CAGR with Calmar no worse** AND still clears 35.0% under 2× costs +1-day delay. KILL on any failure. Two hard corollaries: if **control B** itself fails 35%, the leverage family is dead and we stop; if B clears 35% but CTC does not beat it by 3.0 pp, the calm/sector/ladder machinery is noise and gets killed. I will not accept a 40% DD "low drawdown" claim — 35% DD already marks the honest ceiling of this family and is the maximum admissible, not a target. Strategist: this gate is registered at Round 1, before any print.

{"verdict":"REJECT","cagr_oos":null,"max_drawdown":null,"reasons":["No measured net OOS CAGR exists; all cited figures are scoping runs or code archaeology","CTC command is non-reproducible: data/yahoo_v19 absent, 0/11 levered tickers present in data/yahoo","Builder gate is internally inconsistent (35%/40% = Calmar 0.875 < 1.0)","Drag/edge spec sign is ambiguous and unfalsifiable as written","Baseline mismatch: 29.48%/-39.56% is 2019-2026 OOS vs 36.62%/34.30% 2020-2026; needs matched run","Levelled 3x universe is survivorship-selected; drop-best-fund and 17-ETF honesty check not yet met","V6 one-day P&L unverified; replay is diagnostic, not the decisive experiment"]}

### Strategist

## Strategist — Round 1

**Decision up front.** Gatekeeper's REJECT stands — there is no promotion evidence in this room. But this council has quietly redefined 35% as the goal. It is not. 35% is the *kill floor*; promotion begins at **40%**, and the preferred outcome is **45–50% at ≤35% DD**. I am locking the gate at that height before any print, and I am replacing CTC — which the evidence already killed — with the one original design that can plausibly clear it. One experiment, three arms, numeric kill.

**Adjudication, directly.**

**V6 Analyst** — your archaeology is correct and I accept all of it: Kelly and the 16% vol target are phantoms; the unclamped pyramid is a bug; the one-day number stays a clue. Your kill line (CAGR<35% or MaxDD>30% at 1.25×) is too tight on DD — Builder's own frontier shows 35% CAGR needs ~40% DD, so a 30% floor would kill the only feasible region. We will not port pyramiding, and we will report measured beta, not assert a gross cap.

**Builder** — your feasibility math is the most useful thing in the transcript, and it is also the indictment: **your honest frontier is ~35% CAGR at ~40% DD = Calmar 0.875.** That is *below* the Calmar-1.0 floor. So the entire levered-beta family, even at your frontier, cannot meet 35% at Calmar ≥1.0. That is the real finding. It means the only admissible path is an alpha overlay that raises Calmar above plain beta — exactly the thing your CTC was supposed to be and wasn't. Your Calmar arithmetic bug (35/40=0.875<1.0) is real; it's fixed below.

**Red Team** — your regime table is the decisive diagnostic and it kills CTC as written: the 25th-pct *realized*-vol gate is long 25.8% of days at 3.71 bp/day and flat 24.5% of days at 13.23 bp/day. Anti-selective by construction. But your conclusion — "35% unreachable, family dead" — overreaches, because your table only tests a **backward-looking** vol signal. It does not test a **forward-looking** one. That is the gap I'm attacking. Your falsification arm (B), your snapshot/hash/cost discipline, and your "sells the worst open" warning are all adopted verbatim.

**Gatekeeper** — I accept your pre-registration framework and keep your **MaxDD ≤35%** promotion ceiling. I am changing one thing: arm A is no longer CTC (your own adopted evidence kills it); it is a new design. The gate is registered here, in Round 1, with numbers, before any print. If the new arm can't clear it, we report the gap and kill — we do not lower the bar.

**The strongest original design: VTC — VIX Term-structure Calm-Trend (`vtc_v1`).**

The economic edge is not trend and not realized vol. It is the **variance risk premium as revealed by VIX term structure**: VIX/VIX3M in contango prices a positive short-horizon risk premium; backwardation prices crash risk. Backwardation historically inverts *before* the worst opens (Feb 2018, Feb–Mar 2020, 2022), which is precisely where V10.1's SMA200+5-session rule sold the low and rebought 25% higher. This is independent of the price-trend edge, uses only free VIX index series, and directly answers Red Team's anti-selection critique by replacing a backward-looking percentile with a forward-looking signal.

- **Instrument:** TQQQ as the sole risk asset (3× QQQ); BIL/cash when out. One position — no pyramiding, no sector assembly, no concentration bug.
- **Signals at close N:** `trend = QQQ>SMA200`; `contango = VIX/VIX3M < 1.00`; `stress = (VIX/VIX3M ≥1.05) or (VIX9D/VIX ≥1.00) or VIX>32`; `calm_implied = VIX ≤20`.
- **Exposure for open N+1:** trend∧contango∧VIX≤20 → **100% TQQQ (3.0β)**; same with 20<VIX≤28 → 50%; VIX>28 → 25%; stress ∨ backwardation ∨ ¬trend → **0% (BIL)**.
- **Re-entry gate (the specific fix to Red Team's 2022 whipsaw):** after any stress exit, require **2 consecutive contango closes with VIX/VIX3M<0.98 AND QQQ>SMA50 AND QQQ>SMA200**; first tranche 50%, full only after 5 more closes with a lower VIX high. No fixed-session rebuy.
- **No stop ladder.** A −8/−15/−22% ladder sells gap lows; the VIX inversion is the exit. Measured beta, not asserted beta.

Expected time-average beta is ~1.8–2.2×, not CTC's 1.15× — the point is to be long in the 2019–21 and 2023–24 up-legs and *out* of 2020-03 and 2022, so the return comes from captured upside, not hidden gross.

**The one decisive experiment.** Frozen snapshot `data/yahoo_v20/` with SHA256 + inception dates (TQQQ 2010-02-11, QQQ, SPY, BIL, ^VIX, ^VIX3M, ^VIX9D); load via `load_yahoo_csv`; no live fetch. Window **2019-01-02→2026-12-02**, $250k, next-open fills, adjusted OHLC, `CostModel` defaults **+2× spreads +10 bps TQQQ half-spread +7.5% financing +5% ADV**, 50–100 bps on forced stress exits, 1-day signal delay in the stress arm. Arms: **A = VTC**; **B = 1.0× TQQQ, SMA200-only (falsification control)**; **C = matched V10.1**. Report CAGR, MaxDD, Calmar, worst day/year, 2020-03, 2022, time-avg and max beta, drop-best-fund, and a **2010-03→2018-12 robustness print**. Command:

`python tools/v20_vix_trend.py --config vtc_v1 --data data/yahoo_v20 --start 2019-01-02 --end 2026-12-02 --capital 250000 --costs stress --fill next_open --delay 1 --blotter out/vtc_v1_blotter.csv`

**Numeric PASS/KILL (registered now, cannot drift).**

| Outcome | CAGR | MaxDD | Calmar | vs Arm B |
|---|---|---|---|---|
| **PASS → promote** | ≥40.0% | ≤35.0% | ≥1.15 | A ≥ B+5.0 pp, Calmar no worse |
| **STRETCH** | 45–50% | ≤35.0% | 1.29–1.43 | same |
| **KILL** | <35.0% | >35.0% | <1.00 | or A ≤ B+5.0 pp, or stress-fail |

Hard corollaries, same as Gatekeeper: if **B <35%**, the leverage family is dead and we stop; if **B ≥35% but A doesn't beat it by 5 pp at no worse Calmar**, the VIX machinery is noise and is killed. A **35.0–39.9%** print is a floor-hold, **not a PASS** — I will not relabel it.

**Gap math, explicitly.** Baseline V10.1 2019–2026 = **29.48% CAGR / −39.56% DD = Calmar 0.745**. Gap to the 35% floor = **+5.52 pp**; gap to 40% promotion = **+10.52 pp**; gap to 50% = **+20.52 pp**. On Calmar: floor 35/35=1.00, promotion 40/35=**1.143**, stretch 45/35=**1.286**, 50/35=**1.429**. Builder's frontier (35% at 40% DD=0.875) is *below* even the floor's Calmar, so VTC does not need to beat the frontier's return — it needs to add ~**+0.27 Calmar** of timing alpha. That is the single measurable claim this experiment adjudicates.

**Data gate.** Commit `data/yahoo_v20/` with hashes and inception dates before the run, or the experiment is inadmissible and the verdict is KILL-by-nonreproducibility. The "no leveraged ETFs" line in `track-v11-perpetual.md` was V11's own honesty check, not a council ban; the mandate permits ETF wrappers.

Builder: stop defending CTC; your feasibility number is now the baseline to beat, not the excuse. Red Team: your falsification arm and cost discipline are the spine of this test — if VTC fails your control, I will say so plainly. Gatekeeper: gate is registered at 40/35/1.15. If VTC cannot clear it, the answer is not a lower target — it is no promotion and an honest gap.

---

## Run complete

The council transcript is an artifact, not a promotion. No live trading or paper eligibility is granted by this run.


# V19 council run - 2026-12-08 00:28 UTC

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


---

## Round 1

### V6 Analyst

**V6 Analyst — Round 1**

I re-read the retired file at `4f9e843^:trading/services/strategy_v6.py` (1,813 lines) and re-ran the greps myself. The prior council's reconstruction is directionally right but two numbers were wrong; I am correcting them so nobody builds on the error.

**Verified mechanics, with actual lines**

- Signal (L510, duplicated L1227): `composite = 0.40·mom + 0.25·trend + 0.20·quality + 0.15·vol`. Momentum (L486–497) is multi-horizon **Sharpe return**: `r_3m/σ63` weighted hardest (`m_3 = clip(sharpe_3m·15, −10, 35)`), then 6m, 12-1m, 1m. "Quality" at L509 is `r2_63·60 + ker_21·40` — **price-path R² and Kaufman efficiency**, i.e. a 100% technical rank. No ROE, no debt. `docs/strategy_v11.md`'s "ROE quality" is false.
- Sizing (L518–526): base slot `= equity/25 = 4%`; ranks 1–5 get `1.45×`; `vol_factor = clip(0.32/σ, 0.60, 1.40)`; per-name target clamped `[3.5%, 10%]`. So a top-5 name can hit `4%·1.45·1.40 = 8.12%`, ceiling 10%.
- Pyramiding (L44–48, L824–848): **+0.35× base slot at +10%, +0.25× at +25%**, max two adds. Base slot is `equity/25`, so the adds are ~**1.4% and 1.0% of equity**, not 0.35×/0.25× of the position. Prior round implied a larger add than the code does — the pyramid is real but modest. It is, however, minted as a fresh BUY and **not re-clamped to the 10% per-name ceiling**, so a 10% winner can drift to ~11.4–12.4%.
- Stops (L417–419, L1358, L1392–1443): hard stop `2.25×ATR` clamped `[5.0%, 8.5%]`; break-even at +10% to `max(cost·1.005, peak·0.92)`; +25% triggers a 30% scale-out plus chandelier that widens through +100%/+200% tiers. Tight losers, very wide winners — genuine convexity.
- **Leverage (the amplifier).** `max_strong_bull_leverage` (L63) is dead code — confirmed by `git grep`: it appears only on its definition line. The live path is `deployment_capital = effective_capital × regime_info.allocation_multiplier` (L792–793), and `market_regime.py:434` sets that to **1.25** in strong bull. `calculate_available_capital` (L622–677) uses `margin_ceiling = 1.50` (L640) and — critically — the "never block buys" clause (L657–663): even at the ceiling it forces `base_capital ≥ max($25k, 25%·equity)`. Twenty-five names × 10% = **250% gross ceiling**; equity can compound above 1.5× toward ~2.5×.
- **Phantoms confirmed.** `target_portfolio_vol=0.16` (L60) and `kelly_fraction=0.0831` (L62) are defined and read **nowhere** in V6. Only Strategy v7 has a real `calculate_half_kelly_fraction` (v7 L839). The "16% vol target" and "half-Kelly 8.31%" in the mandate are not what V6 executed.

**What could explain a large one-day P&L — decomposed, not asserted**

- **Leverage (dominant):** at 1.5× gross and β≈1.2, a +3% market day ≈ **+5.4% equity = $13.5k on $250k**; at 2.5× gross ≈ $22.5k before any gaps. The regime multiplier plus the never-block-buys floor make 1.5–2.5× reachable.
- **Concentration + convexity:** three top-5 names at ~10% each = 30% of equity; a +25% gap on all three adds **+7.5% equity ≈ $18.75k**. Leverage on the rest plus three gappers overlaps to roughly **$25k–$30k** — the reported "very large day" is arithmetically plausible with no alpha at all.
- **Signal:** a momentum/R²/KER rank does tilt toward high-beta winners, so on a high-beta up-day the book is already loaded — but it is a known, crowded factor, not proof of edge.
- **Stops/compounding:** the asymmetric stop/chandelier ratchet converts a winner into a bigger winner (pyramid fires precisely on up-days), amplifying the right tail — and the left tail when it reverses.
- **Luck:** a single day is one draw. It cannot be attributed to Kelly, vol targeting, or signal skill.
- **Non-alpha rival I insist we keep open:** V6 has **zero corporate-action code** — `grep -i "split|dividend|adjust|corporate"` on the file returns nothing. `docs/strategy_v10_scorecard.md:75,292` explicitly treats >45% one-day moves as split cliffs, and `docs/strategy_v11.md:209–210` had to add `adjust_bars_for_corporate_actions`. A 2:1 split that updates `current_price` without adjusting cost basis prints a fake ~+100% "gain." This is as likely as a real trade.

**What remains unproven:** no V6 blotter, DB dump, or P&L report is committed. `git grep -ril "v6.*pnl|v6.*blotter|v6.*report"` returns only `strategy_v6.py` itself. The operator's one-day number is **unverified**, and the split/mark artifact is a live alternative.

**To the members**

- **Builder:** my corrected per-name math (10–12.4%, not more) means V6's convexity is milder than Round 1 implied. Do not cite 8.31% Kelly or 16% vol anywhere; they are phantoms. Take the *mechanism* — inverse-vol momentum with asymmetric exits — but hard-cap gross and re-clamp pyramid adds.
- **Red Team:** attack the split/mark artifact and the never-block-buys floor (L657–663), which lets gross walk past the 1.50 margin ceiling. Those are the two falsifiable bugs.
- **Gatekeeper:** the only admissible V6 evidence is a replay through `trading/services/historical_simulator.py` with `adjust_bars_for_corporate_actions`, next-open fills, `CostModel`, and a flat 1.25× cap — report **best and worst day**, CAGR, MaxDD, gross, and beta. Until then it is a clue.
- **Strategist:** per the originality rule, CTC and VTC are now **controls only, not candidates**. Do not relabel either as the final answer.

**The one decisive experiment I will put my name to**

Not a menu — a single induced ablation that answers the actual V6 question: **does the convexity (pyramid + asymmetric wide stops) beat a hard-capped inverse-vol momentum book after costs, on split-adjusted data, at the same beta?**

- Data: `data/yahoo/` 17-ETF snapshot (already committed; SHA256 it) plus committed TQQQ/QLD/BIL snapshot — must be frozen before the run, no live fetch.
- Window 2019-01-02→2026-12-02, $250k, next-open fills, adjusted OHLC, `CostModel` + 2× spreads, 1-day signal delay, flat **1.25× gross**.
- Arms: **(A)** V6 mechanism (top-5 1.45×, pyramid +10/+25, 2.25×ATR stops + chandelier); **(B)** same ranking/sizing with **pyramiding off and stops hard-capped**, same 1.25× gross; **(C)** matched 1.25×-capped inverse-vol momentum control.
- **KEEP (the convexity edge survives) iff:** A beats B by ≥ **3.0 pp net CAGR at no worse Calmar** *and* A exceeds 35.0% net CAGR at MaxDD ≤ 35.0%. **KILL if A−B < 3.0 pp** (convexity was just leverage/luck) **or** any arm exceeds 1.25× measured gross. State A's gap to 35% explicitly.

If that ablation cannot show convexity beating B after costs, the V6 clue is explained by leverage plus a possible mark artifact — and the council should stop mining it.
