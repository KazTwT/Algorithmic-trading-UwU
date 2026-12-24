"""Dump computed colours for the gallery in both themes."""
import functools, http.server, pathlib, socketserver, threading, json
from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PORT = 8793
URL = f"http://127.0.0.1:{PORT}/docs/ui-revamp/gallery.html"

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

JS = """() => {
  const g = (sel, prop) => {
    const el = document.querySelector(sel);
    return el ? getComputedStyle(el)[prop] : 'MISSING';
  };
  const v = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  return {
    theme: document.documentElement.getAttribute('data-theme'),
    ink: v('--ink'), onInk: v('--on-ink'), s0: v('--s0'), s1: v('--s1'),
    bodyBg: g('body','backgroundColor'),
    railBg: g('.rail','backgroundColor'),
    railColor: g('.rail','color'),
    markBg: g('.rail__mark','backgroundColor'),
    markColor: g('.rail__mark','color'),
    heroBg: g('.card--hero','backgroundColor'),
    heroTitle: g('.card--hero .card__title','color'),
    cardBg: g('.card','backgroundColor'),
    topbarBg: g('.topbar','backgroundColor'),
  };
}"""

try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        for theme in ("light", "dark"):
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            pg.goto(URL, wait_until="networkidle")
            pg.evaluate(f"localStorage.setItem('ds-theme','{theme}')")
            pg.reload(wait_until="networkidle")
            pg.wait_for_timeout(300)
            print(theme, json.dumps(pg.evaluate(JS), indent=1))
            pg.close()
        b.close()
finally:
    httpd.shutdown()
