# UI/UX Spec — Trading Bot Dashboard & Personal Portfolio

> **Status: historical design reference.** The current product is Strategy V10.1, a single-ETF QQQ/TQQQ/QLD/BIL rotation. Universe and multi-stock momentum surfaces described below are retained legacy UI, tracked in issues #3 and #8, and are not the current strategy model.
>
> Brief spec, approved-by-interview style. Written for a calm, soft-modern, slightly warm interface that stays informative without shouting. Primary use: monitor the live bot, review portfolio state, and operate the V10.1 rotation. Primary device: desktop browser.

## 1. Intent

The UI should feel calm first, useful second, polished third.

The user wants three things from this app:
- monitor the live bot and current positions
- expand the universe the bot can see, potentially thousands of stocks
- review performance: how the bot is doing and how much it made

The user does not want:
- dense walls of numbers as the default view
- aggressive motion
- neon, heavy glow, or gaming-like treatment
- a noisy interface that competes for attention

Tone preference: soft modern, calm and slightly warm.

## 2. Product mindset

This is not a consumer dashboard and not a dense trading terminal.

The right posture is:
- calm default
- dense information available when needed, behind search, pagination, or a secondary view
- live updates allowed, but quiet and unobtrusive
- short, clear labels; minimal prose; no decorative copy
- informative without shouting

The user explicitly delegated look-and-feel decisions to the implementer, within the brief, with final approval on the actual visual result.

## 3. Core screens

### 3.1 Primary surfaces

Priority pages, both equally:
- dashboard
- personal portfolio

Treat both as core surfaces, not as secondary views.

Dashboard should answer:
- is the bot running, paused, or stuck?
- what is happening right now?
- what changed recently?
- what needs attention?

Personal portfolio should answer:
- what do I currently hold?
- what did I actually make?
- what are the standout positions or events?

Neither page should open by shouting a wall of numbers at the user.

### 3.2 Universe growth surface

The user wants the bot to be able to see many stocks, possibly thousands.

The UI should support that without dumping thousands of rows on the user by default.

Recommended treatment:
- a search-first universe view
- pagination or virtualized list for bulk
- calm defaults, with “show me everything” available as an explicit action
- avoid making the universe page feel like the homepage

### 3.3 Review/performance surface

The performance review experience should prioritize:
- overall result
- recent trajectory
- notable events or changes
- anything worth attention, not just raw totals

This can be part of personal portfolio or a closely related view, but it should feel like a review, not a spreadsheet.

## 4. Visual direction

### 4.0 Final palette and surface direction

The approved look is warm, calm, and slightly soft — not stark
white, not cold blue, not neon, not glass.

Light theme surface intent:
- canvas: soft cream paper, `#f3ece4`
- window/page: warm light gray, `#f5efe6`
- stage/topbar: cream-white, `#faf6ef`
- card/panel: cream-white, `#faf6ef`
- sidebar: cream-white, `#faf6ef`
- surface muted: `#efe8de` for pills, inactive slot boxes, soft
  hover/table hover states
- border subtle: `#e5ddd2` for hairline dividers and panel borders
- text primary: warm charcoal, `#26201a`
- text secondary/muted: warm gray-brown, `#6b5f52` / `#8a7b6b`
- accent primary: warm bronze/brown, `#6f5b3d`

Good color signals:
- green for positive performance, muted and scarce: `#5a7a4a`
- red for negative/alert meaning, muted and scarce: `#b04a3c`
- amber/gold for warnings and attention, muted and scarce:
  `#8a5a1c`

Bad for this UI:
- stark white backgrounds everywhere
- strong blue as the dominant surface color
- neon greens, reds, or glow anywhere
- glass, blur, heavy drop shadows as depth devices
- dense walls of numbers as the default view

Depth must come from:
- tonal contrast between surfaces
- thin, soft borders
- spacing, not shadows or blur

### 4.1 Overall feel

Target:
- soft modern
- calm and slightly warm
- quiet, precise, not sterile
- informative without being loud

Avoid:
- gaming aesthetic
- heavy neon accent everywhere
- dramatic glow as a core visual device
- anything that feels noisy when the screen updates

### 4.2 Color

Color should be restrained and meaningful, not decorative.

Good:
- one dominant surface language
- limited accent use for “act here” or attention
- red/green reserved for direction where that meaning is useful
- calm neutrals supporting the content

Avoid:
- many competing colors
- accent overload
- using color as decoration instead of signal

The exact palette can be chosen during implementation, but the
final look should feel soft and warm, not cold and sharp.

This project will use the approved warm palette directly in
`app.css`. The palette should feel like warm paper, soft cream,
and deep warm charcoal, with gentle muted signals for
positive/negative/alert meaning.

### 4.3 Typography

Goal:
- clear hierarchy
- short labels
- minimal prose
- numbers and labels easy to scan

Do:
- keep the existing system font stack
- make primary values easier to read by using a darker, slightly
  heavier warm-gray/charcoal weight, not by changing the typeface
