# Instrument — Desk UI/UX Spec

**Version 4.** Supersedes `ui-revamp-plan.md` (v1 "INSTRUMENT") and the v2/v3 mockups.
Mockup: `tmp/ui_revamp/mockup/v4-desk.html`.

---

## 0. The premise

The desk answers one question, and every element either serves it or is deleted:

> **Is the machine doing what it should be doing, and what would change its mind?**

That is a *state* question, not a *performance* question. The operator opens this
once or twice a day to confirm the book matches the model, and to see how close
the model is to changing its answer. Equity is context. Regime and distance are
the content.

Three consequences that drive the whole design:

1. **Idle is not empty.** The system holds a position 100% of the time. "Nothing
   to do" is a *decision* — the model looked and chose to keep holding. The UI
   must say why, and how close the alternative is.
2. **Risk is not a footnote.** The book is 100% in a 3× daily-reset fund. That is
   the single most important fact about it and it belongs next to the position,
   in plain language, every time.
3. **The day has phases.** Close → evaluate → execute at the next open. The
   operator needs to know which phase they are in before they need anything else.

---

## 1. Layout hierarchy

Seven bands, top to bottom. Each has exactly one job. Nothing repeats.

| # | Band | Height | Job |
|---|------|--------|-----|
| 1 | Header | 56px | Identity, nav, system status, two actions |
| 2 | Cadence bar | 64px | Which window you are in; time to the next one |
| 3 | Hero | 240px | Equity (left) and risk (right), read as one unit |
| 4 | Regime | 200px | The ladder, and the distance to the next step |
| 5 | Session strip | 70px | 28 sessions of texture — is this normal? |
| 6 | Positions | 150px | What is held, and the risk note |
| 7 | Bottom | 170px | Why holding is the decision; activity log |

Bands 1–6 are above the fold at 1440×900. Band 7 is the scroll destination.

### 1.1 Header

`wordmark · nav · [spacer] · status pill · SYNC · RUN CYCLE`

- The **status pill** is the only solid-filled element in the header. It is the
  system's heartbeat and it outranks both buttons.
- `SYNC` and `RUN CYCLE` are outlined, not filled. They are rare actions; the
  rarest action must never be the loudest thing on screen.
- Nav is six items, text only, active item underlined in ink.

### 1.2 Cadence bar

Three columns: **phase name** (210px) · **timeline** (fluid) · **countdown** (250px).

The timeline is a 24-hour track from today's open to tomorrow's open:

```
09:30 ──────●───────────────────│──────────────────────────────│
        now 11:47          16:00 decision              09:30 execution
```

- Filled portion = elapsed. Marker = now. Two ticks = decision and execution.
- The countdown is the largest number in the bar: `4h 13m`.
- Phase name is one of three: `OBSERVATION WINDOW`, `DECISION WINDOW`,
  `EXECUTION WINDOW`. It is the first thing read.

### 1.3 Hero

Two columns, 1fr / 520px, divided by a hairline.

**Left — equity.** Eyebrow, 62px mono figure, delta line, 66px sparkline.
The sparkline is the only chart on the page and it is deliberately unlabelled:
it answers "is this normal?" not "what happened on the 14th?"

**Right — risk.** A 2×2 grid, each cell = label, value, one-line note.

| Cell | Value | Note |
|------|-------|------|
| Concentration | `100% TQQQ` | One fund, by design. No diversification inside the book. |
| QQQ exposure | `3.0×` (amber) | Embedded in the fund. Account gross is 1.00× — no margin. |
| Drawdown | `−4.2%` (red) + bar | Worst on record −25.9%. You are 16% of the way there. |
| Regime age | `3 sessions` | Median CALM run is 11 sessions. This one is young. |

The drawdown bar is scaled to the historical worst, not to 100%. A −4.2%
drawdown against a −25.9% worst is a *small* bar, and that is the honest picture.

### 1.4 Regime

- **Ladder:** five segments, equal width, 1px border. Active segment is filled
  ink with the label in italic serif. Previous segment is tinted paper-2.
- **Header line:** `CALM · 3 sessions · entered 2026-12-11`.
- **Distance gauge:** a 0→0.60 scale with three zones (calm / elevated / choppy)
  and ticks at the real thresholds `0.20`, `0.32`, `0.60`. The current vol20 is a
  marker with its value above it.
