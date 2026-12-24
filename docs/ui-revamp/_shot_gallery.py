"""Shoot the design-system gallery in both themes.

    py _shot_gallery.py

Serves the repo root on 127.0.0.1:8792 so the gallery's relative links to
trading/static/trading/css/*.css resolve, then writes v11/gallery-{light,dark}.png
at 1440 and 420 wide.
"""
import functools
import http.server
import pathlib
import socketserver
import threading

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent          # repo root
OUT = HERE / "v11"
OUT.mkdir(exist_ok=True)
PORT = 8792
URL = f"http://127.0.0.1:{PORT}/docs/ui-revamp/gallery.html"

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        errs = []
        for theme in ("light", "dark"):
            for w, h, tag in ((1440, 900, ""), (420, 900, "-420")):
                page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
                page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
                page.goto(URL, wait_until="networkidle")
                page.evaluate(f"localStorage.setItem('ds-theme','{theme}')")
                page.reload(wait_until="networkidle")
                page.wait_for_timeout(400)
                dh = page.evaluate("document.documentElement.scrollHeight")
                page.set_viewport_size({"width": w, "height": dh})
                page.wait_for_timeout(250)
                name = f"gallery-{theme}{tag}.png"
                page.screenshot(path=str(OUT / name))
                print(f"{name}  {w}x{dh}")
                page.close()
        browser.close()
        print("console errors:", errs or "none")
finally:
    httpd.shutdown()
