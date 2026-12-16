# UI/UX Revamp — Plan

**Status:** plan only. Nothing in `trading/` has been touched.
**Scope:** full visual + structural replacement of the Django UI. Not a reskin.
**Inputs:** `tmp/ui_revamp/ia_flows.md`, `ui_inventory.md`, `ui_test_contracts.md`, plus scraped design tokens (sources in §2.1).

---

## 1. What is actually wrong today

Measured, not felt:

| # | Problem | Evidence |
|---|---|---|
| 1 | `app.css` is five redesigns stacked | 57 KB, hundreds of `!important`, same selector declared 2–4×, dead `--liquid-glass-*` aliases |
| 2 | Templates re-implement the design system | ~1,900 lines of CSS inside templates, 320 inline `style` attrs, 4 near-identical copies of `.telemetry-card` / `.clean-table` / `.apple-card` |
| 3 | `base.html` exposes only 4 blocks | `title`, `extra_css`, `content`, `extra_js` → all 14 screens hand-roll headers, action bars, modals (10 copy-pasted modals, 6 heading treatments) |
| 4 | Dark mode is not tokenised | 142 `[data-bs-theme="dark"]` selectors hardcode hex in templates; `app.css` needs `!important` to patch `text-dark` / `bg-white` |
| 5 | Three notification systems | Bootstrap toast + `.trade-popup` stack + Django messages, plus 15 `alert()`/`confirm()` and ~50 hand-written `fetch()` calls |
| 6 | Chart.js loaded twice | ~200 KB duplicated, default styling, no theme integration |
| 7 | Five URLs render one view | `''`, `dashboard/`, `portfolio/`, `home/`, `desk/` → four entry points look unselected |
| 8 | `settings` is five screens in a trenchcoat | engine, risk, broker, portfolio CRUD, log console in one 68 KB template |
| 9 | The fold is a wall of KPI cards | 4 cards + Quick Trade + 28-day grid + a "V10.1 Rotation" card that duplicates the regime block |
| 10 | The strategy is invisible | The product *is* a 5-stop regime ladder; the UI shows it as one small badge in a right-hand column |

---

## 2. The new design language — "INSTRUMENT"

### 2.0 The idea in one line

> The app is a **measuring instrument**, not a website. Hairlines, not shadows. Numbers are the content. Colour means state and nothing else.

Three consequences that drive every decision below:

1. **No accent colour.** The primary action is white-on-dark (or ink-on-white). Colour is reserved *entirely* for state: gain, loss, warning, info. Nothing competes with a red pill.
2. **No elevation.** Panels are separated by 1 px hairlines on a flat surface ladder. Shadows exist only on overlays (modal, popover, command palette).
3. **The strategy is the signature component.** The 5-stop regime ladder is rendered as a persistent rail, not a badge.

### 2.1 Where the tokens come from (scraped, not invented)

| Source | What was taken |
|---|---|
| **GitHub Primer** `@primer/primitives@9` dark theme CSS (fetched from jsDelivr) | Semantic pair `#3FB950` / `#F85149`, warning `#D29922`, muted text `#9198A1`, hairline `#2A313C`, page `#0D1117` |
| **Radix Colors** `gray-dark.css` v3 (fetched) | The 12-step scale *semantics*: 1–2 backgrounds, 3–5 component bg, 6–8 borders, 9–10 solid, 11–12 text. Our ladder is a 4-step compression of it |
| **Vercel Geist** colour docs (fetched) | The role split: 1–3 component backgrounds, 4–6 borders, 7–8 high-contrast, 9–10 text. Also "draw each border once" and "keep shadows translucent" |
| **shadcn/ui** theming docs (fetched) | The `surface` / `surface-foreground` pairing convention and a single `--radius` with derived scale |
| **TradingView Lightweight Charts** npm registry | v5.4.0, Apache-2.0 — evaluated, rejected (§5) |
| **uPlot** npm registry | v1.6.32, MIT, 545 KB unpacked / ~15 KB gzip — **chosen** |

### 2.2 Surface ladder

Four steps, both modes. Nothing else is allowed to be a background.

