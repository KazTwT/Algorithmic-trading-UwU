"""Mechanical UI linter for the Instrument mockups.

Checks things a human reviewer cannot eyeball reliably:
  overflow, tap targets, type floor, contrast, spacing scale, radius drift,
  design-system drift (distinct sizes/colours), accessible names, console errors.

Usage:  py _lint.py [page ...]        default: the nine v12 pages
Exit code 1 if any ERROR-level finding.
"""
import sys, json, collections
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8791/"
WIDTHS = [1440, 1180, 1024, 768, 420]
PAGES = sys.argv[1:] or [
    "demo.html",
    "desk-v12.html", "portfolios-v12.html", "portfolio-v12.html",
    "signals-v12.html", "universe-v12.html", "regime-v12.html",
    "simulator-v12.html", "settings-v12.html", "states-v12.html",
]

# ---- in-page probe ----------------------------------------------------------
PROBE = r"""
() => {
  const out = {overflow: [], tap: [], type: [], contrast: [], spacing: [],
               radius: {}, noname: [], svg: [], sizes: {}, colors: {}, fonts: {}};

  const W = window.innerWidth;
  const px = v => parseFloat(v) || 0;

  // ---- colour helpers ----
  function parse(c) {
    if (!c) return null;
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[,\s\/]+/).filter(Boolean).map(Number);
    return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1};
  }
  function over(fg, bg) { // composite fg over bg
    const a = fg.a;
    return {r: fg.r * a + bg.r * (1 - a), g: fg.g * a + bg.g * (1 - a),
            b: fg.b * a + bg.b * (1 - a), a: 1};
  }
  function lum(c) {
    const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  }
  function ratio(a, b) {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  // walk ancestors for the first opaque-enough background that actually
  // PAINTS BEHIND this element (an absolutely-positioned child can sit outside
  // its parent's painted box, so containment must be checked).
  function bgOf(el) {
    const er = el.getBoundingClientRect();
    let n = el, acc = null;
    while (n && n !== document.documentElement) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c && c.a > 0) {
        const nr = n.getBoundingClientRect();
        const covers = er.left >= nr.left - 1 && er.right <= nr.right + 1 &&
                       er.top >= nr.top - 1 && er.bottom <= nr.bottom + 1;
        if (covers) {
          acc = acc ? over(acc, c) : c;
          if (acc.a >= 0.999) return acc;
        }
      }
      n = n.parentElement;
    }
    const body = parse(getComputedStyle(document.body).backgroundColor);
    const base = body && body.a > 0 ? body : {r: 255, g: 255, b: 255, a: 1};
    return acc ? over(acc, base) : base;
  }
  // effective opacity: product of this element and all ancestors
  function effOpacity(el) {
    let o = 1, n = el;
    while (n && n !== document.documentElement) {
      o *= parseFloat(getComputedStyle(n).opacity) || 1;
      n = n.parentElement;
    }
    return o;
  }

  const seen = new Set();
  const all = [...document.querySelectorAll('body *')];

  // true when some ancestor scrolls horizontally and still fits the viewport
  function inScroller(el, W) {
    let n = el.parentElement;
    while (n && n !== document.documentElement) {
      const ox = getComputedStyle(n).overflowX;
      if (ox === 'auto' || ox === 'scroll') {
        if (n.getBoundingClientRect().right <= W + 0.5) return true;
      }
      n = n.parentElement;
    }
    return false;
  }

  for (const el of all) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || px(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;

    // ---- overflow ----
    // An element wider than the viewport is only a defect if nothing between it
    // and the root can scroll. A table inside overflow-x:auto is the standard
    // mobile pattern, not a bug — so skip anything with a scrollable ancestor
    // that itself fits.
    if (r.right > W + 0.5 && !inScroller(el, W)) {
      out.overflow.push({tag: el.tagName, cls: String(el.className || '').slice(0, 44),
                         right: Math.round(r.right), w: Math.round(r.width)});
    }

    // ---- tap targets: interactive elements ----
    const interactive = el.matches('a[href], button, input, select, textarea, [role=button], [tabindex]:not([tabindex="-1"])');
    if (interactive) {
      if (r.width < 24 || r.height < 24) {
        out.tap.push({tag: el.tagName, cls: String(el.className || '').slice(0, 44),
                      w: Math.round(r.width), h: Math.round(r.height),
                      txt: (el.textContent || '').trim().slice(0, 24)});
      }
      // accessible name — aria-label, title, visible text, alt, or a real
      // <label for>/wrapping <label>, which is the preferred pattern and must
      // not be reported as missing
      let name = (el.getAttribute('aria-label') || el.getAttribute('title') ||
                  (el.textContent || '').trim() ||
                  (el.getAttribute('alt') || '')).trim();
      if (!name && el.id) {
        const lb = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lb) name = (lb.textContent || '').trim();
      }
      if (!name) {
        const wrap = el.closest('label');
        if (wrap) name = (wrap.textContent || '').trim();
      }
      if (!name) out.noname.push({tag: el.tagName, cls: String(el.className || '').slice(0, 44)});
    }

    // ---- type floor + drift ----
    const hasText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (hasText) {
      const fs = px(cs.fontSize);
      out.sizes[fs] = (out.sizes[fs] || 0) + 1;
      out.fonts[cs.fontFamily.split(',')[0].replace(/["']/g, '')] =
        (out.fonts[cs.fontFamily.split(',')[0].replace(/["']/g, '')] || 0) + 1;
      if (fs < 11) {
        out.type.push({tag: el.tagName, cls: String(el.className || '').slice(0, 44),
                       fs: fs, txt: (el.textContent || '').trim().slice(0, 30)});
      }
      // ---- contrast ----
      // SVG <text> paints with `fill`, not `color`; resolve it properly.
      const isSvgText = el.tagName === 'text' || el.tagName === 'tspan';
      let fg = parse(cs.color);
      if (isSvgText) {
        const f = cs.fill;
        if (!f || f === 'none' || f.startsWith('url(')) continue;
        fg = (f === 'currentColor') ? parse(cs.color) : parse(f);
      }
      if (fg) {
        const bg = bgOf(el);
        // fold element/ancestor opacity into the foreground before measuring
        const op = effOpacity(el);
        const fgA = {r: fg.r, g: fg.g, b: fg.b, a: fg.a * op};
        const fgc = fgA.a < 1 ? over(fgA, bg) : fgA;
        const cr = ratio(fgc, bg);
        const large = fs >= 24 || (fs >= 18.66 && parseInt(cs.fontWeight) >= 700);
        const need = large ? 3.0 : 4.5;
        if (cr < need) {
          const key = cs.color + '|' + Math.round(bg.r) + ',' + Math.round(bg.g) + ',' + Math.round(bg.b) + '|' + fs;
          if (!seen.has(key)) {
            seen.add(key);
            out.contrast.push({tag: el.tagName, cls: String(el.className || '').slice(0, 40),
                               cr: Math.round(cr * 100) / 100, need: need, fs: fs,
                               fg: isSvgText ? cs.fill : cs.color, bg: `rgb(${Math.round(bg.r)},${Math.round(bg.g)},${Math.round(bg.b)})`,
                               txt: (el.textContent || '').trim().slice(0, 30)});
          }
        }
      }
    }

    // ---- spacing scale (4pt) ----
    for (const prop of ['paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
                        'marginTop', 'marginBottom', 'rowGap', 'columnGap']) {
      const v = px(cs[prop]);
      if (v > 0 && v % 4 !== 0 && v < 200) {
        out.spacing.push({prop, v, cls: String(el.className || '').slice(0, 40)});
      }
    }

    // ---- radius drift ----
    const br = px(cs.borderTopLeftRadius);
    if (br > 0) out.radius[br] = (out.radius[br] || 0) + 1;

    // ---- colour drift ----
    const c = cs.color;
    out.colors[c] = (out.colors[c] || 0) + 1;

    // ---- decorative svg ----
    if (el.tagName === 'svg' || el.tagName === 'SVG') {
      const labelled = el.getAttribute('aria-label') || el.getAttribute('role') === 'img' ||
                       el.querySelector('title');
      const hidden = el.getAttribute('aria-hidden') === 'true' ||
                     el.closest('[aria-hidden="true"]');
      if (!labelled && !hidden) out.svg.push({cls: String(el.getAttribute('class') || '').slice(0, 44)});
    }
  }

  // dedupe + cap
  const cap = (a, n) => a.slice(0, n);
  out.overflow = cap(out.overflow, 12);
  out.tap = cap(out.tap, 20);
  out.type = cap(out.type, 20);
  out.contrast = cap(out.contrast, 30);
  out.noname = cap(out.noname, 20);
  out.svg = cap(out.svg, 12);
  // spacing: summarise by value
  const sp = {};
  for (const s of out.spacing) sp[s.v] = (sp[s.v] || 0) + 1;
  out.spacing = Object.entries(sp).sort((a, b) => b[1] - a[1]).slice(0, 15)
                  .map(([v, n]) => ({v: +v, n}));
  out.scrollWidth = document.documentElement.scrollWidth;
  out.innerWidth = W;

  // ---- slop tells (objectively countable) ----
  const slop = {backdrop: 0, gradients: 0, emoji: 0, shadows: {}, centred: 0,
                inlineStyles: 0, important: 0, radii: {}, transitions: {}};
  const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/u;
  for (const el of all) {
    const cs = getComputedStyle(el);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') slop.backdrop++;
    if (cs.backgroundImage && cs.backgroundImage.includes('gradient')) slop.gradients++;
    if (cs.boxShadow && cs.boxShadow !== 'none') slop.shadows[cs.boxShadow] = (slop.shadows[cs.boxShadow] || 0) + 1;
    if (cs.textAlign === 'center' && [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 20)) slop.centred++;
    if (el.getAttribute('style')) slop.inlineStyles++;
    if (cs.transitionDuration && cs.transitionDuration !== '0s') slop.transitions[cs.transitionDuration] = (slop.transitions[cs.transitionDuration] || 0) + 1;
    if ([...el.childNodes].some(n => n.nodeType === 3 && EMOJI.test(n.textContent))) slop.emoji++;
  }
  // !important count across all same-origin stylesheets
  try {
    for (const sh of document.styleSheets) {
      let rules; try { rules = sh.cssRules; } catch (e) { continue; }
      for (const r of rules) if (r.cssText && r.cssText.includes('!important')) slop.important++;
    }
  } catch (e) {}
  slop.shadowVariants = Object.keys(slop.shadows).length;
  slop.shadows = Object.entries(slop.shadows).sort((a,b)=>b[1]-a[1]).slice(0,4).map(([k,v])=>v+'x '+k.slice(0,52));
  out.slop = slop;
  return out;
}
"""


