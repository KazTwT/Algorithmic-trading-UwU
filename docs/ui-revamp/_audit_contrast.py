"""WCAG 2.1 contrast audit of the rendered gallery, both themes.

Walks every element that owns visible text, composites its colour over the
effective background (walking ancestors, honouring alpha), and reports anything
below 4.5:1 (3:1 for large text).

    py _audit_contrast.py
"""
import functools
import http.server
import json
import pathlib
import socketserver
import threading

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PORT = 8794
URL = f"http://127.0.0.1:{PORT}/docs/ui-revamp/gallery.html"

JS = r"""() => {
  const parse = c => {
    const m = c && c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(',').map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const over = (fg, bg) => ({
    r: fg.r * fg.a + bg.r * (1 - fg.a),
    g: fg.g * fg.a + bg.g * (1 - fg.a),
    b: fg.b * fg.a + bg.b * (1 - fg.a),
    a: 1
  });
  const lum = c => {
    const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const bgOf = el => {
    let acc = null, node = el;
    while (node && node !== document.documentElement) {
      const c = parse(getComputedStyle(node).backgroundColor);
      if (c && c.a > 0) {
        acc = acc ? over(acc, c) : c;
        if (acc.a >= 1) return acc;
      }
      node = node.parentElement;
    }
    const root = parse(getComputedStyle(document.documentElement).backgroundColor) || { r: 255, g: 255, b: 255, a: 1 };
    return acc ? over(acc, root) : root;
  };
  const path = el => {
    const bits = [];
    let n = el;
    while (n && n !== document.body && bits.length < 4) {
      let s = n.tagName.toLowerCase();
      if (n.className && typeof n.className === 'string') s += '.' + n.className.trim().split(/\s+/).join('.');
      bits.unshift(s);
      n = n.parentElement;
    }
    return bits.join(' > ');
  };

  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll('body *')) {
    // only elements that directly own a non-empty text node
    const own = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3 && n.textContent.trim())
      .map(n => n.textContent.trim())
      .join(' ');
    if (!own) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') continue;
    if (parseFloat(cs.opacity) === 0) continue;
    if (el.closest('.g-swatches')) continue;   // palette documentation, not text
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;

    const bg = bgOf(el);
    let fg = parse(cs.color);
    if (!fg) continue;
    if (fg.a < 1) fg = over(fg, bg);

    const size = parseFloat(cs.fontSize);
    const weight = parseInt(cs.fontWeight, 10) || 400;
    const large = size >= 24 || (size >= 18.66 && weight >= 700);
    const need = large ? 3.0 : 4.5;
    const r = ratio(fg, bg);

    const key = path(el) + '|' + own.slice(0, 40);
    if (seen.has(key)) continue;
    seen.add(key);

    out.push({
      text: own.slice(0, 48),
      sel: path(el),
      fg: `rgb(${Math.round(fg.r)},${Math.round(fg.g)},${Math.round(fg.b)})`,
      bg: `rgb(${Math.round(bg.r)},${Math.round(bg.g)},${Math.round(bg.b)})`,
      size, weight, need,
      ratio: Math.round(r * 100) / 100,
      pass: r >= need
    });
  }
  return out;
}"""

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

report = {}
try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for theme in ("light", "dark"):
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(URL, wait_until="networkidle")
            page.evaluate(f"localStorage.setItem('ds-theme','{theme}')")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(400)
            rows = page.evaluate(JS)
            fails = [r for r in rows if not r["pass"]]
            report[theme] = {"checked": len(rows), "fails": fails}
            print(f"\n=== {theme}: {len(rows)} text elements, {len(fails)} below AA ===")
            for f in sorted(fails, key=lambda x: x["ratio"]):
                print(f"  {f['ratio']:>5}:1  need {f['need']}  {f['size']:.0f}px/{f['weight']}  "
                      f"{f['fg']} on {f['bg']}  \"{f['text']}\"")
                print(f"          {f['sel']}")
            page.close()
        browser.close()
finally:
    httpd.shutdown()

(HERE / "_audit_contrast.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
print("\nwrote _audit_contrast.json")
