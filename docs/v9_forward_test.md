# V9 forward test — pre-registration

Pre-registered **2026-12-27**, before the V9 paper book has traded a single
session. The forward window starts at the **first V9 paper cycle**
(`SystemSettings.v9_forward_start`, recorded once by the autotrader when the
first V9 rebalance executes and never moved). Nothing here is edited after the
first evaluation read; a change is a new pre-registration with a new date.

## What is being tested

The iteration-12 GO candidate — H33 `thr 0.18, hi 1.10` — the only trial in the
117-trial ledger that cleared the binding bar, the paired bootstrap gate and
the parameter-neighbourhood flatness test (`docs/v9_research_decision.md` §4,
iteration 12). V8 stays the frozen production default; V9 is a paper candidate
on its own isolated paper book.

| candidate | knobs | backtest CAGR / Sharpe / maxDD | bootstrap p5 | why it is still open |
|---|---|---|---|---|
| H33 `t0.18_h1.1` | `V9Config` c_ref 0.28, lo 0.5, hi 1.10, thr 0.18, corr_look 60, lev 3.85, vol_look 20 | 55.18% / 1.6055 / −23.51% | +0.0374 | cleared B1–B5, the bootstrap gate and flatness on the 2,260-session sample; the holdout read (2024-01-02..2025-12-30) trails the base on CAGR (123.54 vs 130.61) with a higher Sharpe (2.1809 vs 2.1306) and a shallower maxDD (−18.66 vs −20.72) |

V9 is V8's selection, regime vote and four beta caps with **one** change: the
vol target is replaced by a correlation-conditioned gross multiplier that is
switched off while the base book is in a drawdown deeper than `thr`. The
forward test is the only evidence that can confirm or falsify that change on
data the loop never saw.

## Window and dates

- Forward window: sessions from the first V9 paper cycle onward
  (`SystemSettings.v9_forward_start`).
- Interim read: **126 sessions** after the start. Recorded, no action.
- Decision point: **252 sessions** after the start.
- No evaluation before the interim date, and no peeking at partial windows.

## Method

At an evaluation date, on the **extended** panel
(`trading/services/v8_extended.py`: the research CSV panel spliced with the
live DB bars after the CSV panel's last session, rescaled per ticker on their
last shared session):

```python
from trading.services import v8_extended, v9_forward
from trading.services.strategy_v8 import DEFAULT_V8_CONFIG, REBAL_ANCHOR, replay
from trading.services.strategy_v9 import DEFAULT_V9_CONFIG, replay_v9

panel, refs, info = v8_extended.load_extended()
inc = replay(panel, refs, DEFAULT_V8_CONFIG, start=REBAL_ANCHOR, strict=True)
cand = replay_v9(panel, refs, DEFAULT_V9_CONFIG, start=REBAL_ANCHOR, strict=True)
v9_forward.evaluate_forward(inc.equity, cand.equity, start=start)
```

Both replays run the full panel so the caps are estimated on full history; the
forward window is only the evaluation slice. The extended-sample bootstrap runs
on the sweep's own sample — returns from `REBAL_ANCHOR` onward, not the flat
warmup — with the sweep's parameters (2,000 draws, mean block 20, seed
20260101), so on the 2,260-session sample it reproduces the published read
exactly: p5 +0.0374, p50 +0.1174, p95 +0.2008, P(>0) 0.9955.

## Decision rule

Both dSharpe figures are candidate (V9) minus incumbent (V8).

- **Close first.** V9 is **closed** if the forward-window dSharpe is ≤ −0.30 or
  the forward CAGR trails the incumbent by more than 5pp.
- **Adopt only on the bar.** Otherwise V9 is adopted only if the
  extended-sample paired bootstrap dSharpe p5 > 0 — the bar every candidate in
  the loop had to clear.
- **Otherwise it stays a candidate** — the default.
- **The bar does not move.** No re-sweep on the forward window, no new axes, no
  re-tuning on forward data, no switching on the interim read.

## Reading it

`trading/services/v9_forward.py` is the mechanical reading of this document and
`python manage.py v9_forward_report [--json]` prints it. Before 126 forward
sessions the command computes nothing and says so; at the interim date it
records the numbers and takes no action; at the decision date it applies the
rule above. Pinned by `trading/tests/test_v9_forward.py`.

## Not allowed

- No re-sweep on the forward window, no new axes, no re-tuning on forward data.
- No switching on the interim read.
- The forward window is not a second chance for the other rejected candidates
  in `docs/v9_research_decision.md`.
