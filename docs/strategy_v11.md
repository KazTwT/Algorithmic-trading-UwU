# Strategy V11 — breadth with a hard downside envelope

**Status:** implemented and tested, **not live**, **not yet paper-eligible**.
The real-data walk-forward in [strategy_v11_backtest.md](strategy_v11_backtest.md)
shows V11 beating V10.1 on out-of-sample Sharpe and drawdown but *not* on CAGR,
so the promotion gate is closed. V10.1 remains the only live strategy.

V11 is a new versioned engine in `trading/services/strategy_v11.py` with its own
simulator in `trading/services/historical_simulator.py`. It does not import,
edit, dispatch through, or relax any V10.1 invariant. V10.1 stays on its
RTH-close signal, SMA200 + 1.25 % re-entry buffer, 20-day volatility ladder,
session-N close → N+1 open execution and cash-only $0-margin book.

Because the existing live-settings invariant test locks
`SystemSettings.STRATEGY_CHOICES` to V10.1, V11's separate settings choice lives
in `DEFAULT_V11_CONFIG` / `V11SimConfig` and is selected by constructing the V11
host. Wiring it into the live model would require an explicit later migration
and is intentionally out of scope for this research track.

---

## 1. What V11 recovers from V6

The retired V6 engine in `4f9e843^:trading/services/strategy_v6.py` ranked
S&P 500 names on trend, momentum and quality, held 15–35 positions, sized by
volatility and half-Kelly, pyramided winners and used wide ATR stops. V11 keeps
that alpha shape but puts every exposure decision behind a validator.

| V6 capability | V11 implementation |
|---|---|
| Multi-factor rank | `score_candidates`: trend 40 %, momentum 40 %, quality 20 % |
| 10–25 positions | `min_positions 10`, `target_positions 15`, `max_positions 25` |
| Sector caps | every sector ≤ 25 % of equity, validated after sizing |
| Volatility-targeted sizing | 16 % annual target, inverse-vol weights, 22 % hard vol budget |
| Half-Kelly | per-name cap `0.5 × expected / vol²`, hard-capped at 12 % |
| Winner pyramiding | +25 % of the current position at +10 %, again at +20 % |
| ATR stops | 3 × ATR(14), trailing 18 %, hard 15 % entry loss |

## 2. Ranking maths

For each point-in-time candidate `i`:

```
trend_i     = clip(0.65·clip((close/sma200 − 1)/0.15)
                 + 0.35·clip((sma50/sma200 − 1)/0.05), −1, 1)
momentum_i  = clip((0.10·r21 + 0.25·r63 + 0.35·r126 + 0.30·r252)/0.30, −1, 1)
quality_i   = 0.30·clip(roe/0.20)
            + 0.20·clip(2/(1+debt/equity) − 1)
            + 0.20·clip(2·(margin_stability − 0.5))
            + 0.15·(1 if positive_earnings else −1)
            + 0.15·clip((0.35 − vol63)/0.25)
composite_i = 0.40·trend_i + 0.40·momentum_i + 0.20·quality_i
```

Ordering is `composite` descending, then `momentum` descending, then **ticker
ascending**. The final key is total, so identical inputs always produce the same
ranking regardless of input order or Python hash state. Only names with price
≥ $1, dollar volume ≥ $1m, positive 63-day volatility and enough history enter
the ranking.

The selections are the top `target_positions` names (15 by default), never more
than 25. If fewer than 10 names pass the filters the book still trades what is
available but the decision carries `below_min_positions`; it never invents names
or relaxes liquidity/quality filters.

## 3. Sizing and the risk envelope

### 3.1 Volatility target

Raw weights are inverse volatility:

```
raw_i = (1/σ_i) / Σ_j(1/σ_j)
```

The portfolio volatility estimate uses the diagonal plus a constant
correlation proxy `ρ = 0.35`:

```
σ_p² = Σ_i Σ_j raw_i·raw_j·ρ·σ_i·σ_j + Σ_i raw_i²·σ_i²·(1−ρ)
```

The book is then scaled toward the budget

```
vol_budget = min(vol_cap, vol_target · min(1, gross_target / max_gross))
scale      = min(gross_target, vol_budget / σ_p)
w_i        = min(raw_i·scale, kelly_cap_i, max_position_weight)
```

with `vol_target = 0.16`, `vol_cap = 0.22`, `max_position_weight = 0.12`.

### 3.2 Half-Kelly cap