def run():
    errors = 0
    report = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        for page in PAGES:
            report[page] = {}
            for w in WIDTHS:
                pg = b.new_page(viewport={"width": w, "height": 900})
                console = []
                pg.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
                pg.on("pageerror", lambda e: console.append(str(e)))
                pg.goto(BASE + page, wait_until="networkidle")
                pg.wait_for_timeout(250)
                d = pg.evaluate(PROBE)
                d["console"] = console[:8]
                report[page][w] = d
                pg.close()
        b.close()

    for page, byw in report.items():
        print(f"\n=== {page} ===")
        # overflow: report once, worst width
        ovf = {w: d["overflow"] for w, d in byw.items() if d["overflow"]}
        if ovf:
            errors += 1
            print(f"  ERROR overflow at {sorted(ovf)}")
            for w, items in list(ovf.items())[:1]:
                for i in items[:6]:
                    print(f"        {i['tag']}.{i['cls']} right={i['right']} w={i['w']}")
        else:
            print("  ok    no horizontal overflow at " + "/".join(map(str, WIDTHS)))

        # console
        cons = {w: d["console"] for w, d in byw.items() if d["console"]}
        if cons:
            errors += 1
            print(f"  ERROR console at {sorted(cons)}")
            for w, msgs in list(cons.items())[:1]:
                for m in msgs[:4]:
                    print(f"        {m[:110]}")
        else:
            print("  ok    no console errors")

        # tap targets (worst = narrowest width)
        tap = byw[420]["tap"]
        if tap:
            errors += 1
            print(f"  ERROR {len(tap)} tap targets < 24px @420")
            for t in tap[:8]:
                print(f"        {t['tag']}.{t['cls']} {t['w']}x{t['h']} '{t['txt']}'")
        else:
            print("  ok    all tap targets >= 24px @420")

        # type floor
        typ = byw[1440]["type"]
        if typ:
            errors += 1
            print(f"  ERROR {len(typ)} text nodes < 11px")
            for t in typ[:6]:
                print(f"        {t['fs']}px {t['tag']}.{t['cls']} '{t['txt']}'")
        else:
            print("  ok    no text below 11px")

        # contrast
        con = byw[1440]["contrast"]
        if con:
            errors += 1
            print(f"  ERROR {len(con)} contrast failures @1440")
            for c in con[:10]:
                print(f"        {c['cr']}:1 (need {c['need']}) {c['fs']}px {c['fg']} on {c['bg']} '{c['txt']}'")
        else:
            print("  ok    all text passes WCAG AA @1440")

        # accessible names
        nn = byw[1440]["noname"]
        if nn:
            errors += 1
            print(f"  ERROR {len(nn)} interactive elements with no accessible name")
            for n in nn[:8]:
                print(f"        {n['tag']}.{n['cls']}")
        else:
            print("  ok    every interactive element has an accessible name")

        # decorative svg
        sv = byw[1440]["svg"]
        if sv:
            print(f"  WARN  {len(sv)} svg without aria-hidden or label")
            for s in sv[:5]:
                print(f"        svg.{s['cls']}")

        # drift
        d = byw[1440]
        sizes = sorted((float(k), v) for k, v in d["sizes"].items())
        print(f"  info  {len(sizes)} distinct font sizes: " +
              ", ".join(f"{int(k)}px×{v}" for k, v in sizes))
        rad = sorted((float(k), v) for k, v in d["radius"].items())
        print(f"  info  {len(rad)} distinct radii: " +
              ", ".join(f"{int(k)}×{v}" for k, v in rad))
        print(f"  info  {len(d['colors'])} distinct text colours")
        print(f"  info  fonts: " + ", ".join(f"{k}×{v}" for k, v in d["fonts"].items()))
        if d["spacing"]:
            print("  info  off-4pt spacing values: " +
                  ", ".join(f"{s['v']}px×{s['n']}" for s in d["spacing"]))

        s = d["slop"]
        print(f"  slop  backdrop-filter×{s['backdrop']}  gradients×{s['gradients']}  "
              f"emoji×{s['emoji']}  centred-paragraphs×{s['centred']}  "
              f"inline-styles×{s['inlineStyles']}  !important×{s['important']}  "
              f"shadow-variants×{s['shadowVariants']}")
        if s["shadows"]:
            print("        shadows: " + " | ".join(s["shadows"]))

    print(f"\n{'FAIL' if errors else 'PASS'} — {errors} error groups")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(run())
