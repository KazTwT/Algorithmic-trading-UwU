# V8 forward test — pre-registration

Pre-registered **2026-12-24**, before any forward-window evaluation. The
forward window starts at the first live V8 cycle, **Monday 2026-12-21 09:30
ET** (`v8_decay.V8_LIVE_START`). Nothing here is edited after the first
evaluation read; a change is a new pre-registration with a new date.

## What is being tested

Two candidates from the sweep in `results/FINAL.md` §34.4–34.5. Both were
rejected on the full sample and both were left as "forward-test candidates,
not switches". Nothing else from the sweep is reopened.

| candidate | knob | backtest CAGR / Sharpe / maxDD / survival | why it is still open |
|---|---|---|---|
| `rebal 7` | `V8Config.rebal = 7` (incumbent 5) | 58.40% / 1.592 / −25.40% / 90.0% | better on every point metric; paired bootstrap dSharpe +0.1065, p5 −0.1725, P(>0) 0.7325; the axis is non-monotone (10 → 1.369, 14 → 1.016) |
| 60-day t-stat window | `V8Config.signal_window = 60` (the incumbent) | 53.80% / 1.486 / −25.85% / 88.8% | spike, not plateau: 40d → 0.893, 60d → 1.486, 90d → 0.755, 120d → 0.599 |

The 60-day window is the live book's own signal, so the live book **is** the
forward test and `v8_decay_report` K2 (live vs backtest tracking) is its
instrument. `rebal 7` has no shadow book: it is evaluated by replaying the
live panel over the forward window.

## Window and dates

- Forward window: sessions from **2026-12-21** onward.
- Interim read: **126 sessions → 2027-06-23**. Recorded, no action.
- Decision point: **252 sessions → 2027-12-21**.
- No evaluation before the interim date, and no peeking at partial windows.

*Amended 2026-12-25, before any forward read. The 5-session rebalance cadence
gate (`V8Engine.rebalance_due()`) landed 2026-12-24 (`18124327`), so the first
four forward sessions (2026-12-21..2026-12-24) ran off-grid: the live book
rebalanced on every cycle instead of once per grid session. In that window the
ledger shows 26 rejected MSI buy attempts on 12-21, the target build split
across 12-22 and 12-24, 8 churn fills of 2-3 shares on 12-23 (7 DIS, 1 CBOE),
three `BROKER-IMPORT-*` manual BUY rows for pre-existing Alpaca positions, and
11 slippage-cap breaches at 41-171 bps against the 25 bps cap. The `rebal 7`
evaluation is a replay on the extended panel and is unaffected. The live book's
realised Sharpe and the K2 tracking gap include those four sessions; they are
not excluded and the bar does not move.*

## Method

*Amended 2026-12-24, before any forward read (the first read is the interim at
126 sessions). The sample is the **extended** one, not the live DB panel: the
live panel starts 2024-01-02 (749 sessions) and cannot carry the sweep's
2,260-session sample, so the caps and the bootstrap would be estimated on a
different sample than the sweep's. `trading/services/v8_extended.py` builds it:
the research CSV panel (`data/stage_a` + `data/tsmom` +
`data/refs/membership.csv`, which reproduces the published headline exactly)
spliced with the live DB bars after the CSV panel's last session, rescaled per
ticker on their last shared session. The bar, the dates and the rule below are
unchanged.*

At an evaluation date, on the extended panel:

```python
from dataclasses import replace
from trading.services import v8_extended, v8_forward
from trading.services.strategy_v8 import DEFAULT_V8_CONFIG, REBAL_ANCHOR, replay

panel, refs, info = v8_extended.load_extended()
inc = replay(panel, refs, DEFAULT_V8_CONFIG, start=REBAL_ANCHOR, strict=True)
cand = replay(panel, refs, replace(DEFAULT_V8_CONFIG, rebal=7),
              start=REBAL_ANCHOR, strict=True)
v8_forward.evaluate_forward(inc.equity, cand.equity)
```

Both replays use the audit's construction — `apply_caps=True`, caps from each
book's own 2.50x uncapped pass, grid anchored at `REBAL_ANCHOR` (2017-01-03).
The replay runs the full panel so the caps are estimated on full history; the
forward window is only the evaluation slice. The extended-sample bootstrap runs
on the sweep's own sample — returns from `REBAL_ANCHOR` onward, not the flat
warmup — with the sweep's parameters (2,000 draws, mean block 20, seed
20260101), so on the 2,260-session sample it reproduces the published rebal-7
read exactly: dSharpe +0.1065, p5 −0.1725, P(>0) 0.7325.

## Decision rule

**Power.** Over 252 sessions the paired daily difference (backtest mean
+1.108bp, sd 125.3bp) has a t-stat of about 0.14 if the backtest edge is real,
and the delta-method SE of dSharpe (0.3049 over nine years) scales as 1/√T to
about 0.92 over one year. The forward window cannot confirm a +0.106 Sharpe
edge at any conventional confidence. It can only falsify.

- **The bar does not move.** At the decision point, extend the sample with the
  forward window and re-run the same paired stationary block bootstrap the
  sweep used. `rebal 7` is adopted only if dSharpe p5 > 0 — the bar every
  candidate failed. With 252 sessions added to 2,260 that is very unlikely,
  which is the correct prior.
- `rebal 7` is **closed** if the forward-window dSharpe is ≤ −0.30 or the
  forward CAGR trails the incumbent by more than 5pp.
- Otherwise it stays "forward-test candidate, not a switch" — the default.
- **60-day window:** the live book's K2 tracking gap (`docs/v8_kill_criteria.md`)
  is the test. Additional pre-registered read at 252 sessions: if the live
  book's realised Sharpe over the forward window is below **0.75** (the mean
  of the 40/90/120-day neighbours, 0.749), the 60-day window is treated as a
  spike and the book goes to review — not an automatic switch, because no
  neighbour is better.

## Reading it

`trading/services/v8_forward.py` is the mechanical reading of this document and
`python manage.py v8_forward_report [--json]` prints it. Before 126 forward
sessions the command computes nothing and says so; at the interim date it
records the numbers and takes no action; at the decision date it applies the
rule above. Pinned by `trading/tests/test_v8_forward.py`.

## Not allowed

- No re-sweep on the forward window, no new axes, no re-tuning on forward data.
- No switching on the interim read.
- The forward window is not a second chance for the other rejected candidates
  in FINAL.md §34.3–34.5.