| Token | Dark (default) | Light ("blueprint") | Use |
|---|---|---|---|
| `--bg-0` | `#0A0B0D` | `#FFFFFF` | page void |
| `--bg-1` | `#101215` | `#F7F8F9` | panel |
| `--bg-2` | `#16191D` | `#EFF1F3` | row hover, raised |
| `--bg-3` | `#1D2126` | `#E6E9EC` | active, input |
| `--line-1` | `#23272D` | `#E1E4E8` | hairline |
| `--line-2` | `#2E343B` | `#C9CED5` | strong hairline, focus |
| `--fg-1` | `#E6E8EB` | `#0B0C0E` | primary text |
| `--fg-2` | `#9AA1AA` | `#4A5158` | secondary |
| `--fg-3` | `#6B727C` | `#767D86` | labels, meta |

### 2.3 State colours (the only colour in the product)

| Token | Dark | Light | Meaning |
|---|---|---|---|
| `--pos` | `#3FB950` | `#1A7F37` | gain, IN SYNC, armed |
| `--neg` | `#F85149` | `#CF222E` | loss, DRIFT, kill switch |
| `--warn` | `#D29922` | `#9A6700` | PENDING, stale data |
| `--info` | `#4D9EFF` | `#0969DA` | neutral links, info |

Every state is **also** encoded by a glyph and a word — `✓ IN SYNC`, `→ PENDING`, `! DRIFT`, `… DATA PENDING`. Colour is never the only channel (WCAG 1.4.1).

### 2.4 Typography

| Role | Family | Size / weight | Notes |
|---|---|---|---|
| UI | **Inter** | 13 / 400 | body, tables, prose |
| Label | Inter | 10 / 600 | uppercase, `letter-spacing: .08em`, `--fg-3` |
| Section | Inter | 15 / 600 | panel titles |
| **Hero number** | **JetBrains Mono** | 44 / 500 | `font-variant-numeric: tabular-nums` |
| Tickers, IDs, log | JetBrains Mono | 12 / 500 | |
| Table numbers | Inter | 13 / 400 | `tabular-nums`, right-aligned |

Two families, both on Google Fonts, both self-hostable. No icon font — inline SVG only (Bootstrap Icons is 100 KB for ~12 glyphs actually used).

### 2.5 Geometry

- **Radius:** `0` on panels, tables, and the ladder. `2px` on inputs and buttons. `999px` on pills only. One `--radius: 2px` token, derived scale per shadcn convention.
- **Borders:** 1 px `--line-1`. Never a shadow on a panel.
- **Shadow:** overlays only — `0 16px 48px rgb(0 0 0 / .55)`.
- **Spacing:** 4 / 8 / 12 / 16 / 24 / 32 / 48. Nothing between.
- **Grid:** 12 col, 24 px gutter, max-width 1600 px. Sidebar 216 px, collapsed 56 px.
- **Density:** table row 32 px, panel padding 16 px, section gap 24 px.

### 2.6 Motion — deliberately almost none

| Effect | Spec | Why |
|---|---|---|
| Page transition | `@view-transition { navigation: auto }` | Already required by `test_navigation_prefetch`; free cross-fade |
| Hover / active | 120 ms `ease-out` on background + border only | |
| Value change | 200 ms colour flash on the changed number, then settle | Draws the eye to *what changed*, not to the page |
| Everything else | none | No entrance animations, no shimmer, no parallax |

`prefers-reduced-motion: reduce` disables all four.

---

## 3. Signature components

These are the five things that make it look like nothing else.

### 3.1 Status spine
A 3 px full-height bar pinned to the left edge of the viewport, colour = system health. Green = running and armed. Amber = degraded (stale bars, broker down). Red = halted (kill switch, breaker, dead daemon). Visible at any scroll position, on every screen. It is the answer to "am I ok?" in peripheral vision.

### 3.2 Regime ladder
The strategy, drawn.

```
RISK_OFF ── DIP ── CALM ── ELEVATED ── CHOPPY
  BIL      QLD    ▓TQQQ▓    QLD        QQQ
                   ▲ now
```

