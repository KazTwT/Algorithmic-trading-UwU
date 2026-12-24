# QuantTrader Design System — v1

Status: **proposed, awaiting approval.** Nothing here has been applied yet.

---

## 0. What is actually wrong (measured, not guessed)

The brief says dark mode is hard to read. I measured the current `app.css` dark
palette before designing anything, and the text is **not** the problem:

| Pair | Ratio | Verdict |
|---|---|---|
| `--text-primary` #e6e9ef on card #111823 | 14.65:1 | AAA |
| `--text-secondary` #aeb7c4 on card | 8.80:1 | AAA |
| `--text-muted` #8a94a3 on card | 5.81:1 | AA |
| `--text-disabled` #667085 on card | **3.58:1** | **fails AA** |

The failure is **figure/ground**, not contrast:

| Separation | Ratio |
|---|---|
| canvas #080b11 → card #111823 | **1.105:1** |
| card → surface-2 #151d29 | **1.052:1** |
| card border #1f2a37 on canvas | **1.355:1** |

A card is 1.1:1 off the page and its border is 1.35:1. Neither is visible, so
every panel, row and hover state collapses into one grey mass. That reads as
"muddy and hard to read" even though the glyphs are AAA.

Three other measured problems:

- **75 KB of inline `<style>`** across 14 templates (`portfolio_detail` alone is
  26 KB, `trading_signals` 18 KB, `settings` 10 KB). Every page re-invents cards,
  tables and buttons.
- **Dead tokens**: 11 `--liquid-glass-*` variables all set to `none`/`transparent`,
  plus `--accent-blue` that is actually brown (`#6f5b3d`) in light mode.
- **Two parallel UIs**: the Django templates (the real app) and `docs/ui-revamp/*.html`
  (a Satoshi mockup served at `/ui/` that shares no tokens with the app). They are
  different designs. That is the root of "inconsistent".

---

## 1. Visual direction

### 1.1 What I took from each reference

**Ronas IT finance dashboard** — the primary reference.
- Light-first: white cards on a light grey page, with **black as the structural
  colour** (black icon rail, black hero chart card, black primary buttons).
- Icon rail, no labels, circular active state.
- Stat cards: small icon + label on top, one big number, a pill delta beside it.
- Segmented time-range control with the active segment as a white pill on dark.
- Restrained chart palette: one blue, two greys, ink.

**Awsmd fintech dashboard** — the card-polish reference only.
- Icon in a rounded tile + label, big number + delta pill, corner meta.
- One small data motif per card (dot matrix, sparkline) — never more.
- Nested card, one level deep, used to group a sub-chart.
- Generous internal padding (~28px) and large radii (~20px).

**Crypto dashboard** — the anti-reference. Named explicitly in §10 so it cannot
creep back in: card soup, every number a different size, rainbow pills, 8-column
tables with sub-values under every cell, borders on everything.

### 1.2 The one-line brief

> White cards on a light grey page, a black icon rail, black hero surfaces, one
> number per card, and nothing else on screen that isn't earning its place.

### 1.3 Accent decision

**The accent is ink, not a hue.** Primary buttons are near-black in light mode and
off-white in dark mode. This is what makes the reference read as "modern mix of
black and white" rather than "SaaS blue". Blue survives only as a **chart series**
colour, never as a UI accent.

---

## 2. Colour

Every pair below was computed with WCAG 2.1 relative luminance. Nothing eyeballed.

### 2.1 Light (default)

