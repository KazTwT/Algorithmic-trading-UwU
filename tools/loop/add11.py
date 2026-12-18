"""Append Addendum 11 to the three reports and re-mark the stale superseded note."""
import io

OLD = ("**p10 is $0 in every slice.** *(Superseded by Addendum 10: with the "
       "dispersion overlay p10 rises to $5,113.)*")
NEW = ("**p10 is $0 in every slice.** *(Addendum 10 claimed the dispersion overlay "
       "lifts p10 to $5,113. Addendum 11 withdraws that: the overlay does not "
       "survive the engine, and p10 is $0 in every slice.)*")

ADD = """
---

## Addendum 11 - the dispersion overlay does not survive the engine (2026-12-13)

The 57.39% / 1.368 / -31.00% / 90.1% dispersion headline is withdrawn. It was
produced by multiplying the realised 2.50x return series by a per-day gross
multiplier. That is invalid here, and not for the reason first assumed.

`tools/loop/disp_engine2.py` (55s, writes `results/disp_engine2.json`) runs the
identical signal through `EH.engine(..., expo=...)` and reproduces the series
result exactly, so the signal and the multiplier are not in question:

| variant | CAGR | Sharpe | maxDD | h1 | h2 | surv | boot med |
|---|---|---|---|---|---|---|---|
| engine baseline | 51.25% | 1.233 | -39.15% | 60.52%/1.406 | 42.51%/1.068 | 81.8% | $1,206,216 |
| series overlay f=0.00 | 57.39% | 1.368 | -31.00% | 60.65%/1.435 | 54.19%/1.302 | 90.1% | $1,944,218 |
| series overlay f=0.25 | 56.00% | 1.343 | -29.42% | 60.74%/1.435 | 51.40%/1.252 | 88.6% | $1,752,118 |
| series overlay f=0.50 | 54.51% | 1.311 | -32.79% | 60.75%/1.430 | 48.52%/1.196 | 86.6% | $1,583,841 |
| engine f=0.00 | 38.98% | 1.043 | -33.40% | 43.97%/1.146 | 34.16%/0.943 | 65.3% | $318,260 |
| engine f=0.25 | 49.31% | 1.222 | -34.82% | 58.16%/1.396 | 40.95%/1.056 | 80.4% | $1,029,143 |
| engine f=0.50 | 50.04% | 1.230 | -35.66% | 59.02%/1.405 | 41.57%/1.064 | 80.8% | $1,095,291 |

Trigger rate 8.7% of days.

**The gap is not turnover cost.** `tools/loop/disp_cost.py` (20s) re-runs the
engine overlay with `V8.COST_BPS = 0`: 40.56% / 1.072 / -32.98%. Zero cost
recovers 1.58pp of the 18.41pp gap. The remaining 16.8pp is feedback -
`target_vol=0.99` scales gross off the realised equity path, so changing the path
changes the book. A return-series multiplier assumes gross is exogenous. It is
not. **No cheaper implementation recovers this edge.**

**What survives.** Partial de-grossing at f=0.50 is close to free: 50.04% / 1.230
/ -35.66% against 51.25% / 1.233 / -39.15%. It costs 1.21pp CAGR and 0.003
Sharpe and buys 3.49pp of maxDD. That is a fair trade for a drawdown-averse
mandate, and it is the only version of this rule worth keeping. It does not fix
the h1->h2 decay (h2 Sharpe 1.064 vs baseline 1.068).

**Standing numbers.** Best config remains 2.50x triple_10_30_60 with no overlay:
51.25% / 1.233 / -39.15% / 81.8% survival. At 5% financing the honest headline is
35.94% / 1.117 / -32.40% / 60.7%.

**Durable rule.** Any overlay that changes gross must be validated through
`EH.engine(..., expo=...)`. Multiplying a realised return series is only valid
when the multiplier is exogenous to the equity path - which, with vol targeting
on, it never is.
"""

MARK = "## Addendum 11 - the dispersion overlay"

for path in ("results/FINAL.md", "results/HANDOFF_CHATGPT_2.md", "results/REPORT.md"):
    txt = io.open(path, encoding="utf-8").read()
    n = txt.count(OLD)
    if n:
        txt = txt.replace(OLD, NEW)
    if MARK not in txt:
        txt = txt.rstrip("\n") + "\n" + ADD
    io.open(path, "w", encoding="utf-8", newline="\n").write(txt)
    print("%-32s note_replaced=%d lines=%d" % (path, n, txt.count("\n") + 1))