- push secondary labels back with smaller, lighter warm-gray styling
- keep numeric values tabular with `font-variant-numeric:
  tabular-nums` so columns line up
- treat “rounded” as a weight/spacing choice, not a font-family
  change

Avoid:
- everything feeling equal in weight
- excessive labels or explanatory copy
- anything that makes the interface feel busy

If a font change is ever wanted, the only acceptable one for this
UI is a soft humanist or geometric humanist sans such as DM Sans or
Plus Jakarta Sans for headings and primary numbers, paired with the
existing system stack elsewhere, and only with tabular-nums for
numeric columns.

### 4.4 Motion

Motion is allowed but should be calm and purposeful.

Good:
- subtle transitions
- updates that do not distract
- motion only where it helps understanding

Avoid:
- constant ticking motion
- attention-grabbing animation by default
- anything that makes the page feel restless

Live updates are acceptable if they are quiet.

### 4.5 Glass, blur, and depth

This project currently enforces a strict CSS contract:
- `backdrop-filter: blur` is forbidden in the CSS contract test
- `--liquid-glass-blur: none;` must stay in `app.css`

So the calm spec must be executed without relying on blur glass
effects.

Depth should come from:
- spacing
- subtle borders or surface separation
- tone rather than blur

If a soft modern look would normally use glass, this project must
achieve the same calm through layout and surface contrast instead.

### 4.6 Interactive elements

Primary actions should be obvious but not loud.

Good:
- muted charcoal or outlined styles with rounded corners
- drop the stark black block buttons and aggressive high-contrast
  action blocks
- keep primary actions visible without making them dominate

Avoid:
- heavy black/colored block buttons everywhere
- too many competing action styles
- action density that overshadows the monitoring experience

### 4.7 Graphics and indicators

Keep indicator graphics subdued.

Good:
- slot tracker becomes a quiet horizontal progress bar
- number grids should be less boxy and more compact
- tables and cards should feel soft, calm, and clearly grouped

Avoid:
- boxy, loud, overengineered “dashboard toys”
- indicators that fight the actual data for attention


## 5. Layout principles

### 5.1 Decluttered layout and spacing

Give cards, tables, panels, and borders significantly more
breathing room than a dense terminal.

Do:
- use larger padding around cards and sections
- thinner, softer borders
- clearly separated zones, not one packed field

Avoid:
- cramped cards
- heavy borders everywhere
- clutter masquerading as structure

Spacing should carry much of the calmness, not shadows or blur.

### 5.2 One job per surface

Each screen should have a clear job.

Dashboard: “what is the bot doing and what changed?”
Personal portfolio: “what do I hold and how am I doing?”

If a screen tries to do everything, it fails the calm requirement.

### 5.3 Hierarchy over density

Default to calm hierarchy:
- most important thing first
- secondary detail available, not dominant
- supporting data quieter than primary data

Density is allowed, but only where it improves the task. It should
not be the default personality of the app.

### 5.4 Grouping

Group related information into clear zones.

Do:
- separate “live bot status,” “positions,” “activity,” and “actions”
  conceptually
- let the eye move by region
- make the important region easiest to find

Avoid:
- one undifferentiated field of content
- competing focal points

### 5.5 Empty, loading, error, and stale states

These are part of the UX, not edge cases.

Each primary surface should define:
- empty state
- loading state
- error state
- stale/missing-data state

For a bot dashboard especially:
- a blank or confused state is worse than a plain informative one
- “bot is off” should be clearly different from “bot is running”
- a missing value should look missing, not like a mistake in the
  interface

### 5.6 Trust and clarity

The UI should support trust through clarity, not decoration.

Prefer:
- easy-to-find current state
- clear status language
- visible recent activity where useful
- actions that are predictable

Avoid:
- ambiguous controls
- status that is hard to parse quickly
- anything that makes the user stop and decipher the screen


## 6. States and interactions

### 6.1 Live bot status

Bot status should be immediately readable.

Distinguish at least:
- running
- paused/stopped
- waiting or idle for a legitimate reason
- problem state

Do not rely on subtle color alone.

### 6.2 Positions

Positions should be easy to scan as a set.

Default view should not be a dense wall. Dense table view is fine as a secondary mode if the user wants it.

Good attributes:
- current held value
- direction if useful
- what changed recently
- what deserves attention

Avoid:
- making every position visually compete
- forcing the user to read the whole page to find what matters

### 6.3 Activity/changes

Recent activity is useful, but should sit in its own zone and not dominate.

It should answer:
- what happened
- when
- whether it is still relevant

It should not feel like a noisy feed unless the user specifically wants a dense activity view.

### 6.4 Universe and search

Universe expansion should feel exploratory and controlled.

Good:
- search first
- filters or grouping if useful
- pagination or virtualized view for large sets
- calm presentation even when the list is large

Avoid:
- rendering a huge raw table as the default experience
- making the page feel overloaded before the user asks for detail