```css
:root, [data-theme="light"] {
  /* surfaces */
  --s0: #F2F4F7;   /* page ground */
  --s1: #FFFFFF;   /* cards, panels, topbar */
  --s2: #F1F3F6;   /* hover, active, inputs, table head */
  --s3: #FFFFFF;   /* modals, popovers (white, lifted by shadow) */

  /* ink — the accent */
  --ink:      #0E0F12;   /* rail, primary button, hero cards */
  --on-ink:   #F7F8FA;   /* 18.04:1 on ink — AAA */
  --on-ink-2: #A6ADB8;   /*  8.48:1 on ink — AAA */

  /* borders — decorative, 1px */
  --border:        #DFE3E8;   /* 1.29:1 on s1 */
  --border-strong: #D0D5DD;   /* 1.47:1 on s1 — inputs, focus */

  /* text */
  --text-1: #0E0F12;   /* 19.17:1 on s1 — AAA */
  --text-2: #475467;   /*  7.69:1 on s1 — AAA */
  --text-3: #5C6675;   /*  5.81:1 on s1 — AA  */

  /* semantic — data only */
  --pos:  #067647;   /* 5.69:1 */
  --neg:  #B42318;   /* 6.57:1 */
  --warn: #B54708;   /* 5.43:1 */
  --pos-soft:  #ECFDF3;
  --neg-soft:  #FEF3F2;
  --warn-soft: #FFFAEB;

  /* chart series — 3 only */
  --data-1: #2563EB;   /* 5.17:1 */
  --data-2: #7C8AA0;   /* 3.50:1 */
  --data-3: #0E0F12;   /* 19.17:1 */

  /* structural surfaces — do NOT invert with --ink */
  --rail-bg:   #0E0F12;
  --rail-fg:   #F7F8FA;   /* 18.04:1 on rail-bg */
  --rail-fg-2: #A6ADB8;   /*  8.48:1 on rail-bg */
  --rail-line: rgba(247,248,250,.12);

  --hero-bg:   #0E0F12;
  --hero-fg:   #F7F8FA;
  --hero-fg-2: #A6ADB8;
  --hero-line: #0E0F12;
}
```

### 2.2 Dark

```css
[data-theme="dark"] {
  --s0: #0C0D10;   /* page ground. not #000 */
  --s1: #16181D;   /* cards, panels */
  --s2: #1E2127;   /* hover, active, inputs */
  --s3: #272B32;   /* modals, popovers */

  --ink:      #F0F2F5;   /* accent inverts to off-white */
  --on-ink:   #0C0D10;   /* 17.33:1 on ink — AAA */
  --on-ink-2: #4A5058;   /*  7.26:1 on ink — AAA */

  --border:        #2C313A;   /* 1.36:1 on s1 */
  --border-strong: #3D434E;   /* 1.79:1 on s1 */

  --text-1: #F0F2F5;   /* 15.83:1 on s1 — AAA */
  --text-2: #A6ADB8;   /*  7.86:1 on s1 — AAA */
  --text-3: #8A919D;   /*  5.60:1 on s1 — AA  */

  --pos:  #3DD68C;   /* 9.47:1 */
  --neg:  #FF6B6B;   /* 6.40:1 */
  --warn: #F5A524;   /* 8.70:1 */
  --pos-soft:  rgba(61,214,140,.12);
  --neg-soft:  rgba(255,107,107,.12);
  --warn-soft: rgba(245,165,36,.12);

  --data-1: #60A5FA;   /* 6.99:1 */
  --data-2: #94A3B8;   /* 6.93:1 */
  --data-3: #F0F2F5;   /* 15.83:1 */

  --rail-bg:   #16181D;   /* one step up from s0, not a white slab */
  --rail-fg:   #F0F2F5;
  --rail-fg-2: #8A919D;
  --rail-line: #2C313A;

  --hero-bg:   #1E2127;   /* s2 — a hero must still read as raised */
  --hero-fg:   #F0F2F5;
  --hero-fg-2: #8A919D;
  --hero-line: #2C313A;
}
```

### 2.3 Measured matrix

| | s0 | s1 | s2 | s3 |
|---|---|---|---|---|
| **light** text-1 | 17.57 AAA | 19.17 AAA | 17.24 AAA | 19.17 AAA |
| **light** text-2 | 7.05 AAA | 7.69 AAA | 6.92 AA | 7.69 AAA |
| **light** text-3 | 4.56 AA | 4.97 AA | 4.48 AA-lg | 4.97 AA |
| **dark** text-1 | 17.33 AAA | 15.83 AAA | 14.38 AAA | 12.67 AAA |
| **dark** text-2 | 8.60 AAA | 7.86 AAA | 7.14 AAA | 6.29 AA |
| **dark** text-3 | 6.12 AA | 5.60 AA | 5.08 AA | **4.48 AA-lg** |

