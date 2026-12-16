# UI Revamp Spec — v5 "Bento Desk"

Supersedes v4 (archived at `docs/ui-revamp-spec-v4.md`). Reference implementation:
`tmp/ui_revamp/mockup/v5-desk.html` (self-contained, 34.5 KB, verified in Playwright).

v1–v4 were rejected for being a SaaS panel, a ledger, and an editorial wireframe. v5 is
the first pass that reads as a **product**: high-contrast monochrome, card-based, bento
micro-details, Mercury-grade breathing room. This document is the build contract.

---

## 1. Design thesis

| Axis | Decision |
|---|---|
| Palette | Monochrome. Ink on white. Colour appears **only** where it carries meaning (P&L, regime, risk). |
| Type | Inter only. No serif, no mono. Numbers are tabular everywhere. |
| Density | Generous. 24px page padding, 20px gutters, 20–24px card padding. Whitespace is the design. |
| Structure | 12-column grid, `max-width: 1400px`. Cards are the only container. No nested panels. |
| Chrome | One 64px icon rail (hover-expand), one 60px top bar. Nothing else fixed. |
| Motion | 150ms ease. Rail expand, hover lift, pulse. No page transitions beyond the existing `@view-transition`. |
| Contrast | Ink `#101011` on `#FFFFFF` = 18.9:1. Secondary text `#63636A` = 5.9:1. Both clear AA. |

**The rule that makes it feel expensive:** every card has exactly one job, one primary
number, and one line of context. If a card needs a second number of equal weight, it is
two cards.

---

## 2. Tokens

Ship as CSS custom properties in `trading/static/trading/css/app.css`. Names are new;
the old `--liquid-glass-*` set is deleted in Phase 6.

```css
:root{
  /* surface */
  --canvas:#F6F6F7; --surface:#FFFFFF; --surface-2:#F2F2F4;
  /* ink */
  --ink:#101011; --ink-2:#63636A; --ink-3:#9A9AA3; --body:#3F3F46;
  /* line */
  --line:#E8E8EB; --line-hover:#D4D4DA;
  /* semantic — meaning only */
  --pos:#16A34A; --pos-bg:#ECFDF3;
  --neg:#DC2626; --neg-bg:#FEF2F2;
  --warn:#B45309; --warn-bg:#FFFBEB; --warn-line:#FDE68A;
  /* geometry */
  --r-lg:16px; --r-md:12px; --r-sm:8px;
  --shadow:0 1px 2px rgba(16,16,17,.03);
  --ease:150ms ease;
  /* layout */
  --rail:64px; --rail-open:220px; --topbar:60px; --page-max:1400px;
}
```

Rules:
- `font-variant-numeric: tabular-nums` on `body`, not per-element.
- Zero `!important`. Zero inline `style=` except computed widths (progress bars, sparkline
  geometry) which are set from JS.
- No `backdrop-filter`, no `liquid-glass`, no gradients except the 1px sparkline fill.
- Colour is never the only signal: every pos/neg value carries a `+`/`−` sign and an arrow.

---

## 3. Shell

### 3.1 Icon rail (left, fixed)

- 64px collapsed, 220px on hover after a **150ms intent delay** (not instant — instant
  expand makes the rail feel twitchy when the cursor crosses it).
- Hover-expand is an **overlay**: it does not push the grid. Content never reflows.
- A pin button at the rail foot locks it at 220px. Pin state persists in `localStorage`
  under `rail.pinned`.
- Items: icon 20px + label. Collapsed shows icon only, with a native `title` tooltip.
- Active item: `--surface` background, `--ink` icon, 2px left ink bar.

### 3.2 Top bar (60px, sticky)

