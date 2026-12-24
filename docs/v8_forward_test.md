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

## Method

At an evaluation date, on the live panel (`V8Engine.load_panel()`, the same
panel the daemon trades):

```python
from trading.models import SystemSettings
from trading.services.engine_v8 import V8Engine
from trading.services.strategy_v8 import stats

book = SystemSettings.get_settings().target_portfolio
inc = V8Engine(portfolio=book).replay().equity.loc["2026-12-21":]
cand = V8Engine(portfolio=book, config={"rebal": 7}).replay().equity.loc["2026-12-21":]
stats(inc.pct_change().dropna()), stats(cand.pct_change().dropna())
```

Both replays use the audit's construction — `apply_caps=True`, caps from each
book's own 2.50x uncapped pass, grid anchored at `REBAL_ANCHOR` (2017-01-03).
The replay runs the full panel so the caps are estimated on full history; the
forward window is only the evaluation slice.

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