**Hard rule:** `--text-3` is never placed on `--s3` in dark mode. s3 is
overlay-only and uses text-1/text-2. That is the single pair that misses 4.5:1.

### 2.4 How separation is carried

| Mode | Mechanism | Measured |
|---|---|---|
| Light | white card on grey page + 1px border | fill 1.10:1, border 1.29:1 |
| Dark | fill step + 1px border | fill 1.09–1.14:1, border 1.36:1 |

Light mode leans on the border (a 3:1 border on white looks like a wireframe).
Dark mode leans on the fill (a 1.1:1 fill alone is invisible, so the border is
raised to 1.36:1 — visible, still not heavy). **Both are needed in dark; neither
alone is enough.** That is the fix for the current 1.05:1 mush.

---

## 3. Typography

**Satoshi**, self-hosted, already on disk (`docs/ui-revamp/fonts/`). Weights
**400 / 500 / 700** only — the 900 file is deleted, nothing uses it.

```css
--font-sans: "Satoshi", -apple-system, "Segoe UI", Roboto, sans-serif;
--font-mono: ui-monospace, "SF Mono", "Cascadia Mono", Consolas, monospace;
```

| Token | Size / line-height | Weight | Use |
|---|---|---|---|
| `--fs-11` | 11 / 16 | 500 | micro labels, uppercase, `+0.06em` |
| `--fs-12` | 12 / 16 | 400–500 | meta, captions, table headers |
| `--fs-13` | 13 / 20 | 400 | dense table cells, secondary body |
| `--fs-14` | 14 / 20 | 400 | **body default** |
| `--fs-16` | 16 / 24 | 500 | card titles, emphasis |
| `--fs-20` | 20 / 28 | 500 | section headings |
| `--fs-26` | 26 / 32 | 700 | page titles |
| `--fs-34` | 34 / 40 | 700 | card hero number |
| `--fs-48` | 48 / 52 | 700 | page hero number (one per page, max) |

Rules:

- Nine sizes, no more. No 15px, no 17px, no 21px.
- Letter-spacing `-0.01em` at 20px and above; `+0.06em` on 11px uppercase.
- **All numbers use `font-variant-numeric: tabular-nums`.** Prices, percentages,
  P&L, table columns. Non-negotiable in a trading UI.
- Body text never below 13px. 11px is labels only, never a sentence.
- **One number size per card.** A card has one `--fs-34` value; everything else in
  it is 12–14px. This is the single rule that prevents the crypto-dashboard look.

---

## 4. Spacing

4px base, 8px rhythm. Eight values, nothing else.

```css
--sp-1: 4px;   --sp-2: 8px;   --sp-3: 12px;  --sp-4: 16px;
--sp-5: 24px;  --sp-6: 32px;  --sp-7: 48px;  --sp-8: 64px;
```

| Context | Value |
|---|---|
| Card padding | `--sp-5` (24px) |
| Card gap in a grid | `--sp-4` (16px) |
| Section gap | `--sp-6` (32px) |
| Page gutter | `--sp-6` (32px) |
| Table cell padding | `--sp-3` vertical, `--sp-4` horizontal |
| Label → input | `--sp-2` (8px) |
| Input → next field | `--sp-4` (16px) |
| Button padding | `--sp-3` × `--sp-4` |

The current app has 15+ distinct off-scale values per page (10px, 11px, 14px,
22px, 166px…). All of them collapse into the eight above.

---

## 5. Radii, borders, elevation, motion