- **Right column:** four rows — QQQ vs 200-day, closes below 200-day, panic vol
  trigger, re-entry buffer.

This is the signature component. It is the only place the model's *reasoning* is
visible, and it is quantitative, not decorative.

### 1.5 Session strip

28 cells, one per session, tinted by daily return in four steps each way.
Today is outlined. Header carries the summary: `+6.4% · 19 up / 9 down · worst
−1.8% · 2 regime changes`.

### 1.6 Positions

Full-width table: Ticker · Shares · Price · Value · P&L · Weight · Actions.
Ticker cell carries the fund name and `3× daily reset` as a sub-line.

Below the table, a **risk note** — always present, never collapsed:

> **TQQQ resets 3× daily.** A −33% day in QQQ is a −100% day here. The model
> exits on five consecutive closes below the 200-day — that is slower than a
> single-day gap, so the tail risk is real and is not hedged. **Manual trades do
> not change the target:** the next cycle re-aligns the book to 100% TQQQ at the
> open.

### 1.7 Bottom

**Left — "Why holding is the decision."** A serif sentence, then two lines of
evidence, then `RUN CYCLE NOW`.

**Right — activity log.** Timestamped, mono timestamps, verb-first entries.

---

## 2. Copy and microcopy

### 2.1 Rules

1. **Never state an absence.** "Nothing pending" is banned. State what is true
   and why it is the right thing.
2. **Every idle state carries three facts:** the condition, the distance to the
   trigger, the time to the next evaluation.
3. **Numbers get a comparison.** `−4.2%` alone is meaningless; `−4.2% of a
   −25.9% worst` is a decision input.
4. **Risk shares a sentence with the position.** Never a footnote, never a
   tooltip, never a separate "Risk" page.
5. **No hedging adverbs.** Not "may", "could potentially", "might". Either the
   condition holds or it does not.
6. **Second person for the operator, third person for the model.** "You are 16%
   of the way there." "The model re-evaluates at 16:00 ET."
7. **Name the mechanism, not the mood.** "Five consecutive closes below the
   200-day" beats "risk-off protection".

### 2.2 Before / after

| Before | After |
|--------|-------|
| Nothing pending. | CALM is intact and nothing is close enough to act on. |
| Already in sync. | Holding 100% TQQQ — the target and the book agree. |
| Regime: Calm | CALM · 3 sessions · entered 2026-12-11 |
| Drawdown −4.2% | −4.2% of a −25.9% worst |
| Leverage 3.5x | QQQ exposure 3.0× — embedded in the fund, no margin |
| Next run 16:00 | Next decision in 4h 13m · executes 09:30 tomorrow |
| No orders | 0 working orders — nothing was sent today |
| System healthy | Running · bars to 2026-12-11 · broker 200 |

### 2.3 Voice

Institutional, plain, unhedged. Short declaratives. No exclamation marks, no
emoji, no "Oops", no "Whoops". The system is not a character and does not have
feelings about the market.

---

## 3. Visual system

### 3.1 Type

| Role | Face | Size / weight |
|------|------|---------------|
| Section headings | Instrument Serif | 20px / 400 |
| The "why" sentence | Instrument Serif italic | 21px / 400 |
| Regime labels | Instrument Serif | 14px / 400 |
| Equity figure | JetBrains Mono | 62px / 400, −0.04em |
| Risk values | JetBrains Mono | 24px / 400 |
| Table figures | JetBrains Mono | 13px / 400, tabular |
| Body / notes | Inter | 11–13px / 400 |
| Labels / eyebrows | Inter | 9–10px / 500, 0.16–0.20em, uppercase |

Three faces, three jobs: **serif = editorial voice, sans = chrome, mono = data.**
A number is never set in sans. A label is never set in mono.

### 3.2 Colour

| Token | Value | Meaning |
|-------|-------|---------|
| `--paper` | `#FBFAF7` | Page |
| `--paper-2` | `#F4F2EC` | Recessed band, previous regime |
| `--ink` | `#16181C` | Text, active regime, primary button |
| `--ink-2` | `#4C525A` | Secondary text |
| `--ink-3` | `#8E949C` | Labels, metadata |
| `--rule` | `#E2DED6` | Hairline |
| `--rule-2` | `#CFC9BE` | Structural rule |
| `--up` | `#1D6B3C` | Gain, running, in-sync |
| `--down` | `#9B2C2C` | Loss, drawdown, error |
| `--risk` | `#8A5A1E` | Leverage, concentration, caution |
| `--accent` | `#1F3A5F` | Links, log emphasis |