```
expected_i = max(0.02, 0.05 + 0.10·momentum_i)
kelly_i    = kelly_fraction · expected_i / σ_i²
kelly_cap_i= min(max_position_weight, kelly_cap, max(0, kelly_i))
```

`kelly_fraction = 0.50`, `kelly_cap = 0.12`. A high-volatility name therefore
gets a smaller cap than a low-volatility name with the same score.

### 3.3 Hard limits

| Limit | Default | Guard |
|---|---|---|
| Gross exposure | **1.25×** | `effective_max_gross`, `validate_margin`, `validate_targets` |
| Margin only | **0.25×** over 1.0 | `validate_margin` rejects gross > 1.25 |
| Cash-only mode | `cash_only=True` | rejects any gross > 1.0 and any margin request |
| Volatility target/cap | 16 % / 22 % | sizing budget; never a lever to exceed gross cap |
| Per-name weight | 12 % | `validate_targets` raises on breach |
| Sector weight | 25 % | `apply_sector_caps` trims; `validate_targets` raises on a manually supplied breach |

**Breaches are rejected, not clamped.** If a caller asks for 1.30× in
`size_positions` or `validate_targets`, the call raises `RiskLimitError`. The
sizing routine never constructs an over-limit book; the validator exists so an
external caller cannot slip one past it.

### 3.4 Drawdown circuit breaker

The high-water baseline is persisted in `V11State.breaker_baseline` and can be
serialised with `to_dict()` / `from_dict()`.

```
drawdown = max(0, (baseline − equity) / baseline)
baseline = max(baseline, equity)          # on a new high
trip     = drawdown ≥ 12 %                # de-risk
halt     = drawdown ≥ 20 %                # (also halts entries)
release  = drawdown ≤ 5 %                 # equity recovery
```

- **Missing baseline:** the first observed equity becomes the baseline; no trip.
- **Trip:** gross multiplier drops to 0.50 and new names are blocked. Existing
  names may remain at the reduced size.
- **Recovery:** when equity recovers to within 5 % of the persisted high-water
  mark, the breaker releases. A new high also resets it.
- **Cool-off review:** if a fully-cashed book cannot recover (equity cannot rise
  while in cash), a 63-session review resets the baseline to the then-current
  equity and releases the halt. The reset is logged as
  `breaker_review_reset`; without it a stopped-out book could deadlock forever.

### 3.5 Regime brake

The market shield is the 200-day trend on SPY, evaluated on the session close:

| SPY close vs SMA200 | Gross multiplier |
|---|---:|
| ≥ SMA200 | 1.00 |
| 0 to −2 % | 0.75 |
| −2 % to −5 % | 0.50 |
| −5 % to −10 % | 0.25 |
| below −10 % | 0.25 (floor, not cash) |
| vol20 ≥ 55 % | 0.00 (**extreme** branch) |
| ≤ −20 % below SMA200 | 0.00 (**extreme** branch) |

So an ordinary trend break steps the book down through 75 / 50 / 25 %; it does
not jump to 100 % cash. Only the explicit extreme-risk branch (panic volatility
or a crash far below the 200-day) can zero the book.

### 3.6 Correlation / concentration cap

V11 has no short book, so the concentration risk is a long-only bet on one
sector. The 25 % sector cap is the correlation proxy; a single sector can never
carry more than a quarter of equity. The ranking also spreads across sectors
because the top-15 selection is applied before the cap and the cap trims any
sector that would exceed it.

## 4. Position lifecycle

For every position with entry `P0`, current `P`, peak `H`, ATR `A`:

```
hard_stop     = P0 − 3.0·A
trailing_stop = H·(1 − 0.18)
max_loss      = P0·(1 − 0.15)
stop          = max(hard_stop, trailing_stop, max_loss)
```

`P ≤ stop` exits at the next open. The reason is tagged `atr_stop`,
`trailing_stop` or `max_loss`.

Winner pyramiding adds 25 % of the current position at +10 % and another 25 % at
+20 %, always re-validated against the 12 % per-name, 25 % sector and 1.25×
gross caps.

## 5. Execution, costs and backtest discipline

The simulator in `historical_simulator.py` is event driven:

1. mark positions at session `N`'s open;
2. execute the decision produced at session `N−1`'s close at that open;
3. accrue margin interest on any debit cash and borrow fee on any short
   notional (V11 is long-only, so borrow is zero in practice);