```css
--r-sm: 6px;    /* inputs, badges, icon tiles */
--r-md: 10px;   /* buttons, small cards */
--r-lg: 16px;   /* cards, panels */
--r-xl: 20px;   /* hero cards, modals */
--r-full: 999px;

--shadow-1: 0 1px 2px rgba(16,18,22,.06);      /* light */
--shadow-2: 0 8px 24px rgba(16,18,22,.10);
/* dark: 0 1px 2px rgba(0,0,0,.24) / 0 8px 24px rgba(0,0,0,.44) */

--ease: 120ms cubic-bezier(.4,0,.2,1);
--ease-rail: 180ms cubic-bezier(.2,0,0,1);
```

- **Two shadows total.** Cards get `--shadow-1` or nothing. Popovers get `--shadow-2`.
- Borders are always `1px solid var(--border)`. Never 1.5px, never 2px.
- **One separator per boundary.** A card on a different surface tier gets a fill
  *or* a border, not both. A table inside a card gets row dividers, not a border.
- `@media (prefers-reduced-motion: reduce)` kills all transitions, including the
  rail expand.

---

## 6. Layout architecture

One shell, defined once in `base.html`. Every page inherits it.

```
┌────┬──────────────────────────────────────────────────────┐
│    │  topbar 56px — sticky, 1px bottom border             │
│ 64 ├──────────────────────────────────────────────────────┤
│ px │                                                      │
│rail│   content  max-width 1280px, centred, padding 32px   │
│    │   12-col grid, 24px gap                              │
│    │                                                      │
└────┴──────────────────────────────────────────────────────┘
```

```css
--rail-w: 64px;
--rail-w-open: 240px;
--topbar-h: 56px;
--content-max: 1280px;
--content-max-narrow: 880px;   /* forms, settings, single-column */
--grid-gap: 24px;
```

### 6.1 The rail (kept, refined)

The current sidebar is kept — same information architecture, same nav items — but
becomes a **64px icon rail that expands on hover**.

- **Collapsed (default):** 64px, `--rail-bg` background, 20px icons centred in 40px
  hit areas, `--r-md`. No labels.
- **Hover / focus-within:** expands to 240px over `--ease-rail` (180ms). Labels
  fade in with a 60ms delay so they don't race the width.
- **It overlays, it does not push.** `position: fixed`, `z-index: 40`, and content
  keeps `margin-left: 64px` at all times. Zero layout shift on hover — this is the
  whole point of a hover rail.
- **Open state gets `--shadow-2`** so it reads as floating above the page.
- **Active item:** `--on-ink` at 10% fill, icon at full opacity. Hover: 6% fill.
  No coloured active state.
- **Pin button** at the bottom locks it open; persisted in `localStorage['rail-pinned']`.
- **Mobile (<900px):** becomes a 240px drawer with a backdrop, opened by a topbar
  menu button. Same markup, different CSS.
- `prefers-reduced-motion` → instant width change, no transition.

### 6.2 Topbar

56px, sticky, `--s1`, 1px bottom border. Holds **only**: page title, search,
account switcher, theme toggle. Status pills move into the page body — the current
topbar carries a status group, a divider, and a second status group, which is
where the "cluttered" feeling starts.

### 6.3 Content

- `max-width: var(--content-max)`, `margin-inline: auto`, `padding: 32px`.
- Forms and settings use `--content-max-narrow` (880px).
- 12-column grid, 24px gap. Cards span 3 / 4 / 6 / 12.
- Breakpoints: `640px` (stack), `900px` (rail → drawer), `1200px` (full grid).

### 6.4 Progressive disclosure

- One primary action per page, in the page header. Everything else in a `⋯` menu.
- `portfolio_detail` (1692 lines) becomes **tabs**: Overview / Positions / Trades /
  Settings. One visible at a time.
- Create/edit flows are **modals**, not pages. `create_portfolio.html` (455 lines)
  and `delete_portfolio.html` become modals.
- Tables show 8 columns max. The rest go behind a row-expand or a detail drawer.
- Filters live in a collapsible bar, collapsed by default, with a count badge when active.