**Amber is the risk colour, not red.** Red means "this is losing money". Amber
means "this is structurally dangerous and you should know". Using red for
leverage would cry wolf every day and destroy the signal.

Colour never carries meaning alone — every coloured value also has a sign, a
word, or a bar.

### 3.3 Rules, not boxes

No border-radius. No box-shadow. No cards. Structure comes from 1px hairlines
and background tint. A panel is a band between two rules, not a floating object.

This is what keeps the page from reading as a SaaS dashboard: there is nothing
to "click into", so the eye reads the page as one document.

### 3.4 Spacing

8px base. 32px page gutters. 22–30px section padding. 40px between the hero's
two columns. Table rows 12px vertical. Nothing is centred; everything is
left-aligned to a column edge except figures, which are right-aligned.

---

## 4. Interaction states

Seven states. Each defines what changes, what it says, and what colour it uses.

### 4.1 Holding / in sync — default

- Pill: `RUNNING` green.
- Cadence: `OBSERVATION WINDOW`.
- Why-block: `CALM is intact and nothing is close enough to act on.`
- No order rows. Activity log shows `No action — already in sync`.

### 4.2 Regime transition near

Triggered when vol20 is within 10% of the next step, or QQQ is within 1% of the
200-day.

- Pill stays green; the **gauge marker turns amber** and the distance sentence
  becomes the lead: `0.016 under the step to ELEVATED — the closest in nine
  sessions.`
- Why-block headline changes to `CALM is intact but the next step is close.`
- No action is offered. The model acts on the close; the operator does not.

### 4.3 Decision window open (16:00–16:10 ET)

- Cadence phase flips to `DECISION WINDOW`, countdown becomes `evaluating…`.
- Pill: `EVALUATING` amber.
- `RUN CYCLE` is disabled with the reason inline: `runs automatically at 16:00`.

### 4.4 Order pending / executing

- Pill: `EXECUTING` amber.
- A row appears above Positions: `BUY 1,240 TQQQ · market · submitted 09:30:04`.
- Positions row shows the target weight beside the current weight until filled.

### 4.5 Manual override

- After any manual trade, a persistent strip under Positions:
  `Manual SELL 1,240 TQQQ. The model target is still 100% TQQQ — the next cycle
  will re-buy at the open unless the regime changes first.`
- Dismissible only by the next cycle running.

### 4.6 Stale data

Triggered when bars are older than the last completed session.

- Pill: `STALE` amber.
- Cadence bar is replaced by a single line: `Bars stop at 2026-12-09. The model
  cannot evaluate until 2026-12-10 closes.`
- `RUN CYCLE` disabled. Equity figures get a `as of 2026-12-09` suffix.

### 4.7 Error

- Pill: `ERROR` red.
- The failing subsystem is named in the cadence bar, with the last good value:
  `Broker unreachable since 09:31. Last known position 1,240 TQQQ.`
- Never a modal. Never a toast that disappears. The state persists until resolved.

---

## 5. What this replaces

| Old | New |
|-----|-----|
| 4 KPI cards | One equity figure + a 2×2 risk grid |
| "Nothing pending" | "Why holding is the decision" |
| Regime as a 5-word caption | Regime ladder + distance gauge |
| Drawdown in the footer | Drawdown in the hero, scaled to the worst |
| Leverage as "3.5x" | "3.0× QQQ exposure, embedded, no margin" |
| 28-day grid below the fold | 28-session strip above it |
| Bootstrap toast + popup + messages | One inline state system |

---

## 6. Open questions

1. **Median regime run** — the "median CALM run is 11 sessions" line needs a real
   number from the backtest. Placeholder until computed.
2. **Regime change count** in the 28-session header — needs the equity curve's
   regime attribution, which exists in `strategy_v10`.
3. **Drawdown worst** — −25.9% is the V8 figure. V10.1's own worst drawdown must
   be read from its equity curve before this ships.