4. mark at session `N`'s close;
5. evaluate stops and produce the decision for `N+1`.

The same `CostModel` as V10.1 charges commission, SEC/TAF fees, half-spread,
square-root market impact, margin interest and borrowing. The simulator asserts
that realised gross never exceeds the hard cap. It does not read the execution
session's own volume for the volume cap; it uses the prior session's volume.

Data handling:

- **No lookahead:** a frame uses only bars at or before the decision session.
- **No survivorship bias:** `Membership(start, end)` controls the point-in-time
  universe. A delisted name disappears on its end date even if its bars remain
  in the snapshot.
- **Corporate actions:** `adjust_bars_for_corporate_actions` adjusts all prices
  *before* the ex-date by the split ratio or dividend factor, so a 2:1 split is
  not a fake −50 % day.
- **Determinism:** the real snapshot is deterministic; every run in the report
  is reproducible from the same `data/yahoo` CSVs, start and end dates. The
  seeded `build_synthetic_snapshot(seed=11)` remains for mechanical unit tests.

## 6. Walk-forward and promotion gate

The canonical split is 2010-01-04 → 2018-12-31 in-sample and
2019-01-01 → 2026-12-02 out-of-sample. V11 is eligible for paper only if, on the
same capital and date range:

```
V11 CAGR  > V10.1 CAGR
V11 Sharpe > V10.1 Sharpe
V11 max drawdown ≤ 30 %
```

`head_to_head()` implements exactly those three conditions and returns the
reasons for failure. The result is a data object, not a boolean hidden in a
report.

The real-data walk-forward does **not** pass the out-of-sample leg: V11 has the
better Sharpe (0.86 vs 0.82) and drawdown (17.4 % vs 39.6 %) but a lower CAGR
(8.59 % vs 29.48 %). V11 therefore remains in research, not paper trading.

## 7. Paper A/B protocol

The paper A/B cannot start until the promotion gate passes on the real
point-in-time snapshot. When it does:

1. run V11 and V10.1 in separate paper ledgers on the same starting capital;
2. log every decision, fill, cost, gross, breaker state and baseline at the
   session close;
3. require at least **20 sessions** before any live consideration;
4. compare daily and cumulative equity, CAGR, Sharpe, Sortino, max drawdown,
   turnover, hit rate and average hold;
5. publish the known-issues list below with the A/B result.

### Known issues (as of this build)

- **Real-data report, closed gate.** The report now uses the Yahoo ETF snapshot
  in `data/yahoo` (17 tickers, 2010-01-04 → 2026-12-02). V11 still fails the
  out-of-sample CAGR leg against V10.1, so the promotion gate is closed.
- **No live wiring.** V11 is not in `SystemSettings.STRATEGY_CHOICES`; the
  existing live-settings invariant test intentionally keeps that list at V10.1.
  Enabling V11 requires a separate migration and a new live host.
- **Correlation is a proxy.** The 0.35 correlation assumption and the 25 %
  sector cap control concentration but do not estimate a full covariance
  matrix.
- **Cool-off reset.** The 63-session breaker review rebases the high-water mark
  after a stuck halt. That is a deliberate recovery valve, not an alpha signal;
  it gives back some drawdown memory in exchange for avoiding a permanent cash
  lock.
- **Long-only.** No short book, so the borrow-cost line is always zero. If a
  future version adds shorts, the cost model and borrow accrual are already
  present but need tests for covering.
- **Paper margin.** Margin is modelled with the shared 7.5 % annual rate; the
  cash-only mode must be selected for any environment that cannot borrow.

## 8. Reproduction

```bash
python manage.py test trading.tests.test_strategy_v10 trading.tests.test_strategy_v11 -v 1
python - <<'PY'
from datetime import date
from decimal import Decimal
from trading.services.historical_simulator import (
    V11_REAL_TICKERS, feed_from_snapshot, load_yahoo_snapshot,
    V11SimConfig, run_walk_forward,
)
start, end, split = date(2010, 1, 4), date(2026, 12, 2), date(2019, 1, 1)
snapshot = load_yahoo_snapshot("data/yahoo", tickers=V11_REAL_TICKERS)
feed = feed_from_snapshot(snapshot)
result = run_walk_forward(
    feed, split,
    V11SimConfig(initial_capital=Decimal("250000"), start=start, end=end,
                 strategy_config=feed.config),
    start=start, end=end,
)
print(result.to_dict())
PY
```