Five stops, each with its target ETF underneath. The active stop is a filled block in `--fg-1` with `--bg-0` text; the target ETF is the only coloured element. A hairline connects the stops. Hovering a stop shows the trigger condition (`vol20 0.34 > vol_high 0.32`). Clicking opens Regime.

This replaces the current "V10.1 Rotation" card, the regime badge, and the `how_it_works` page — one component, three jobs.

### 3.3 The one number
`$104,382.19` in 44 px JetBrains Mono, with `+$1,204.55 · +1.17%` beside it in `--pos`, and a 60 px sparkline of the last 30 sessions behind it at 12 % opacity. Replaces four KPI cards. Buying power moves to Positions, win rate moves to Review.

### 3.4 Sync badge
`✓ IN SYNC` / `→ PENDING` / `! DRIFT` / `… DATA PENDING`. Pill, 2 px radius, glyph + word + colour. The only place a human ever intervenes is when this is not green.

### 3.5 Decision strip
One sentence of prose and at most one button. Four states only (nothing pending / pending, armed / pending, manual / error). When there is nothing to do it says so in a calm, finished tone — that is the success state, not an empty state.

---

## 4. Screens — 6, down from 14

| # | Nav | URL name | Job |
|---|---|---|---|
| 1 | **Desk** | `trading:dashboard` | Am I ok, and does anything need a decision? |
| 2 | **Positions** | `trading:portfolio_detail` | What I hold, what it's worth, per-position exit |
| 3 | **Signals** | `trading:trading_signals` | The pending rotation queue |
| 4 | **Review** | `trading:review` *(new)* | Last period's trades and the reason for each |
| 5 | **Regime** | `trading:regime` *(new)* | The ladder, why, and the math |
| 6 | **Settings** | `trading:settings` | Engine · Risk · Broker · Portfolios · Diagnostics (tabs) |

**Merged:** `personal_portfolio` → Positions. `dashboard_direct` / `portfolio_direct` / `home` / `dashboard_alt` → Desk (301). `portfolio_list` → Settings ▸ Portfolios. `how_it_works*` → Regime ▸ Math. `simulator` → Regime ▸ Simulator.
**Retired from nav:** `universe`, `momentum_scores` and their 8 sub-routes — V10.1 has a four-ticker universe, so a 5,000-stock scanner is a lie in the interface. Reachable at `?legacy=1` with a banner.
**Orphan:** `views.api_risk_status` is defined but not routed. Route it and let the status spine poll it.

### Desk — above the fold at 1440×900

1. **Status bar** — `● RUNNING · last cycle 09:31 ET (4m) · Paper · Auto ARMED · QQQ bars to 2026-12-11`
2. **The one number** — equity + today's delta + unrealised
3. **Regime ladder** — with the sync badge on its right
4. **Decision strip** — one sentence, ≤1 button
5. **Positions** — compact, ≤4 rows, `[Sell]` per row

Below the fold: open orders (≤5) → activity stream (≤10) → 28-day grid → footer links.

**Removed from the fold:** the 4 KPI cards, Quick Trade, the 28-day grid, the duplicate rotation card, the `personal_portfolio` link.

---

## 5. Technical decisions

| Decision | Choice | Why |
|---|---|---|
| CSS framework | **Drop Bootstrap 5.3.3** | It is the reason for the `!important` layer and the `--bs-*` overrides. 232 KB for a grid and a modal |
| CSS architecture | One `tokens.css` + one `app.css`, BEM-ish, no `!important` | Target < 18 KB total, down from 57 KB + 1,900 inline lines |
| Icons | Inline SVG sprite, ~14 glyphs | Bootstrap Icons is 100 KB for what we use |
| Charts | **uPlot 1.6.32** (MIT, ~15 KB gzip) | Tiny, UMD (no build step), fully CSS-var themeable, handles 2,000+ points |
| Sparklines | Inline SVG, ~40-line helper | No dependency, exact control, works in a table cell |
| Chart.js | **Removed** | Loaded twice today, ~200 KB, generic look |
| JS | Vanilla ES modules, one `app.js` | Replaces ~50 hand-written `fetch()` calls and 15 `alert()`/`confirm()` |
| Notifications | One toast system + one confirm dialog | Replaces three parallel systems |
| Fonts | Inter + JetBrains Mono, self-hosted woff2 | No FOUT, no third-party request |
| Theme | `data-theme` on `<html>`, dark default | Mechanism already exists and is tested |

