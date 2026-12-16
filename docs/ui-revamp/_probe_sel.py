"""Probe computed styles of a selector on a page. Avoids py -c quoting hell."""
import sys
from playwright.sync_api import sync_playwright

url = sys.argv[1]
sel = sys.argv[2]

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(url, wait_until="networkidle")
    pg.wait_for_timeout(300)
    out = pg.evaluate("""(sel) => {
      const els = [...document.querySelectorAll(sel)];
      return els.map(el => {
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return {
          tag: el.tagName, cls: el.className,
          w: Math.round(r.width), h: Math.round(r.height),
          display: cs.display, bg: cs.backgroundColor,
          width: cs.width, height: cs.height, flex: cs.flex,
        };
      });
    }""", sel)
    for o in out:
        print(o)
    b.close()