Left: page title (17px/600) + a `Paper · v10.1` tag (11px, `--surface-2`, `--r-sm`).
Right, in order:
1. **Observation-window pill** — `Session 3 of 5` + a 40px mini progress bar. This is the
   `confirm_sessions` counter; it is the single most-asked question ("why hasn't it
   switched yet").
2. **Status pill** — `● Running` with a 2s pulse on the dot. Green when the last sync is
   < 15 min old, amber 15–60 min, red > 60 min or error.
3. **Sync** — ghost button.
4. **Run Cycle** — solid ink button, white text. The only solid button above the fold.

### 3.3 Grid

```css
.page{max-width:var(--page-max);margin:0 auto;padding:24px;
      display:grid;grid-template-columns:repeat(12,1fr);gap:20px}
```

Rows (desktop ≥1200px):

| Row | Span | Card |
|---|---|---|
| 1 | 8 | Equity |
| 1 | 4 | Risk 2×2 |
| 2 | 12 | Regime |
| 3 | 7 | Positions |
| 3 | 5 | Why / Activity (stacked) |
| 4 | 12 | Status strip (not a card — a 1px-top footer line) |

Breakpoints: `≤1199px` → 6-col grid, equity 6 / risk 6 / regime 6 / positions 6 / why 6.
`≤767px` → 1-col, everything spans 12, rail collapses to a bottom tab bar.

---

## 4. Cards

Anatomy, in order, always:

1. **Micro-label** — 11px/500, `.06em` uppercase, `--ink-3`. One to three words.
2. **Hero value** — 42px/600, `-.03em`, `--ink`. One per card.
3. **Context line** — 13px, `--ink-2`. Always a *comparison*, never a bare number.
4. **Body** — chart, list, or nothing.

Card chrome: `background:var(--surface)`, `1px solid var(--line)`, `--r-lg`,
`--shadow`, `padding:20px 24px`. Hover raises the border to `--line-hover` only — no
lift, no scale. The card is not a button.

### 4.1 Equity card (span 8)

- Micro-label `Equity`.
- Hero `$104,382.19` (42px).
- Context: `+$6,382.19 · +6.4% since 2026-11-13` with the delta in `--pos`.
- Body: 28-session sparkline, 1.5px ink stroke, 8% ink fill, no axes, no gridlines.
  Crosshair on hover → tooltip with date + value. Built with inline SVG, not uPlot.
- Right side: three stacked micro-stats — `Cash`, `Gross`, `Day P&L` — each 11px label
  over 15px value.

### 4.2 Risk card (span 4, 2×2 inner grid)

Four tiles, each: 11px label, 23px value, 11px context.

| Tile | Value | Context |
|---|---|---|
| Max drawdown | `−25.9%` | `worst close-to-close, 2021` |
| Volatility | `32.5%` | `vs 20% target` |
| Exposure | `1.49×` | `of 3.50× cap` |
| Positions | `4` | `of 4 slots` |

The `of 3.50× cap` phrasing is load-bearing: the book averages 1.49× gross, it is not a
3.5× book. Never print `3.5×` as the exposure.

### 4.3 Regime card (span 12)

The most important card and the only one with a state machine.

- Left: current regime name (28px/600) + `entered 2026-12-09 · 3 sessions`.
- Centre: **5-state switcher** — `RISK_OFF · DIP · CALM · ELEVATED · CHOPPY` as a
  segmented control. Active segment is ink-filled. Inactive segments are `--surface-2`.
  This is a *display*, not a control: clicking does nothing. It exists so the user can see
  where the book sits in the space of possible states.
- Below: **distance track** — a horizontal bar showing `SPY` vs `SMA200` as a percentage
  gap, with the `1.25%` re-entry buffer marked as a tick. Label: `SPY 2.1% above SMA200 ·
  re-entry needs 1.25%`.
- Right: **28-session strip** — 28 squares, 8px, `--r-sm`, green for up sessions, red for
  down. Hover any square → tooltip `2026-11-24 · +1.2%`. The strip and the equity
  sparkline are driven by the **same array** so they cannot disagree.
- Bottom: **triggers** — two lines, each `condition · distance-to-trigger · time-to-next-
  evaluation`. Example: `Switch to RISK_OFF if SPY closes below SMA200 · 2.1% away ·
  next check 16:05 ET`.

### 4.4 Positions card (span 7)

A table, not cards. Columns: `Symbol · Weight · Entry · P&L · Action`.

- Symbol: 15px/600 + a 11px `3× daily reset` sub-label for leveraged funds.
- Weight: `34.2%` + a 3px horizontal bar (max 100%).
- P&L: signed, coloured, tabular.
- Action: ghost `Sell` button, 28px tall. Opens the confirm modal (§6.2).

Row height 56px, 1px `--line` separators, no zebra. Empty state: `No open positions ·
the book is in cash · next evaluation 16:05 ET`.

### 4.5 Why card (span 5, top)

Title `Why Holding Is The Decision` — kept verbatim from the current app; it is the one
piece of copy that survived four rejections.

Body: 3–4 numbered reasons, each one sentence, 13px `--body`, 1.6 line-height. Each
reason ends with the number that supports it.

### 4.6 Activity card (span 5, bottom)

Last 5 events. Each: 11px timestamp (`--ink-3`), 13px description, optional 11px tag.
Newest first. No pagination — a `View all` ghost link to Signals.

### 4.7 Status strip (footer)

Not a card. 1px `--line` top border, 12px `--ink-3`, single line:
`Last sync 14:32 ET · 4 positions · gross 1.49× · paper account · v10.1`

---

## 5. Copy rules (binding)

These survived every rejection. Violating one is a bug.

1. **Never state an absence.** Not "No signals" — `No signal since 2026-12-09 · next
   evaluation 16:05 ET`.
2. **Every idle state carries three things:** the condition, the distance to the trigger,
   and the time to the next evaluation.
3. **Every number gets a comparison.** `−25.9%` alone is banned; `−25.9% worst
   close-to-close, 2021` is required.
4. **Risk shares a sentence with the position.** A position row never shows P&L without
   its weight; the risk card never shows drawdown without the window.
5. **No hedging adverbs.** No "may", "might", "potentially", "could". The book either does
   something or it does not.
6. **Banned strings** (test-enforced): `of 25 slots used`, `Momentum Ranking`,
   `Market Cap`, `Systematic Baseline`, `Bull Trend`, `12-1M`, `68.5%`.
7. **Leverage is inside the fund.** Never imply margin. The TQQQ/QLD `3× daily reset`
   notice stays on every leveraged row.

---

## 6. Interaction

### 6.1 Run Cycle

Solid ink button. On click: button → `Running…` with a 12px spinner, disabled, and the
status pill goes amber. On completion: toast (§6.3), status pill returns, equity card
values update in place (no reload). On error: toast with the error text, status pill red.

### 6.2 Sell — execute-only

There is exactly **one** sell path. The Quick Trade drawer is BUY-only; the `SELL` radio
is removed.

Confirm modal copy, verbatim:

> **Market SELL 120 TQQQ.**
> Fills at the next available price. This does not wait for a better price and cannot be
> cancelled once filled.

Buttons: `Cancel` (ghost) / `Sell 120 TQQQ` (solid `--neg`). No price field, no order-type
field, no quantity field. Full position only.

Rationale, measured: every causal sell-timing rule tested (take-profit, stop-loss,
trailing stop, random day) underperformed selling on the deadline. A sell button should
execute, nothing else.

### 6.3 Toasts

One container, `#appToastContainer`, `role="alert"`, `aria-live="assertive"`. Bottom-right,
`--surface`, `--r-md`, `--shadow`, 4s auto-dismiss, max 3 stacked. Types: success (ink
left bar), error (`--neg` left bar), info (`--ink-3` left bar).

### 6.4 Modals

Native `<dialog>` where possible; `bootstrap.Modal.getOrCreateInstance` is retained only
for `#manualTradeModal` and `#addStockModal` until Phase 6 removes Bootstrap. Backdrop
`rgba(16,16,17,.32)`, no blur.

---

## 7. Charts

- **Sparklines:** inline SVG, generated server-side or in JS from the same array as the
  session strip. 1.5px stroke, 8% fill, no axes.
- **uPlot 1.6.32** for the Review and Regime pages only (multi-series, crosshair, zoom).
  Loaded as an ES module, lazily, on those two routes.
- Chart.js is removed in Phase 6. No chart library ships on the Desk route.

---

## 8. Accessibility

- Contrast: body text ≥ 4.5:1, large text ≥ 3:1. Verified for `--ink`, `--ink-2`,
  `--body` on `--surface` and `--canvas`.
- Focus: 2px `--ink` outline, 2px offset, on every interactive element. Never
  `outline:none` without a replacement.
- The rail is a `<nav>` with `aria-label="Primary"`. The pin button is
  `aria-pressed`.
- The regime switcher is `role="tablist"` with `aria-selected`; it is display-only, so
  each tab is `aria-disabled="true"` and not focusable.
- The 28-square strip is a `<ul>` with `aria-label` per square; the tooltip is
  supplementary, not the only source.
- `prefers-reduced-motion: reduce` kills the pulse, the rail transition, and the hover
  border transition.

---

## 9. Information architecture

Nav, 6 items:

| Label | Route | Replaces |
|---|---|---|
| Desk | `dashboard` | `dashboard` + 4 aliases |
| Positions | `portfolio_detail` | `portfolio_detail`, `personal_portfolio` |
| Signals | `trading_signals` | `trading_signals` |
| Review | new | — |
| Regime | new | `how_it_works*` (Math), `simulator` (Simulator) |
| Settings | new | `portfolio_list` (Portfolios) |

Retired behind `?legacy=1`: `universe`, `momentum_scores`, and 8 sub-routes.
`views.api_risk_status` is defined but unrouted — either route it or delete it in Phase 5.

---

## 10. Build order

Seven phases, each independently revertable. The 69-test contract
(`tmp/ui_revamp/ui_test_contracts.md`) must stay green after every phase.

| Phase | Work | Gate |
|---|---|---|
| 0 | Token layer + new `app.css` behind `?v=2` | 69/69 green, `app.css` < 18 KB, 0 `!important` |
| 1 | `base.html` 4→9 blocks, status spine, one toast + one confirm | 69/69 green |
| 2 | Desk | visual diff vs `v5-desk.html` |
| 3 | Positions + Signals | sell path single, XSS gate green |
| 4 | Review + Regime (uPlot) | no Chart.js on these routes |
| 5 | Settings 5 tabs + legacy gate | retired routes 404 without `?legacy=1` |
| 6 | Delete Bootstrap, Bootstrap Icons, Chart.js, `--liquid-glass-*`, inline CSS | 69/69 green, bundle size down |

### Contract that must not break

- `trading/static/trading/css/app.css` stays at that path, serves 200 `text/css` via
  WhiteNoise.
- `portfolio_detail.html` and `trading_signals.html` literally contain `var(--card-bg)`,
  `var(--card-border)`, `var(--card-shadow)`; never `liquid-glass` / `backdrop-filter`.
- `dashboard.html` keeps `flex-wrap: wrap`, `@media (max-width: 575.98px)`,
  `.exec-actions { width: 100%; }`, `timezone:"America/New_York"`,
  `data.last_synced_at || 'Never synced'`.
- `base.html` must not contain `Alpaca`, `trading:momentum_scores`, `Trend Strength`.
- XSS: every `${...}` in an `innerHTML` sink starts with `escapeHtml(`; every `{{ }}` in
  an inline `on*=` contains `escapejs`.
- Load-bearing ids: `brokerSyncTimestamp`, `appToastContainer`, `manualTradeModal`,
  `addStockModal`, `openManualTradeModal()`, `openAddStockModal()`, `dismissSignal`,
  `/signal/${sigId}/unpend/`, `bootstrap.Modal.getOrCreateInstance`.
- `app.css` keeps `@view-transition { navigation: auto; }`.

---

## 11. What v5 deliberately does not do

- No dark mode. Monochrome light is the identity; a dark variant would need its own
  contrast audit and is not in scope.
- No custom fonts beyond Inter. JetBrains Mono is loaded only for the Regime math page.
- No animation library. 150ms CSS transitions only.
- No component framework. Vanilla ES modules, one file per page.
- No new API endpoints in Phases 0–4. The Desk reads what `dashboard` already provides.