### What must not break (69/69 tests green today)

- `trading/static/trading/css/app.css` stays at that exact path and serves 200 `text/css` via WhiteNoise.
- `portfolio_detail.html` and `trading_signals.html` must literally contain `var(--card-bg)`, `var(--card-border)`, `var(--card-shadow)` — so those three tokens survive the rename.
- Those two templates must never contain `liquid-glass` or `backdrop-filter`.
- `dashboard.html` must keep `flex-wrap: wrap`, `@media (max-width: 575.98px)`, `.exec-actions { width: 100%; }`, `timezone:"America/New_York"`, `data.last_synced_at || 'Never synced'`.
- `base.html` must not contain `Alpaca`, `trading:momentum_scores`, or `Trend Strength`.
- Banned copy: `of 25 slots used`, `Momentum Ranking`, `Market Cap`, `Systematic Baseline`, `Bull Trend`, `12-1M`, `68.5%`.
- XSS gate: every `${...}` in an `innerHTML` sink starts with `escapeHtml(`; every `{{ }}` in an inline `on*=` contains `escapejs`.
- Load-bearing ids: `brokerSyncTimestamp`, `appToastContainer` (+`role="alert"`, `aria-live="assertive"`), `manualTradeModal`, `addStockModal`, `openManualTradeModal()`, `openAddStockModal()`, `dismissSignal`, `/signal/${sigId}/unpend/`, `bootstrap.Modal.getOrCreateInstance`.
- `app.css` must keep `@view-transition` + `navigation: auto`.

---

## 6. The sell button

Execute-only. The design job is to make that unmistakable, not to soften it.

- Placement: Desk row `[Sell]`, Positions row `[Sell]`, Positions header `[Sell all]`, Signals `[Execute exits only]`.
- Click → confirm dialog. No price field, no order type, no quantity field (full position).
- Dialog copy: *"Market SELL 120 TQQQ. Fills at the next available price. This does not wait for a better price and cannot be cancelled once filled."* Plus estimated proceeds and the mode.
- The `SELL` radio is **removed** from Quick Trade, which becomes a BUY-only drawer on Positions. Two sell paths with different rules is how an accidental limit order happens.
- No timing layer of any kind. Measured: every causal sell rule loses to selling on the deadline; the best of them gives up 6.6 % of the mean and beats the deadline 2.4 % of the time.

---

## 7. Build order

| Phase | Work | Gate |
|---|---|---|
| **0** | `tokens.css` + `app.css` rewrite behind a `?v=2` flag; both themes; no template changes | Visual diff on one screen; 69/69 tests still green |
| **1** | `base.html` rebuild: 4 blocks → 9 (`title`, `page_header`, `page_actions`, `content`, `aside`, `modal_slot`, `extra_css`, `extra_js`, `breadcrumb`); status spine; sidebar; topbar; one toast; one confirm | Every screen renders inside the new shell |
| **2** | Desk rebuild (5 blocks above the fold) | 20-second morning check passes |
| **3** | Positions + Signals (tabs, drawers, the sell path) | Sell path has exactly one entry point |
| **4** | Review + Regime (new views, uPlot) | Chart renders 2,000 points < 100 ms |
| **5** | Settings split into 5 tabs; legacy gate on universe/momentum | No nav item without a job |
| **6** | Delete: Bootstrap, Bootstrap Icons, Chart.js, `--liquid-glass-*`, 1,900 inline CSS lines, 320 inline styles | `app.css` < 18 KB, zero `!important` |

Each phase is independently shippable and independently revertable.

---

## 8. Non-goals

- No mobile layout, no onboarding, no multi-user, no notification centre.
- No dashboard customisation, widgets, or drag-to-reorder. Six fixed screens, one fixed fold.
- No new strategy surface: no universe manager, no momentum leaderboard, no slot allocator in the nav.
- No sell-timing controls.
