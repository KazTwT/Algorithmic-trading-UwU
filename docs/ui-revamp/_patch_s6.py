"""Splice a new section 6 (Cards) into gallery.html.

Idempotent: finds the <h2>6 · Cards</h2> heading and the next <section
class="g-sec">, and replaces everything between them.
"""
import pathlib
import re

HERE = pathlib.Path(__file__).parent
PAGE = HERE / "gallery.html"

BODY = """
      <p class="g-note">Three tiers. White carries most of the screen. Ink is for the card that owns a second number. Hero is the one focal card.</p>

      <div class="g-grid3" style="margin-bottom:var(--sp-6)">
        <div class="card">
          <div class="card__body">
            <div class="stat">
              <div class="stat__head"><span class="stat__k">.card</span></div>
              <div class="stat__row"><span class="stat__v">Default</span></div>
              <div class="stat__foot"><span class="stat__s">Every card, unless it earns a darker one.</span></div>
            </div>
          </div>
        </div>
        <div class="card card--ink">
          <div class="card__body">
            <div class="stat">
              <div class="stat__head"><span class="stat__k">.card--ink</span></div>
              <div class="stat__row"><span class="stat__v">Secondary</span></div>
              <div class="stat__foot"><span class="stat__s">One step off the hero, so two dark cards read as a hierarchy.</span></div>
            </div>
          </div>
        </div>
        <div class="card card--hero">
          <div class="card__body">
            <div class="stat">
              <div class="stat__head"><span class="stat__k">.card--hero</span></div>
              <div class="stat__row"><span class="stat__v">Focal</span></div>
              <div class="stat__foot"><span class="stat__s">One per view. Never beside another dark card.</span></div>
            </div>
          </div>
        </div>
      </div>

      <p class="g-note">In practice: two dark cards, never adjacent, never the same size. The equity number is the focal card; the chart is the secondary one.</p>

      <div class="g-desk">
        <div class="card card--hero span6">
          <div class="card__head">
            <span class="card__title">Account equity</span>
            <span class="card__spacer"></span>
            <span class="card__meta">Today, 09:41</span>
            <button class="btn btn--ghost btn--icon" type="button" aria-label="More">
              <svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></svg>
            </button>
          </div>
          <div class="card__body">
            <div class="stat__row" style="margin-bottom:var(--sp-2)">
              <span class="stat__v stat__v--lg">$212,823.66</span>
              <span class="badge badge--pos">+$12,823.66</span>
            </div>
            <p class="stat__s">+$1,542.26 today · 4 positions · 1.48× gross</p>
          </div>
        </div>

        <div class="card span3">
          <div class="card__body">
            <div class="stat">
              <div class="stat__head">
                <span class="stat__icon"><svg viewBox="0 0 24 24"><path d="M3 17l5-6 4 3 5-7 4 4"/></svg></span>
                <span class="stat__k">Annualised</span>
              </div>
              <div class="stat__row">
                <span class="stat__v">74.95%</span>
                <span class="badge badge--pos">+6.41%</span>
              </div>
              <div class="stat__foot">
                <span class="stat__s">Live · since 13 Nov</span>
                <svg class="spark" viewBox="0 0 96 32" aria-hidden="true"><path d="M2 26 L14 22 L26 24 L38 16 L50 18 L62 10 L74 12 L94 4"/></svg>
              </div>
            </div>
          </div>
        </div>

        <div class="card span3">
          <div class="card__body">
            <div class="stat">
              <div class="stat__head">
                <span class="stat__icon"><svg viewBox="0 0 24 24"><path d="M3 7l6 6 4-4 8 8"/></svg></span>
                <span class="stat__k">Max drawdown</span>
              </div>
              <div class="stat__row">
                <span class="stat__v">−1.80%</span>
                <span class="badge badge--neg">−0.42%</span>
              </div>
              <div class="stat__foot">
                <span class="stat__s">Live · since 13 Nov</span>
                <div class="dots" aria-hidden="true">
                  <i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i></i><i></i>
                  <i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i></i><i></i><i></i><i></i>
                  <i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i class="on"></i><i></i><i></i><i></i>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card card--ink span8">
          <div class="card__head">
            <span class="card__title">Equity curve</span>
            <span class="card__spacer"></span>
            <div class="seg">
              <button class="seg__item" type="button">1M</button>
              <button class="seg__item is-active" type="button">6M</button>
              <button class="seg__item" type="button">1Y</button>
            </div>
          </div>
          <div class="card__body">
            <svg viewBox="0 0 400 120" style="width:100%;height:120px" aria-hidden="true">
              <path d="M0 100 L40 92 L80 96 L120 74 L160 80 L200 58 L240 62 L280 40 L320 46 L360 22 L400 12"
                    fill="none" stroke="var(--hero-fg)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </div>
        </div>

        <div class="card span4">
          <div class="card__head">
            <span class="card__title">Gross exposure</span>
            <span class="card__spacer"></span>
            <span class="card__meta">3.50× cap</span>
          </div>
          <div class="card__body">
            <div class="stat__row" style="margin-bottom:var(--sp-3)">
              <span class="stat__v">1.48×</span>
              <span class="badge badge--neutral">42% of cap</span>
            </div>
            <div class="bar" aria-hidden="true">
              <i class="b-data" style="width:42%"></i>
              <i class="b-mute" style="width:58%"></i>
            </div>
            <p class="stat__s" style="margin-top:var(--sp-3)">Average gross, not the ceiling. The regime vote spends most of its time below it.</p>
          </div>
        </div>
      </div>
    """

src = PAGE.read_text(encoding="utf-8")

start = src.index("<h2>6 · Cards</h2>")
end = src.index('<section class="g-sec">', start)
# keep the heading line, replace everything after it up to the next section
head_end = src.index("\n", start) + 1
new = src[:head_end] + BODY + "\n    " + src[end:]
PAGE.write_text(new, encoding="utf-8")
print(f"section 6 replaced: {len(src)} -> {len(new)} bytes")