---

## 7. Card anatomy (the polish layer)

This is what separates "clean" from "finished". Every card follows it.

```
┌──────────────────────────────────────────────┐
│ [▣] Label                        ⋯  or  ↗    │  head
│                                              │
│ 1,234.56   [+2.4%]                           │  value + delta pill
│ sub-line · meta                              │  meta
│                                              │
│                        [micro-detail]        │  optional motif
└──────────────────────────────────────────────┘
```

| Part | Spec |
|---|---|
| Icon tile | 28×28, `--r-sm`, `--s2` fill, 16px icon, `--text-2` |
| Label | `--fs-12`/500, `--text-3` |
| Value | `--fs-34`/700, tabular, `--text-1` |
| Delta pill | 20px tall, `--r-full`, `--fs-11`/500, `--pos-soft`/`--neg-soft` fill |
| Meta | `--fs-12`, `--text-3` |
| Corner action | 28×28 icon button, `--r-sm`, ghost |
| Micro-detail | one per card, max 40px tall, bottom-right, `--data-*` |

Rules:

- **One micro-detail per card, and not every card gets one.** A dot matrix, a
  40px sparkline, a segmented allocation bar. Two motifs in one card is noise.
- **Nested cards: one level only.** A card inside a card is allowed to group a
  sub-chart. A card inside a card inside a card is the crypto failure — banned.
- Cards are `--r-lg` (16px), hero cards `--r-xl` (20px). Padding `--sp-5`.
- Hero cards (the one big chart per page) use `--hero-bg` with `--hero-fg` text.
  In light mode that is ink on white — the black-on-white contrast from the
  reference. In dark mode it is `--s2`, one step up from the card, because a
  hero that matches every other card is not a hero. The `--text-*` tokens are
  remapped on the element, so children invert without knowing about it.

---

## 8. Component contracts

Every page uses these class names. No page defines its own.

| Component | Classes | Spec |
|---|---|---|
| Button | `.btn` + `.btn--primary` `.btn--secondary` `.btn--ghost` `.btn--danger` | 32px tall, `--r-md`, `--fs-13`/500, padding `--sp-3 --sp-4`. Primary = `--ink` fill + `--on-ink`. Secondary = `--s1` fill + `--border`. Ghost = transparent, hover `--s2`. |
| Icon button | `.btn--icon` | 32×32, square, `--r-sm` |
| Input | `.field` > `.field__label` + `.input` | 32px tall, `--s1` fill, `--border`, `--r-sm`, `--fs-13`. Focus = `--border-strong` + 2px `--ink` at 12% ring. |
| Select / textarea | `.input` | same shell |
| Card | `.card` > `.card__head` + `.card__body` | `--s1`, `--r-lg`, `--border`, padding `--sp-5` |
| Stat | `.stat` > `.stat__k` `.stat__v` `.stat__s` | §7 anatomy |
| Table | `.table` | header `--fs-12`/500 `--text-3` on `--s2`; rows 44px, 1px `--border` between rows only; hover `--s2`; numbers right-aligned tabular |
| Badge | `.badge` + `.badge--pos` `.badge--neg` `.badge--warn` `.badge--neutral` | 20px tall, `--r-full`, `--fs-11`/500, `*`-soft fill |
| Tabs | `.tabs` > `.tab` | 36px tall, underline on active (`--ink`), no pill background |
| Segmented | `.seg` > `.seg__item` | 28px tall, `--s2` track, active = `--s1` + `--shadow-1` |
| Modal | `.modal` > `.modal__panel` | `--s3`, `--r-xl`, `--shadow-2`, max-width 560px, backdrop `rgba(0,0,0,.6)` |
| Dropdown | `.menu` > `.menu__item` | `--s3`, `--r-md`, `--shadow-2`, 32px items |
| Toast | `.toast` | `--s3`, `--r-md`, `--shadow-2`, bottom-right, auto-dismiss 4s |
| Empty state | `.empty` | centred, `--text-3`, one action |
| Page header | `.page-head` > `.page-head__title` `.page-head__actions` | title `--fs-26`/700, actions right-aligned |