### 6.5 Actions

Primary actions should be obvious and calm.

Do:
- keep the main action visible
- avoid secondary actions competing with primary ones
- make the consequence of an action clear

Avoid:
- excessive controls competing for attention
- ambiguous buttons
- action density that overshadows the monitoring experience

## 7. Non-goals

Out of scope for this spec:
- a full trading terminal with every possible control exposed
- a dense spreadsheet-first portfolio by default
- decorative UI that does not improve clarity
- motion-heavy polish
- blur/glass effects that violate the existing CSS contract

The goal is a calm, trustworthy, slightly warm modern UI for the main surfaces, not maximum feature visibility.

## 8. Constraints

### 8.1 Existing CSS contract

The current CSS contract test forbids:
- `backdrop-filter: blur`

And requires:
- `--liquid-glass-blur: none;` to remain in `app.css`

Any visual design must respect this. If a better calm UI would need
different constraints, that should be proposed explicitly and
decided before changing the contract.

This project will not use glass, blur, heavy glow, or heavy drop
shadows as depth devices. Depth comes from spacing, thin borders,
and tonal contrast only.

### 8.1a Surface and divider tokens to keep in sync

Light theme must expose at least these two tokens so the UI stays
within the approved warm family:

- `--border-subtle: #e5ddd2;`
- `--surface-muted: #efe8de;`

These should be used for:
- hairline borders and dividers
- pills, badges, and inactive slot boxes
- soft table hover and inactive surface states

If the UI reaches for any other gray, it is probably drifting back
toward a cold palette.

### 8.2 Credentials and live URLs

No credentials or live URLs to be exposed in discussion or reviews.
The spec should stay design- and interaction-focused.

### 8.3 No browser inspection unless asked

Visual verification via screenshots or browser inspection only if
the user explicitly asks.

### 8.4 Desktop-first

Primary form factor is desktop browser, so the spec assumes a
desktop layout mindset. Mobile can be considered later if needed.

### 8.5 Approved surface changes for this pass

The following are explicitly in scope for the warm-calm redesign:
- light theme palette: warm cream, warm light gray, deep warm
  charcoal, muted green/amber/red signals
- cards and panels: more padding, thinner softer borders, no heavy
  shadows
- primary values: dark natural weight, secondary labels smaller and
  lighter warm-gray
- header and banner: quieter, not shouting
- buttons: muted charcoal or outlined styles with rounded corners,
  not stark black blocks
- slot tracker: quiet horizontal progress bar
- number grids: less boxy, more compact
- no glassmorphism of any kind


## 9. Decision log

- Calm and uncluttered beats dense by default.
- Soft modern, slightly warm tone.
- Dashboard and personal portfolio are both primary surfaces.
- Universe growth is important but should stay search/pagination-driven, not dumped raw.
- Live updates are acceptable if quiet.
- Short labels, minimal prose.
- No dense walls of numbers as the default.
- No messy motion, neon, or heavy glow.
- Blur glass is not available in this codebase’s contract.
- Final visual decisions can be made by the implementer, subject to user approval of the look.

## 10. Approved final direction

- Warm and calm: soft cream, warm light gray, deep warm charcoal
- Positive/negative/alert signals are mild green, mild red, mild
  amber/gold, and scarce
- Cards and panels: more padding, thinner and softer borders, no
  heavy shadows or glow
- Typography: primary values in dark rounded weight; secondary labels
  pushed back lighter and smaller
- Header and warning banner: helpful, not shouting
- Buttons: muted charcoal or outlined rounded styles instead of
  heavy black blocks
- Slot tracker: quiet horizontal progress bar
- Number grids: less boxy, more compact
- Depth from spacing, borders, and tone only; no glassmorphism

## 11. Open items for the next step

Before more work:
- confirm the dark theme direction, if any, for the same warm-calm
  palette
- whether the dashboard opens into a summary view with drill-in or a
  compact multi-zone view
- whether personal portfolio opens into holdings or into a performance
  summary
- whether universe gets its own top-level entry or stays under a
  secondary navigation
- which states each primary page must ship first

## 12. Known legacy presentation (documented 2026-11-29)

`trading/templates/trading/portfolio_detail.html` and
`trading/templates/trading/trading_signals.html` still render the
pre-V10.1 **25-slot capacity** affordance. Strategy V10.1 rotates one
ETF at a time, so those slot counts are presentation-only: they are not
an input to the ladder, sizing or order routing, and they must not be
read as a strategy signal.

Decision: **document as deprecated rather than remove in this pass.**
The 25-slot blocks are retained for account compatibility and to avoid
a layout rewrite that would touch pinned portfolio-page tests. A future
UI pass can replace them with a single-target "current regime / target
fund / next action" panel. Both templates now use the design-system
surface tokens (`--card-bg`, `--card-border`, `--card-shadow`) and flat
hover states instead of glassmorphism variables, lift/scale hovers or
glow animations. The remaining legacy wording is copy, not behaviour.