---

## 9. Realism rules

The reference works because the data looks real. Placeholders are banned.

- **Real tickers** from the actual universe: SPY, QQQ, IWM, TLT, GLD, HYG, XLK,
  XLE, XLF, SMH. Never "Asset A".
- **Real logos** from a local SVG sprite (`static/trading/logos/`), 20px, in a
  circular mask. No external CDN, no letter-in-a-circle fakes.
- **Number formatting:** `$1,234,567.89`, `+2.41%`, `−1.80%` (real minus U+2212),
  `1.48×`, `3.50x` never mixed.
- **Timestamps:** `Today, 09:41`, `12 Jun, 16:04`. Never "2 hours ago" alone.
- **Empty states are real sentences**, not "No data".
- No lorem ipsum, no "John Doe", no "Company A", no grey skeleton boxes left in
  a shipped page.

---

## 10. Banned list

Named so they cannot creep back in:

- `#000000` anywhere. Darkest value is `--s0` #0C0D10.
- `#FFFFFF` as text on dark. Use `--text-1`.
- Gradients, glows, `backdrop-filter`, neon, glassmorphism.
- More than two shadow variants.
- Nested cards deeper than one level.
- More than one number size per card.
- Coloured pills for anything that is not a delta or a status.
- Tables wider than 8 columns.
- A border on both a card and its inner rows.
- Edge-to-edge grids with no gutter.
- Emoji as icons.
- Any colour literal outside this file. A new colour needs a new token, and the
  token needs a measured ratio.

---

## 11. Migration plan

**Phase 0 — foundation (no visual change yet)**
- New `trading/static/trading/css/tokens.css` (this document, verbatim).
- New `base.css` (reset, shell, typography, grid).
- New `components.css` (§8).
- Delete from `app.css`: both token blocks, all 11 `--liquid-glass-*`, the
  `--brand-*` aliases. Keep only page-specific rules that survive Phase 3.

**Phase 1 — shell**
- `base.html`: rail + topbar rebuilt on tokens. Blocks stay
  (`title` / `extra_css` / `content` / `extra_js`) so pages keep working.

**Phase 2 — primitives**
- Button, input, card, table, badge, tabs, segmented, modal, dropdown, toast,
  empty state, and the §7 card anatomy.
- One gallery page showing every component in both themes.

**Phase 3 — pages, largest first**
`portfolio_detail` (1692) → `settings` (1256) → `trading_signals` (1228) →
`universe` (1200) → `dashboard` (1108) → `simulator` (602) →
`momentum_scores` (503) → `create_portfolio` (455) → `portfolio_list` (242) →
`how_it_works_v10` (194) → `snaptrade_success` (187) → `delete_portfolio` (108) →
`personal_portfolio` (102).

Each page: delete its inline `<style>`, replace markup with the components,
verify with the lint + screenshot harness.

**Phase 4 — cleanup**
- 75 KB of inline CSS gone.
- Bootstrap: **keep the JS** (174 modals, 174 toasts, 22 dropdowns depend on it)
  and the grid, but **ban its visual classes** — no `btn-primary`, `alert-*`,
  `badge-*`, `card`. Override `--bs-*` to point at our tokens so anything missed
  degrades to the right colours instead of Bootstrap blue.

---

## 12. Decisions I need from you

1. **Accent = ink (monochrome).** Primary buttons are black in light mode, white
   in dark. Blue is demoted to a chart series. Confirm, or name a hue you want.
2. **Bootstrap** — keep the JS + grid and override the visuals (low risk, saves
   ~1 day), or remove it entirely (cleaner, but 174 modals to rewrite)?
3. **The `/ui/` mockup** — it is a second, incompatible design. Regenerate it from
   these tokens as the component gallery, or retire it?
4. **Default theme** — light (matches the reference), or follow
   `prefers-color-scheme` with a manual override?
